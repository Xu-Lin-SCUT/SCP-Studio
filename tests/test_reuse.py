import os
from pathlib import Path
import tempfile
import json
import unittest
from unittest.mock import patch
from compute import control, worker


class Reuse(unittest.TestCase):
    def setUp(self):
        self.q=dict(parent='123',started='stamp',mode='existing',cpus=1,minutes=3,device='cuda')
        self.alloc=dict(id='123',start='stamp',cpus=2)

    def test_no_resubmit(self):
        with patch.object(control,'allocations',return_value=[self.alloc]):
            cmd=control.step_command(self.q,['python','a.py'])
            self.assertEqual(cmd[0],'srun')
            self.assertIn('--jobid=123',cmd)
            self.assertIn('--gres=gpu:1',cmd)
            self.assertIn('--exact',cmd)
            self.assertNotIn('--overlap',cmd)
            for diff in (dict(parent='321'),dict(started='new'),dict(cpus=3)):
                with self.assertRaises(ValueError):
                    control.step_command({**self.q,**diff},['python'])

    def test_cancel_does_not_signal_parent(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(control,'allocations',return_value=[self.alloc]),patch('subprocess.check_call') as cancel:
            key='b'*32
            folder=Path(tmp)/key
            folder.mkdir()
            (folder/'job').write_text('123')
            (folder/'request.json').write_text(json.dumps(dict(**self.q,slide='test')))
            result=control.main(dict(action='cancel',job='123',key=key,output=tmp,slide='test'))
            self.assertEqual(result['state'],'CANCELLING')
            self.assertTrue((folder/'cancel').exists())
            cancel.assert_not_called()

    def test_auto_step(self):
        for gres,capable,want in [('gres:gpu:1',True,True),('gres:gpu:a800:4',True,True),
                                  ('(null)',True,False),('gres:gpu:1',False,False)]:
            q=dict(self.q,device='auto',gpu=capable)
            with patch.object(control,'allocations',return_value=[dict(self.alloc,gres=gres)]):
                cmd=control.step_command(q,['python'])
            self.assertEqual(q['try_gpu'],want)
            self.assertIn('--gres=gpu:1' if want else '--gres=none',cmd)
            self.assertNotIn('--overlap',cmd)

    def test_auto_selection(self):
        import sys
        from types import SimpleNamespace
        q=dict(self.q,device='auto',try_gpu=True,engine='torch')
        fake=SimpleNamespace(version=SimpleNamespace(cuda='12'))
        with patch.dict(sys.modules,torch=fake),patch.object(worker,'check_gpu',return_value='CUDA') as check:
            self.assertEqual(worker.select_device(q),'CUDA')
            self.assertEqual(q['device'],'cuda')
            check.assert_called_once()
            fake.version.cuda=None
            self.assertIn('CPU',worker.select_device(dict(q,device='auto')))
        self.assertEqual(worker.select_device(dict(q,device='auto',try_gpu=False)),'CPU')

    def test_reserved_gpu(self):
        with self.assertRaisesRegex(ValueError,'GPU 正忙'):
            worker.gpu_idle(lambda _: '10, 0',lambda:b'123')
        with patch('time.sleep'):
            samples=iter(['12, 0','1100, 6'])
            with self.assertRaisesRegex(ValueError,'GPU 正忙'):
                worker.gpu_idle(lambda _:next(samples),lambda:b'')
            worker.gpu_idle(lambda _:'0, 0',lambda:b'')

    def test_busy_gpu(self):
        with patch.dict(os.environ,SLURM_JOB_ID='123',CUDA_VISIBLE_DEVICES='0'),patch('ctypes.CDLL') as dll,patch('subprocess.check_output',return_value=b'39015, 54'):
            dll.return_value.cuInit.return_value=0
            dll.return_value.cuDeviceGet.return_value=0
            dll.return_value.cuDeviceGetUuid.return_value=0
            with self.assertRaisesRegex(ValueError,'GPU 正忙'):
                worker.check_gpu(self.q)
