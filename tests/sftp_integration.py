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
            assert info["levels"]==local.info()["levels"]==1
            assert info["mpp"]==local.mpp
            tile = slide.read(slide.maxlevel,0,0,'rgb')
            expected = local.read(local.max_level,0,0,'rgb')
            np.testing.assert_array_equal(np.asarray(tile),np.asarray(expected))
            print(name,info['vendor'],tile.size,flush=True)
            del slide,local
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
