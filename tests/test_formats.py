import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import tifffile
from PIL import Image
from formats import probe, EXT
from scp.slides import Store

class Formats(unittest.TestCase):
    def test_samples(self):
        print(probe(Path('slides/CMU-1-Small-Region.svs')))
        with TemporaryDirectory() as folder:
            rgb=np.random.default_rng(9).integers(0,255,(900,1200,3),dtype=np.uint8)
            for ext in ['.png','.jpg','.jpeg','.bmp','.webp','.tif','.tiff']:
                with self.subTest(ext=ext):
                    path=Path(folder)/('sample'+ext)
                    if ext.startswith('.tif'):
                        with tifffile.TiffWriter(path,bigtiff=ext=='.tiff') as t:
                            for step in [1,2,4]:
                                t.write(rgb[::step,::step],tile=(256,256),compression='deflate',
                                        metadata=None,subfiletype=int(step>1))
                    else:
                        Image.fromarray(rgb).save(path)
                    print(ext,probe(path))

    def test_invalid(self):
        with TemporaryDirectory() as folder:
            for ext in sorted(EXT):
                with self.subTest(ext=ext):
                    path=Path(folder)/('broken'+ext.upper())
                    path.write_bytes(b'not a slide')
                    s=Store()
                    key=s.add(path)
                    with self.assertRaises((ValueError,OSError)):
                        s.get(key)
