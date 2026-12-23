"""Exercise the frozen executable over HTTP, including a real loopback SSH server."""
import asyncio
import json
import os
import sys
import tempfile
import urllib.request
import shutil
from pathlib import Path
import asyncssh
import io
from PIL import Image


class Server(asyncssh.SSHServer):
    def begin_auth(self, username):return True
    def public_key_auth_supported(self):return True
    def validate_public_key(self,username,key):return key==self.client
    def password_auth_supported(self):return True
    def validate_password(self,username,password):return username=='test' and password=="temporary-fixture"


def check(url,port):
    def call(path, payload=None, tile=False):
        req=urllib.request.Request(url+path,headers={'X-SCP':'1'},
                                   data=json.dumps(payload).encode() if payload is not None else None)
        with urllib.request.urlopen(req,timeout=35) as response:
            buf=response.read()
        if tile:
            im=Image.open(io.BytesIO(buf))
            im.load()
            return im.tobytes()
        return json.loads(buf)

    assert b'SCP Studio' in urllib.request.urlopen(url).read()
    for asset in ('app.js','osd.min.js','style.css','viewer.js','icons.svg'):
        assert len(urllib.request.urlopen(url+asset).read())>100
    info=call('api/ssh/import',dict(host='fixture',path='/scores.h5',kind='heat',sftpOnly=True))['payload']
    cfg=call('api/heat',dict(token=info['token'],action='configure',key='heatmap',channel=0,W=2,H=2,x=0,y=0,width=2,height=2))
    assert call('api/heat',dict(token=info['token'],action='point',point=[1,1],version=cfg['version']))['scores']==[0.75]
    assert len(call('api/heat',dict(token=info['token'],action='render',version=cfg['version'],rect=[0,0,2,2],size=[16,16],smooth=1,palette='Jet',range=[0,1]),tile=True))==16*16*4
    call('api/heat',dict(token=info['token'],action='close'))
    q=dict(address='127.0.0.1',port=port,user='test',minutes=1440,password='temporary-fixture')
    for attempt in range(2):
        auth=call('api/ssh/login',q)
        if 'fingerprint' in auth:auth=call('api/ssh/login',dict(q,fingerprint=auth['fingerprint']))
        found=call('api/ssh/list',dict(host=auth['host'],path='/',kind='heat',sftpOnly=True))
        assert ['scores.h5',False] in found['rows']
        call('api/ssh/logout',auth)
    print('PASS packaged password login, logout and reconnect')
    print('PASS packaged SSH H5')
    assert call('api/library')['nativeSave']
    local=call('api/library')['files'][0]['id']
    meta=call('api/slide/'+local)
    assert meta['width']==2220 and meta['power']==20,meta
    def read(key):
        return call('tiles/'+key+'/12/1/1?mode=rgb',tile=True)
    pixels=read(local)
    assert len(pixels)==512*512*3
    assert call('api/models',{})==['versatile_he']
    assert 'cpu' in call('api/local-engines',{})[0]['devices']
    assert len(call('api/stain-matrix',dict(id=local,scheme='he',method='fixed')))==2
    result=call('api/predict',dict(id=local,model='versatile_he',rect=[854,1228,512,512]))
    assert len(result['nucleus_info']['type'])>0
    print('PASS local SVS and HE model',flush=True)
    for files_only in [True,False]:
        data={'host':'fixture','path':'/','sftpOnly':files_only}
        rows=call('api/ssh/list',data)
        assert ['sample.svs',False] in rows['rows'] and rows['sftpOnly']
        for name in ['sample.svs','test.png']:
            data['path']='/'+name
            remote=call('api/ssh/open',data)
            if name.endswith('.svs'):
                assert read(remote['id'])==pixels
            else:
                assert len(call('tiles/'+remote['id']+'/8/0/0?mode=rgb',tile=True))==256*256*3
        print('PASS packaged SSH',files_only,flush=True)


async def main():
    with tempfile.TemporaryDirectory() as folder:
        home=Path(folder)
        ssh=home/'.ssh'
        ssh.mkdir(mode=0o700)
        files=home/'cases'
        files.mkdir()
        Image.new('RGB',(256,256),'purple').save(files/'test.png')
        import h5py
        with h5py.File(files/'scores.h5','w') as f:f['heatmap']=[[0,.25],[.5,.75]]
        shutil.copy('slides/CMU-1-Small-Region.svs',files/'sample.svs')
        key=asyncssh.generate_private_key('ssh-ed25519')
        client=asyncssh.generate_private_key('ssh-ed25519')
        Server.client=client.convert_to_public()
        identity=ssh/'fixture-key'
        identity.write_bytes(client.export_private_key())
        identity.chmod(0o600)
        def reject(process):
            process.exit(127)
        async with asyncssh.listen('127.0.0.1',0,server_factory=Server,
                server_host_keys=[key],process_factory=reject,
                sftp_factory=lambda chan:asyncssh.SFTPServer(chan,chroot=os.fsencode(files))) as listener:
            port=listener.get_port()
            known=ssh/'known_hosts'
            known.write_bytes(f'[127.0.0.1]:{port} '.encode()+key.export_public_key())
            # OpenSSH uses the account home, independent of HOME. Use a unique
            # CI-only config entry on the fresh runner.
            real=Path.home()/'.ssh'
            real.mkdir(mode=0o700,exist_ok=True)
            cfg=real/'config'
            original=cfg.read_bytes() if cfg.exists() else None
            cfg.write_text(f'Host fixture\n HostName 127.0.0.1\n Port {port}\n UserKnownHostsFile "{known}"\n IdentitiesOnly yes\n IdentityFile "{identity}"\n PreferredAuthentications publickey\n')
            cfg.chmod(0o600)
            try:
                proc=await asyncio.create_subprocess_exec(sys.argv[1],'--integration-test',
                    stdout=asyncio.subprocess.PIPE,env=dict(os.environ,HOME=str(home),SCP_TEST_URL_FILE=str(home/'url')))
                try:
                    for _ in range(300):
                        if (home/'url').exists() or proc.returncode is not None:
                            break
                        await asyncio.sleep(.2)
                    url=(home/'url').read_text().strip()
                    assert url.startswith('http://127.0.0.1:'),url
                    await asyncio.to_thread(check,url,port)
                finally:
                    if proc.returncode is None:
                        proc.terminate()
                    await proc.wait()
            finally:
                if original is None:
                    cfg.unlink()
                else:
                    cfg.write_bytes(original)


if __name__=='__main__':
    assert os.getenv('GITHUB_ACTIONS')=='true'
    asyncio.run(main())
