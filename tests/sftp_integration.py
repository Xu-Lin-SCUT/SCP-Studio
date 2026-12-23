"""Standalone integration check. Requires asyncssh on the test machine only."""
import asyncio
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'.local/sftpdeps')]
import asyncssh
import numpy as np
from PIL import Image
import tifffile
from scp.remote import Connection, Remote
from scp.staging import NeedsCopy
from scp.slides import Store


class Server(asyncssh.SSHServer):
    def begin_auth(self, username):
        return False


def check(directory, port, known):
    conn = Connection('127.0.0.1', ssh_options=[
        '-F', 'none', '-p', str(port), '-oUserKnownHostsFile='+known.as_posix(),
        '-oPreferredAuthentications=none'])
    try:
        home = conn.call('home','')
        assert conn.sftp_only and home == '/', home
        rows = conn.call('list',home)
        assert ['图像.png',False] in rows, rows
        assert ['sample.kfb',False] in rows
        for name, folder in rows:
            if folder or name == 'boxes_1.dcm':
                continue
            try:
                slide = Remote(conn,'/'+name)
            except NeedsCopy as exc:
                assert name.endswith('.dcm'), name
                slide = Remote(conn,'/'+name,copy_size=exc.size)
            info = slide.info()
            store = Store()
            if name=='padded.tif':
                assert len(slide.levels)==2
                assert [l["downsample"] for l in info["pyramid"]]==[1,2]
                assert info["mpp"]==[0.25,0.25]
                overview=slide.read(slide.maxlevel-1,0,0,'rgb')
                assert overview.size==(285,166)
                assert overview.getpixel((284,165))==(60,60,60)
                print('padded pyramid crop OK')
                continue
            if slide.flat:
                while slide.refine()<100:
                    pass
                assert slide.read(8,0,0,'rgb').getpixel((20,20))==(120,120,120)
                print(name, 'full overview OK')
                continue
            local = store.get(store.add(directory/name))
            assert (slide.w,slide.h)==(local.w,local.h)
            assert info["levels"]==local.info()["levels"]==(12 if name.endswith('.kfb') else 1)
            if name.endswith('.kfb'):
                for mode in ('rgb','h','e','dab','norm','od:0:1:0.65,0.7,0.29,0.07,0.99,0.11','od:1:0:0.65,0.7,0.29,0.27,0.57,0.78'):
                    np.testing.assert_array_equal(np.asarray(slide.read(11,0,0,mode)),
                                                  np.asarray(local.read(11,0,0,mode)))
            assert info["mpp"]==local.mpp
            tile = slide.read(slide.maxlevel,0,0,'rgb')
            expected = local.read(local.max_level,0,0,'rgb')
            np.testing.assert_array_equal(np.asarray(tile),np.asarray(expected))
            print(name,info['vendor'],tile.size,flush=True)
            del slide,local
        import pickle
        from server import import_ssh
        (directory/'标注.json').write_bytes(b'{"annotation":{}}')
        (directory/'result.pkl').write_bytes(pickle.dumps({'type':[1]}))
        np.save(directory/'matrix.npy',np.eye(3))
        assert any(entry[0]=='标注.json' for entry in conn.call('companions','/'))
        for kind in ('marks','results','tasks'):
            assert import_ssh(conn,'/标注.json',kind)=={'annotation':{}}
        assert import_ssh(conn,'/matrix.npy','matrix')['matrix']==np.eye(3).tolist()
        try:
            import_ssh(conn,'/result.pkl','results')
        except ValueError:
            pass
        else:
            raise AssertionError('PKL trust confirmation missing')
        assert import_ssh(conn,'/result.pkl','results',True)=={'type':[1]}
        print('SFTP JSON, trusted PKL and matrix import OK')
        exported=b'{"note":"'+b'x'*800000+b'"}'
        conn.export_new('/标注 保存.json',exported)
        assert import_ssh(conn,'/标注 保存.json','marks')['note']=='x'*800000
        try:
            conn.export_new('/标注 保存.json',b'{}')
        except ValueError:
            pass
        else:
            raise AssertionError('Export overwrote an existing file')
        assert (directory/'标注 保存.json').read_bytes()==exported
        assert not list(directory.glob('.scp-*.part'))
        from scp.data import annotation_pkl
        doc=dict(kind='nucleus_info',color_and_type={'核':[50,120,5,255]},
                 annotation={'1':dict(tool='多边形',type='核',location=[[0,0],[9,0],[0,9]])})
        conn.export_new('/自绘.pkl',annotation_pkl(doc))
        loaded=import_ssh(conn,'/自绘.pkl','results',True)
        assert loaded['nucleus_info']['center'].tolist()==[[3.,3.]]
        print('SFTP export, collision, JSON and manual nucleus PKL readback OK')
        from scp.exchange import export,SUFFIX
        from io import BytesIO
        image=Remote(conn,'/图像.png')
        doc['annotation']['1']['location']=[[5,6],[78,9],[30,82]]
        for fmt,ext in SUFFIX.items():
            opts=dict(doc=doc,format=fmt,mapping={'核':1},size=256,limit=2,split='auto')
            dest='/example-'+fmt+'.'+ext
            conn.export_new(dest,export(image,opts))
            if fmt=='pkl':
                assert len(import_ssh(conn,dest,'results',True)['contour_info']['type'])==1
            else:
                imported=import_ssh(conn,dest,'labels',options=dict(name='图像.png',dims=[570,332],index=0))
                assert len(imported['annotation'])==1
            opts['dataset']=True
            buf=export(image,opts)
            conn.export_new('/'+fmt+'.zip',buf)
            assert (directory/(fmt+'.zip')).read_bytes()==buf
            with ZipFile(BytesIO(buf)) as z:
                assert z.testzip() is None
                assert 'manifest.json' in z.namelist()
        print('SFTP: 10 label round trips and 10 dataset ZIPs verified')
        conn.proc.kill()
        conn.proc.wait(timeout=5)
        key = conn.call('stat','/图像.png')
        (directory/'图像.png').write_bytes(b'changed')
        try:
            conn.call('read','/图像.png',key=key,offset=0,size=2)
        except ValueError as exc:
            assert 'changed' in str(exc)
        else:
            raise AssertionError('stale metadata accepted')
        print('automatic fallback, reconnect and stale file checks OK')
    finally:
        conn.close()


