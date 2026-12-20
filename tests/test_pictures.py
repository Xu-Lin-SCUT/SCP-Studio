import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from scp.slides import Slide, Store
from scp.remote import Connection, Remote, WORKER


class PictureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.c = Connection('mock', [sys.executable, '-u', '-c', WORKER])
        self.addCleanup(self.c.close)

    def compare(self, path):
        store = Store()
        local = store.get(store.add(path))
        remote = Remote(self.c, str(path))
        self.assertEqual((local.w, local.h), (remote.w, remote.h))
        self.assertTrue(remote.info()['remote'])
        self.assertFalse(remote.src.cache)
        before = self.c.total
        for z in range(local.max_level+1):
            step = 1 << (local.max_level-z)
            x, y = (local.w-1)//step//512, (local.h-1)//step//512
            tile = remote.read(z,x,y,'rgb')
            self.assertEqual(tile.size, tuple((v-1)//step%512+1 for v in (local.w,local.h)))
            self.assertEqual(tile.tobytes(),local.read(z,x,y,'rgb').tobytes())
        self.assertEqual(self.c.total, before)
        self.assertEqual(local.read(8,0,0,'h').tobytes(),remote.read(8,0,0,'h').tobytes())
        with self.assertRaises(ValueError):
            remote.read(0,1,0,'rgb')

    def test_formats(self):
        for ext in ['.PNG','.JpG','.jpeg','.bmp','.webp','.tif','.tiff']:
            with self.subTest(ext=ext):
                path = self.root/('普通 图片'+ext)
                Image.new('RGB',(1103,739),(214,91,60)).save(path)
                self.assertIn([path.name,False],self.c.call('list',str(self.root)))
                self.compare(path)

    def test_large(self):
        for ext in ['.png','.jpg','.bmp']:
            with self.subTest(ext=ext):
                path = self.root/('large'+ext)
                with Image.new('RGB',(6001,4001),'red') as image:
                    image.paste('blue',(5990,3990,6001,4001))
                    image.save(path)
                self.compare(path)
                path.unlink()

    def test_alpha_and_memory(self):
        path = self.root/'transparent.png'
        Image.new('RGBA',(600,512),(0,0,0,0)).save(path)
        self.assertEqual(Remote(self.c,str(path)).read(10,0,0,'rgb').getpixel((0,0)),(255,255,255))
        with patch('scp.slides.psutil.virtual_memory') as vm:
            vm.return_value.available = 100
            with self.assertRaisesRegex(ValueError,'内存'):
                Slide(path)

    @patch('scp.slides.JPEG_LARGE', 100)
    def test_scaled_jpeg(self):
        from scp.slides import Raster
        import numpy as np
        for mode in ('RGB','L'):
            path = self.root/('非整倍数'+mode+'.JPG')
            data = np.random.default_rng(23).integers(0,256,(1057,1523),dtype=np.uint8)
            Image.fromarray(data).convert(mode).save(path)
            local = Slide(path)
            remote = Remote(self.c,str(path))
            total = self.c.total
            self.assertEqual(local.raster.images[:3],[None]*3)
            self.assertEqual(remote.read(8,0,0,'rgb').size,(191,133))
            self.assertEqual(remote.read(10,1,1,'rgb').size,(250,17))
            with Image.open(path) as img:
                original = img.convert('RGB').crop((1024,1024,1523,1057))
            for slide in (remote,local,remote):
                tile = slide.read(11,2,2,'rgb')
                self.assertEqual(tile.size,original.size)
                self.assertEqual(tile.tobytes(),original.tobytes())
                self.assertIs(Raster._detail_owner(),slide.raster)
            local.raster.release_detail()
            self.assertIsNotNone(Raster._detail)
            remote.raster.release_detail()
            self.assertIsNone(Raster._detail)
            self.assertEqual(self.c.total,total)
            with patch('scp.slides.psutil.virtual_memory') as vm:
                vm.return_value.available=100
                with self.assertRaisesRegex(ValueError,'内存'):
                    local.read(11,0,0,'rgb')
                self.assertEqual(local.read(8,0,0,'rgb').size,(191,133))
