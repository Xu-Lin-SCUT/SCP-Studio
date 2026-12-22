"""Loopback-only SFTP and WSI heatmap checks, no real account required."""
import io,sys,asyncio,tempfile,os,pickle,json,zipfile,threading,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
import numpy as np,h5py,tifffile
from PIL import Image
import server
from scp import heat,data,login
from scp.remote import Connection
sys.path.insert(0,str(root/'.local/sftpdeps'))
import asyncssh

class Auth(asyncssh.SSHServer):
    def password_auth_supported(self):return True
    def validate_password(self,username,password):return username=='tester' and password=='loopback-test-only'

def fixtures(d):
    a=np.arange(256,dtype='u1').reshape(16,16)
    np.save(d/'a.npy',a)
    np.save(d/'bool.npy',a>100)
    Image.fromarray(a>100).save(d/'bool.png')
    np.savez_compressed(d/'a.npz',heatmap=a)
    Image.fromarray(a).save(d/'a.png')
    for ext in ['.tif','.tiff']:tifffile.imwrite(d/('a'+ext),a,tile=(16,16),compression='deflate')
    for ext in ['.pkl','.pickle']:(d/('a'+ext)).write_bytes(pickle.dumps(a))
    (d/'a.csv').write_text('x,y,width,height,score\n0,0,2220,2967,136\n')
    (d/'a.json').write_text(json.dumps(dict(coords=[[0,0]],scores=[136],patch_size=16)))
    for ext in ['.pt','.pth']:
        with zipfile.ZipFile(d/('a'+ext),'w') as z:
            z.writestr('archive/data/0',a.tobytes())
            z.writestr('archive/data.pkl',b'ctorch._utils\n_rebuild_tensor\n((Vstorage\nctorch\nByteStorage\nV0\nVcpu\nI256\ntQI0\n(I16\nI16\nt(I16\nI1\nttR.')
    with h5py.File(d/'a.h5','w') as f:
        f['coords']=[[0,0]]
        f['attention_scores']=[[136]]
        f['coords'].attrs['patch_size']=16
    with h5py.File(d/'a.hdf5','w') as f:f['heatmap']=a
    with h5py.File(d/'large.h5','w') as f:
        m=f.create_dataset('heatmap',shape=(80000,100000),chunks=(256,256),dtype='f4',fillvalue=.25,compression='gzip')
        m[-1,-1]=.875
        f['overview']=np.full((256,320),.25,np.float32)

def verify(d,port):
    q=dict(address='127.0.0.1',minutes=1440,port=port,user='tester',password='loopback-test-only')
    fp=login.login(q.copy())['fingerprint']
    assert not login.sessions
    account=login.login(dict(q,fingerprint=fp))['host']
    assert 86300<login.profiles()[0]['seconds']<=86400
    assert login.active(account).auth_handler.password is None
    con=Connection(account)
    assert con.call('home','')=='/' and con.sftp_only
    con.close()
    con=Connection(account,sftp_only=True)
    assert con.call('home','')=='/'
    assert {'a.h5','a.hdf5'} <= {n for n,_ in con.call('list','/')}
    assert not any(b'loopback-test-only' in p.read_bytes() for p in [data.DB])
    for conn in (None,con):
        for ext in (*heat.EXT,'large.h5','bool.npy','bool.png'):
            large=ext=='large.h5'
            name=ext if not ext.startswith('.') else 'a'+ext
            info=heat.load('/'+name if conn else d/name,conn)
            s=dict(token=info['token'])
            W,H=(100000,80000) if large else (16,16)
            cfg=heat.request(dict(s,action='configure',key=info['choices'][0]['key'],channel=0,W=W,H=H,x=0,y=0,width=W,height=H,patch=16))
            s.update(version=cfg['version'])
            point=heat.request(dict(s,action='point',point=[W-1,H-1] if large else [8,8]))
            assert point['scores']==([.875] if large else [True] if name.startswith('bool') else [136]),(name,point)
            if not large and ext=='.hdf5':
                check=heat.request(dict(s,action='render',rect=[0,0,16,16],size=[16,16],range=[0,255],palette='Jet',smooth=0,hideZero=True))
                alpha=np.asarray(Image.open(io.BytesIO(check)))[:,:,3]
                assert alpha[0,0]==0 and alpha[0,1]==255
            if large:
                tile=heat.request(dict(s,action='render',rect=[W-16,H-16,16,16],size=[16,16],range=[0,1],palette='Jet',smooth=0,threshold=.5))
                pixels=np.asarray(Image.open(io.BytesIO(tile)))
                assert pixels[-1,-1,3]==255 and pixels[:,:,3].sum()==255
            for smooth in [0,1]:
                png=heat.request(dict(s,action='render',rect=[0,0,W,H],size=[64,64],range=[0,255],palette='Jet',smooth=smooth))
                im=Image.open(io.BytesIO(png))
                assert im.getpixel((im.width//2,im.height//2))[3]==255
            heat.request(dict(s,action='close'))
            print('SSH' if conn else 'Local',name,flush=True)
    con.export_new('/new.json',b'{}')
    assert (d/'new.json').read_bytes()==b'{}'
    con.close()
    with login.lock:
        transport,timer,expiry=login.sessions[account]
        login.sessions[account]=(transport,timer,0)
    try:con.call('home','')
    except ValueError:pass
    else:raise AssertionError('logout')
    assert login.login(q.copy())['host']==account
    login.logout(account)
    heat.maps.clear()
    if '--ui' in sys.argv:
        with server.Server(('127.0.0.1',0),server.Handler) as http:
            with h5py.File(d/'a.h5','r+') as f:f['coords'].attrs['patch_size']=3000
            (d/'a.json').write_text(json.dumps(dict(coords=[[0,0]],scores=[136],patch_size=3000)))
            picks=iter(['.npy',*heat.EXT])
            server.browse=lambda kind:str(d/('a'+next(picks)))
            threading.Thread(target=http.serve_forever,daemon=True).start()
            try:subprocess.run(['node','tests/heat_ui.cjs',str(http.server_port),str(port)],check=True,env=dict(os.environ,TEMP=str(d.parent),TMP=str(d.parent)))
            finally:
                for host in list(login.sessions):login.logout(host)
                for conn in server.connections.values():conn.close()
                server.connections.clear()
                http.shutdown()

async def main():
    (root/'.local').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root/'.local') as tmp:
        data.DB=Path(tmp)/'test.sqlite3'
        d=Path(tmp)/'heat'
        d.mkdir()
        fixtures(d)
        async with asyncssh.listen('127.0.0.1',0,server_factory=Auth,
                server_host_keys=[asyncssh.generate_private_key('ssh-ed25519')],
                sftp_factory=lambda chan:asyncssh.SFTPServer(chan,chroot=os.fsencode(d))) as listener:
            try:await asyncio.to_thread(verify,d,listener.get_port())
            finally:
                for token in list(heat.maps):heat.request(dict(action='close',token=token))
                for host in list(login.sessions):login.logout(host)
if __name__=='__main__':asyncio.run(main())