async def main():
    rejected = []
    def reject(process):
        rejected.append(True)
        process.exit(127)
    with tempfile.TemporaryDirectory() as tmp:
        Remote.cache_dir = Path(tmp)/'overviews'
        directory = Path(tmp)/'slides'
        directory.mkdir()
        from test_kfb import fixture
        fixture(directory/'sample.kfb')
        shutil.copy(ROOT/'slides/CMU-1-Small-Region.svs',directory)
        rgb = np.random.default_rng(4).integers(0,256,(332,570,3),dtype=np.uint8)
        for ext in ['png','jpg','jpeg','bmp','webp']:
            Image.fromarray(rgb).save(directory/('图像.'+ext))
        tifffile.imwrite(directory/'tiled.tif',rgb,tile=(128,128),bigtiff=True)
        tifffile.imwrite(directory/'multi.qptiff',rgb.transpose(2,0,1).copy(),
                          photometric='minisblack',tile=(128,128),metadata={'axes':'CYX'})
        tifffile.imwrite(directory/'flat.tiff',np.full((4100,4100,3),120,np.uint8),
                          photometric='rgb',tile=(128,128),compression='deflate')
        with tifffile.TiffWriter(directory/'padded.tif') as writer:
            writer.write(rgb,tile=(128,128),photometric='rgb',resolution=(40000,40000),resolutionunit='CENTIMETER')
            low=np.zeros((256,384,3),np.uint8)
            low[:166,:285]=60
            writer.write(low,tile=(128,128),photometric='rgb',subfiletype=1)
        fixtures = ROOT/'.local/vendor-test/openslide-python.zip'
        if fixtures.exists():
            with ZipFile(fixtures) as z:
                for name in ('boxes_0.dcm','boxes_1.dcm'):
                    (directory/name).write_bytes(z.read('openslide-python-main/tests/fixtures/'+name))
        key = asyncssh.generate_private_key('ssh-ed25519')
        async with asyncssh.listen('127.0.0.1',0,server_factory=Server,
                server_host_keys=[key],process_factory=reject,
                sftp_factory=lambda chan:asyncssh.SFTPServer(chan,chroot=os.fsencode(directory))) as listener:
            port = listener.get_port()
            known = Path(tmp)/'known_hosts'
            known.write_bytes(f'[127.0.0.1]:{port} '.encode()+key.export_public_key())
            await asyncio.to_thread(check,directory,port,known)
            assert len(rejected)==1


if __name__=='__main__':
    asyncio.run(main())
