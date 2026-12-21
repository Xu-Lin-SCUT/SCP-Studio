import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from scp import heatjobs

class JobTests(unittest.TestCase):
    def setUp(self):
        self.conn = SimpleNamespace(host='host',sftp_only=False,sftp_command=['ssh'],command=['ssh','host','worker'],
                                    call=Mock(return_value=[1,2,3]))
        self.conn.call.side_effect=lambda op,path:'/home/demo' if op=='home' else [1,2,3]
        self.slide = SimpleNamespace(id='a'*24,w=600,h=600,maxlevel=10,
            src=SimpleNamespace(conn=self.conn,path='/slide',key=[1,2,3]),
            read=lambda *args:Image.new('RGB',(512,512)))
    def test_limits(self):
        for rect in [[0,0,601,64],[-1,0,80,80],[599,0,50,50]]:
            with self.assertRaises(ValueError):
                heatjobs.run(self.slide,dict(action='submit',rect=rect))
        for key in ['b'*24+'-'+'0'*32,'a'*24+'-;exit']:
            with self.assertRaises(ValueError):
                heatjobs.run(self.slide,dict(action='status',key=key))
        self.conn.sftp_only=True
        with self.assertRaises(ValueError):
            heatjobs.run(self.slide,dict(action='submit',rect=[0,0,64,64]))
    def test_resolution(self):
        for s in (1,2,4):
            im=heatjobs.patch_image(self.slide,[7,13,581,291],s,'rgb')
            self.assertEqual(im.size,((581+s-1)//s,(291+s-1)//s))
        for s in (0,3,32):
            with self.assertRaises(ValueError):
                heatjobs.patch_image(self.slide,[7,13,581,291],s,'rgb')
        for path in ['a','/a/../b','/a;echo','/a\n','//']:
            with self.assertRaises(ValueError):heatjobs.directory(path)

    def test_submit_and_recover(self):
        with tempfile.TemporaryDirectory() as tmp, patch('scp.data.DB',Path(tmp)/'test.db'), patch('subprocess.run') as ssh:
            ssh.return_value=SimpleNamespace(returncode=0,stdout=b'1234\n')
            rect=[320,350,240,234]
            job=heatjobs.run(self.slide,dict(action='submit',rect=rect))
            self.assertEqual(job,heatjobs.run(self.slide,dict(action='last')))
            self.assertEqual(job['rect'],rect)
            self.assertEqual(ssh.call_count,1)
            self.assertTrue(ssh.call_args.kwargs['input'].startswith(b'\x89PNG'))
            ssh.return_value.stdout=b'PENDING'
            self.assertEqual(heatjobs.run(self.slide,dict(action='status',key=job['key']))['state'],'PENDING')
