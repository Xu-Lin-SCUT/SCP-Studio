import sys
import unittest
from pathlib import Path
import numpy as np
from scp.remote import Connection, Remote, WORKER
from scp.slides import Slide

class RemoteTests(unittest.TestCase):
    def test_pixels(self):
        path=Path(__file__).resolve().parents[1]/'slides'/'CMU-1-Small-Region.svs'
        c=Connection('mock',[sys.executable,'-u','-c',WORKER])
        try:
            slide=Remote(c,str(path))
            local=Slide(path)
            for x,y in [(1,1),(4,5)]:
                a=slide.read(12,x,y,'rgb')
                b=local.read(12,x,y,'rgb')
                np.testing.assert_array_equal(np.array(a),np.array(b))
            with self.assertRaises(ValueError):
                c.call('read',str(path),key=[],offset=0,size=10)
        finally:
            c.proc.stdin.close()
            c.proc.wait(timeout=4)
            c.proc.stdout.close()
