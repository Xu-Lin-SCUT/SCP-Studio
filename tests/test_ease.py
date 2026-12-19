import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from types import SimpleNamespace
from collections import OrderedDict
import server
from scp.remote import aliases

class Ease(unittest.TestCase):
    def test_aliases(self):
        with TemporaryDirectory() as tmp:
            f=Path(tmp)/'config'
            self.assertEqual(aliases(f),[])
            f.write_text("Host alpha beta # comment\nHOST=gamma\n HostName private\nHost * !bad *.example\n IdentityFile secret\nHost alpha\n")
            self.assertEqual(aliases(f),['alpha','beta','gamma'])

    def test_reopen(self):
        def slide(conn,path):
            return SimpleNamespace(id=path,src=SimpleNamespace(conn=conn,path=path))
        with patch.object(server,'remote',OrderedDict()),patch.object(server,'remote_paths',{}),patch.object(server,'Remote',slide):
            for i in range(12):
                server.remember_remote(slide('mock',str(i)))
            self.assertEqual(len(server.remote),4)
            self.assertEqual(server.get_remote('0').id,'0')
            self.assertEqual(len(server.remote),4)
            with patch.object(server,'Remote',lambda c,p: slide(c,'changed')):
                with self.assertRaises(ValueError): server.get_remote('1')
