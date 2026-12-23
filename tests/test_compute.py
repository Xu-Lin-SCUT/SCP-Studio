import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

from scp import compute,data


class Compute(unittest.TestCase):
    def test_options(self):
        q=dict(tile=224,stride=224,batch=4,cpus=2,mem=4,minutes=5,scale=1,
            classIndex=0,model='demo',digest='abc',partition='',mode='slurm',device='cpu',rect=[0,0,100,201])
        self.assertEqual(compute.check(q,[100,201])['stride'],224)
        for change in [dict(stride=225),dict(rect=[0,0,100,202]),dict(device='other'),
                       dict(partition='bad;'),dict(batch=32,tile=1024),dict(cpus=0)]:
            with self.assertRaises(ValueError):
                compute.check({**q,**change},[100,201])

    def test_profile_isolation(self):
        with tempfile.TemporaryDirectory() as d,patch.object(data,'DB',Path(d)/'db'),patch.object(compute,'invoke',return_value={}):
            for host in ['test1','test2']:
                compute.handle(dict(action='probe',host=host,root='~/'+host))
            self.assertEqual(compute.handle(dict(action='settings',host='test1'))['root'],'~/test1')
            compute.handle(dict(action='forget',host='test1'))
            self.assertEqual(compute.handle(dict(action='profiles',host='localhost')),['test2'])

    def test_bundle(self):
        if not (compute.ROOT/'models/versatile_he.onnx').exists():
            self.skipTest('HE model not built')
        with zipfile.ZipFile(io.BytesIO(compute.bundle())) as z:
            self.assertEqual([p for p in z.namelist() if p.endswith('.onnx')],['builtin/he/versatile_he.onnx'])
            self.assertEqual(json.loads(z.read('plugins/kather/model.json'))['classes'][0],'BACK')

    def test_kfb_regions(self):
        from compute.worker import open_input
        from test_kfb import fixture
        from scp.kfb import KFB
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'sample.KFB'
            fixture(path)
            with open_input(path) as slide:
                self.assertEqual(slide.dimensions,(1025,513))
                self.assertEqual(slide.get_best_level_for_downsample(3),1)
                patch=slide.read_region((490,490),0,(535,23))
                self.assertEqual(patch.getchannel('A').getextrema(),(255,255))
                reader=KFB(path)
                for x,y in [(0,0),(22,0),(534,22)]:
                    u,v=x+490,y+490
                    tile=reader.tile(11,u//512,v//512)
                    self.assertEqual(patch.getpixel((x,y))[:3],tile.getpixel((u%512,v%512)))
                self.assertEqual(slide.read_region((1024,512),1,(1,1)).getpixel((0,0))[3],255)
        with zipfile.ZipFile(io.BytesIO(compute.bundle())) as z:
            self.assertEqual(z.read('agent/scp_kfb.py'),(compute.ROOT/'scp/kfb.py').read_bytes())

    def test_raster_and_ibl(self):
        import sqlite3
        from compute.worker import open_input
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            image=Image.new('RGB',(73,61),(70,22,201))
            for ext in ('jpg','JPEG','bmp','png','webp','tif','TIFF'):
                path=d/('test.'+ext)
                image.save(path)
                with open_input(path) as slide, Image.open(path) as ref:
                    self.assertEqual(slide.dimensions,image.size)
                    self.assertEqual(slide.read_region((55,49),0,(18,12)).getpixel((17,11)),ref.convert('RGBA').getpixel((72,60)))
            path=d/'test.ibl'
            db=sqlite3.connect(path)
            db.executescript("create table tbl_base_info(total_img_width,total_img_height,tile_width,tile_height,max_zoom_rate,pixel_size);insert into tbl_base_info values(73,61,73,61,40,0.00025);create table tbl_tileex_info(layer,col,row,data);")
            db.execute("insert into tbl_tileex_info values(0,0,0,?)",((d/'test.png').read_bytes(),))
            db.commit()
            db.close()
            with open_input(path) as slide:
                self.assertEqual(slide.read_region((1,1),0,(72,60)).getpixel((71,59)),(70,22,201,255))
            with zipfile.ZipFile(io.BytesIO(compute.bundle())) as z:
                self.assertIn('agent/scp_vendor.py',z.namelist())

    def test_streaming_edge(self):
        import sys
        from compute import worker
        from PIL import Image
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            plugin=d/'inference.py'
            plugin.write_text('def load(root,spec): return lambda batch: batch[:,0,0,0]/255')
            s=plugin.stat()
            req=dict(path=str(plugin),size=[65,33],fingerprint=[s.st_size,s.st_mtime_ns],
                     rect=[0,0,65,33],tile=32,stride=32,scale=1,batch=2,plugin=str(plugin),
                     digest=hashlib.sha256(plugin.read_bytes()).hexdigest(),model='demo',title='Demo',slide='abc')
            (d/'request.json').write_text(json.dumps(req))
            class Fake:
                dimensions=(65,33)
                level_downsamples=[1]
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def get_best_level_for_downsample(self,s):return 0
                def read_region(self,pos,level,size):
                    return Image.new('RGBA',size,(pos[0],0,0,255))
            with patch.dict(sys.modules,openslide=SimpleNamespace(OpenSlide=lambda _:Fake())),patch.object(sys,'path',sys.path.copy()):
                worker.run(d)
            result=json.loads((d/'result.json').read_text())
            self.assertEqual(result['properties']['heatmap_info']['tiles'],6)
            self.assertAlmostEqual(result['heatmap_info']['Demo'][1][2],64/255,places=4)
            (d/'cancel').touch()
            with patch.dict(sys.modules,openslide=SimpleNamespace(OpenSlide=lambda _:Fake())),patch.object(sys,'path',sys.path.copy()):
                worker.run(d)
            self.assertTrue((d/'cancelled.json').exists())
