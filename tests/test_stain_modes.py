import unittest
import numpy as np
from PIL import Image
from scp.stains import PRESETS, checked, estimate, transform, matrix
from scp.local_engine import external_candidates

class Stains(unittest.TestCase):
    def test_reference(self):
        for scheme in PRESETS:
            m=np.array(matrix(None,scheme,'fixed'))
            im=Image.fromarray(np.rint(255*np.exp(-m))[None].astype('uint8'))
            for i in range(len(m)):
                mode=f"od:{i}:1:"+','.join(map(str,m.flatten()))
                gray=np.asarray(transform(im,mode,None))[0,:,0]
                self.assertGreater(gray[i],150)
                self.assertLess(np.delete(gray,i).max(),12)
                self.assertEqual(transform(im,mode.replace(':1:',':0:'),None).size,im.size)

    def test_adaptive(self):
        for scheme in ['he','ihc','pas']:
            m=checked(PRESETS[scheme])
            c=np.linspace(0,1,400)
            tile=Image.fromarray(np.rint(255*np.exp(-np.column_stack([c,1-c])@m)).astype('uint8').reshape(20,20,3))
            self.assertTrue((np.sum(estimate(tile,m)*m,axis=1)>.99).all())
        with self.assertRaises(ValueError):estimate(Image.new('RGB',(32,32),'white'))
        for bad in ([[1,2,3],[1,2,3]],[[1,0,0],[1,0,np.nan]],[[1,1,1]]):
            with self.assertRaises(ValueError):checked(bad)

    def test_prediction_scores_roundtrip(self):
        import io
        from scp.data import LegacyResults,nuclei_file
        result=nuclei_file(dict(properties={'nucleus_info':{'cell':dict(type=1)}},
            nucleus_info=dict(center=[[10,20]],type=[-1],prob=[.874])))
        self.assertEqual(LegacyResults(io.BytesIO(result)).load()['nucleus_info']['prob'].tolist(),[.874])

    def test_environment_requires_picker(self):
        with self.assertRaises(ValueError):external_candidates('/tmp/python','cpu',None,None,None,None,None)
