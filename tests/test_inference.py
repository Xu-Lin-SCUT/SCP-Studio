import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

from scp.inference import predict,region,suppress,MODELS,ROOT,session


class Inference(unittest.TestCase):
    def test_region_boundary(self):
        slide=SimpleNamespace(w=1024,h=1024,maxlevel=10,
            read=lambda z,x,y,m: Image.new('RGB',(512,512),(x,y,z)))
        a=region(slide,(510,508,24,20),'rgb')
        self.assertEqual(a[0,0].tolist(),[0,0,10])
        self.assertEqual(a[4,2].tolist(),[1,1,10])
        with self.assertRaises(ValueError):region(slide,(0,0,1025,20),'rgb')
        with self.assertRaisesRegex(ValueError,'对比度'):
            predict(slide,dict(model='versatile_he',rect=[0,0,128,128]))

    def test_overlap(self):
        keep=suppress(np.array([[255,50],[257,50],[310,50]]),
                      np.full((3,32),10.),np.array([.8,.9,.7]),.3)
        self.assertEqual([i for i,_ in keep],[1,2])

    def test_roi(self):
        slide=SimpleNamespace(w=800,h=800,maxlevel=10,
            read=lambda *a: Image.linear_gradient('L').resize((512,512)))
        candidates=(np.array([[5,6],[30,30],[95,95]]),np.ones((3,32))*4,np.ones(3))
        with patch('scp.inference.session'),patch('scp.inference.candidates',return_value=candidates):
            result=predict(slide,dict(model='versatile_he',rect=[200,300,100,100],
                roi=dict(location=[[200,300],[300,300],[200,400]],
                         holes=[[[225,325],[235,325],[235,335],[225,335]]])))
        self.assertEqual(result['nucleus_info']['center'],[[205,306]])

    @unittest.skipUnless(all((ROOT/(m+'.onnx')).exists() for m in MODELS),'Build model assets first')
    def test_actual_models(self):
        for key,(_,grid,*_) in MODELS.items():
            x=np.zeros((1,3 if key=='versatile_he' else 1,64,64),'f4')
            prob,dist=session(key).run(None,{'image':x})
            self.assertEqual(prob.shape,(1,1,64//grid,64//grid))
            self.assertEqual(dist.shape,(1,32,64//grid,64//grid))
            self.assertTrue(np.isfinite(dist).all() and np.all((prob>=0)&(prob<=1)))
