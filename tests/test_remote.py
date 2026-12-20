import sys
import unittest
from pathlib import Path
import numpy as np
from scp.remote import Connection, Remote, WORKER
from scp.slides import Slide

class RemoteTests(unittest.TestCase):
    def test_large_directory_stream(self):
        # Exercise the actual SSH worker framing without creating thousands of files.
        fake = """
class Entry:
    def __init__(self,i): self.name='case-'+str(i)+'.tiff'
    def is_symlink(self): return False
    def is_dir(self): return False
class Directory:
    def __enter__(self): return (Entry(i) for i in range(10616))
    def __exit__(self,*args): pass
os.scandir=lambda path: Directory()
"""
        worker=WORKER.replace('for line in sys.stdin:',fake+'\nfor line in sys.stdin:')
        conn=Connection('mock',[sys.executable,'-u','-c',worker])
        self.addCleanup(conn.close)
        rows=conn.call('list',str(Path.cwd()))
        self.assertEqual(rows, [['case-'+str(i)+'.tiff',False] for i in range(10616)])
        self.assertTrue(conn.call('home',''))

    def test_native_reconnect(self):
        from scp.native import RemoteOpenSlide
        from scp.remote import Source
        path=Path(__file__).resolve().parents[1]/'slides'/'CMU-1-Small-Region.svs'
        c=Connection('mock',[sys.executable,'-u','-c',WORKER])
        self.addCleanup(c.close)
        reader=RemoteOpenSlide(Source(c,str(path)))
        local=Slide(path)
        self.assertEqual(reader.vendor,local.vendor)
        for coords in [(1,1),(4,5)]:
            c.close()
            np.testing.assert_array_equal(np.asarray(reader.dz.get_tile(12,coords)),
                                          np.asarray(local.read(12,*coords,'rgb')))

    def test_pixels(self):
        path=Path(__file__).resolve().parents[1]/'slides'/'CMU-1-Small-Region.svs'
        c=Connection('mock',[sys.executable,'-u','-c',WORKER])
        try:
            slide=Remote(c,str(path))
            local=Slide(path)
            for x,y in [(1,1),(4,5)]:
                c.proc.kill()
                c.proc.wait(timeout=5)
                a=slide.read(12,x,y,'rgb')
                b=local.read(12,x,y,'rgb')
                np.testing.assert_array_equal(np.array(a),np.array(b))
            with self.assertRaises(ValueError):
                c.call('read',str(path),key=[],offset=0,size=10)
        finally:
            c.close()

    def test_single_level_tiled(self):
        import tempfile
        import tifffile
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'flat.tiff'
            shape=(4207,4145,3)
            def tiles():
                for y in range(0,shape[0],128):
                    for x in range(0,shape[1],128):
                        yield np.full((128,128,3),(x//128,y//128,80),np.uint8)
            tifffile.imwrite(path,tiles(),shape=shape,dtype=np.uint8,tile=(128,128),
                             compression='deflate',photometric='rgb')
            c=Connection('mock',[sys.executable,'-u','-c',WORKER])
            self.addCleanup(c.close)
            slide=Remote(c,str(path))
            self.assertTrue(slide.info()['sampled'])
            self.assertIsNone(slide.raster)
            self.assertEqual(slide.read(8,0,0,'rgb').size,(130,132))
            for z in range(slide.maxlevel+1):
                step=1<<(slide.maxlevel-z)
                x,y=(slide.w-1)//step//512,(slide.h-1)//step//512
                tile=slide.read(z,x,y,'rgb')
                self.assertEqual(tile.size,((slide.w-1)//step%512+1,(slide.h-1)//step%512+1))
            self.assertEqual(tile.getpixel((0,0)),(32,32,80))
            c.close()
            self.assertEqual(slide.read(13,1,2,'rgb').getpixel((129,257)),(5,10,80))
            before=c.total
            slide.read(13,1,2,'rgb')
            self.assertEqual(before,c.total)
            from unittest.mock import patch
            from PIL import Image
            with patch.object(Remote,'cache_dir',Path(folder)/'cache'):
                slide.overview_step=16
                slide.overview_image=Image.new('RGB',(260,263),'green')
                slide._persist()
                start=c.total
                cached=Remote(c,str(path))
                self.assertEqual(cached.info()['overviewRevision'],5)
                self.assertIsNone(cached.levels)
                self.assertEqual(cached.read(8,0,0,'rgb').getpixel((0,0)),(0,128,0))
                self.assertLess(c.total-start,128)
                self.assertEqual(cached.read(13,1,2,'rgb').getpixel((129,257)),(5,10,80))
            slide.blocks.clear()
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):
                slide.read(13,0,0,'rgb')

    def test_overview_batches(self):
        from types import SimpleNamespace
        from threading import RLock
        from PIL import Image
        from scp.slides import Store
        class Mock:
            def call(self,op,path,**kw):
                self.assertion = (op,path)
                x,y,n=kw['start']
                a=np.zeros((n,4,4,4),np.uint8)
                k=np.arange(y*144+x,y*144+x+n)
                a[:,:,:,0]=(k//144)[:,None,None]
                a[:,:,:,1]=(k%144)[:,None,None]
                a[:,:,:,2]=np.arange(4)[None,::-1,None]*60
                return a.tobytes()
        s=Remote.__new__(Remote)
        s.flat=True
        s.lock,s.refine_lock=RLock(),RLock()
        s.src=SimpleNamespace(conn=Mock(),path='sample',key=[1,2,3])
        s.levels=[SimpleNamespace(tilewidth=64,tilelength=64)]
        s.w,s.h,s.maxlevel=9216,9152,14
        s._preview=Image.new('RGB',(72,72),'white')
        s.preview_step=(128,128)
        store=Store()
        first=store.tile('id',8,0,0,'rgb',s)
        progress=[]
        for _ in range(6):
            progress.append(s.refine())
            if s.overview_revision and s.overview_revision<5:
                self.assertEqual(s.overview_image.getpixel((0,0)),(0,0,0))
                self.assertEqual(s.overview_image.getpixel((575,570)),(255,255,255))
        self.assertEqual(progress,[19,39,59,79,99,100])
        self.assertEqual(s.refine(),100)
        self.assertEqual(s.overview_image.getpixel((575,571)),(142,143,180))
        self.assertNotEqual(store.tile('id',8,0,0,'rgb',s),first)
        self.assertEqual(s.read(10,1,1,'rgb').size,(64,60))

    def test_overview_cache(self):
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            def make(identity):
                slide=Remote.__new__(Remote)
                slide.id=identity
                slide.cache_dir=Path(d)
                slide.w,slide.h=513,1024
                return slide
            slide=make('a'*24)
            slide.overview_image=Image.new('RGB',(33,64),'blue')
            slide.overview_step=16
            slide._persist()
            reopened=make(slide.id)
            reopened.w=reopened.h=0
            reopened._restore()
            self.assertEqual((reopened.w,reopened.h),(513,1024))
            self.assertEqual(reopened.overview_revision,5)
            self.assertEqual(reopened.overview_image.getpixel((32,63)),(0,0,255))
            changed=make('b'*24)
            changed._restore()
            self.assertIsNone(changed.overview_image)
            next(Path(d).glob('*.png')).write_bytes(b'bad')
            broken=make(slide.id)
            broken._restore()
            self.assertIsNone(broken.overview_image)
