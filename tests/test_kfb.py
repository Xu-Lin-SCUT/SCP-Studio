import io
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
from PIL import Image
from scp.slides import Store
from scp.stains import HED, transform


def fixture(path, damaged=False):
    width,height=1025,513
    data=bytearray(96)
    data[:7]=bytes.fromhex('f101eeee4b4642')
    data[32:36]=b'JPEG'
    records=[]
    for depth in range(12):
        w,h=max(1,width>>depth),max(1,height>>depth)
        for y in range(0,h,256):
            for x in range(0,w,256):
                tw,th=min(256,w-x),min(256,h-y)
                buf=io.BytesIO()
                Image.new('RGB',(tw,th),(190,60+30*(x//256),135)).save(buf,'JPEG')
                records.append((x,y,tw,th,40/(1<<depth),len(buf.getvalue()),len(data)))
                data.extend(buf.getvalue())
    base=len(data)
    for x,y,tw,th,p,n,pos in reversed(records):
        data.extend(struct.pack('<I4If2iIq4iI',0xeeee04f1,x,y,tw,th,p,0,0,n,pos-base,20,20,20,20,0xeeee04ff))
    if damaged:
        data[-64:]=bytes(64)
    struct.pack_into('<f4I',data,12,1.6,len(records),height,width,40)
    struct.pack_into('<QQf',data,60,len(data),base,.22)
    struct.pack_into('<I',data,88,256)
    path.write_bytes(data)


class TestKFB(unittest.TestCase):
    def test_local(self):
        with TemporaryDirectory() as d:
            path=Path(d)/'切片.KFB'
            fixture(path)
            store=Store()
            slide=store.get(store.add(path))
            self.assertEqual(slide.info()['missingBlocks'],0)
            self.assertEqual(slide.read(11,2,1,'rgb').size,(1,1))
            self.assertEqual(slide.read(10,1,0,'rgb').size,(1,257))
            self.assertEqual(slide.read(10,0,0,'e').size,(512,257))
            rgb=slide.read(11,0,0,'rgb')
            self.assertGreater(rgb.getpixel((300,10))[1],rgb.getpixel((10,10))[1])
            fixture(path,True)
            slide=store.get(store.add(path))
            self.assertEqual(slide.info()['missingBlocks'],1)
            with self.assertRaisesRegex(ValueError,'缺少'):
                slide.read(11,0,0,'rgb')
            self.assertEqual(slide.read(11,1,0,'rgb').size,(512,512))

    def test_eosin(self):
        rgb=np.rint(255*np.exp(-HED)).astype('uint8')
        out=np.asarray(transform(Image.fromarray(rgb[None]),'e',None))[0]
        self.assertTrue(np.all(out[[0,2]]>248))
        np.testing.assert_allclose(out[1],rgb[1],atol=2)
