import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import subprocess

from scp.remote import Connection, Source, WORKER


def command(program):
    return [sys.executable, '-u', '-c', program]


class DisconnectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'sample.tif'
        self.data = b'a' * 1048576 + b'bcde'
        self.path.write_bytes(self.data)
        self.conn = Connection('mock', command(WORKER))
        self.addCleanup(self.conn.close)

    def test_truncated_payload_replays_same_read(self):
        self.conn.command = command(WORKER.replace(
            "f.seek(req['offset'])",
            "out.write(b'1048576\\nwrong'); out.flush(); os._exit(1)"))
        src = Source(self.conn, str(self.path))
        old = self.conn.proc
        self.conn.command = command(WORKER)
        src.seek(1048574)
        self.assertEqual(src.read(), b'aabcde')
        self.assertTrue(old.stdin.closed and old.stdout.closed)
        self.assertEqual(self.path.read_bytes(), self.data)

    def test_disconnected_cache_revalidates(self):
        src = Source(self.conn, str(self.path))
        self.assertEqual(src.read(1), b'a')
        self.conn.proc.kill()
        self.conn.proc.wait(timeout=5)
        self.assertEqual(src.read(1), b'a')
        self.conn.close()
        self.path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'Slide changed'):
            src.read(1)
        self.assertEqual(src.tell(), 2)

    def test_changed_file_does_not_retry_or_advance(self):
        src = Source(self.conn, str(self.path))
        src.read(1)
        worker = self.conn.proc
        self.path.write_bytes(b'changed')
        src.seek(1048575)
        with self.assertRaisesRegex(ValueError, 'Slide changed'):
            src.read(3)
        self.assertIs(self.conn.proc, worker)
        self.assertEqual(src.tell(), 1048575)
        with self.assertRaisesRegex(ValueError, 'Slide changed'):
            src.read(1)

    def test_partial_header_stops_after_two_attempts(self):
        self.conn.command = command("import sys; input(); sys.stdout.write('0')")
        with patch('scp.remote.subprocess.Popen', wraps=subprocess.Popen) as spawn:
            with self.assertRaisesRegex(ValueError, 'SSH'):
                self.conn.call('home', '')
            self.assertEqual(spawn.call_count, 2)
        self.assertIsNone(self.conn.proc)
        self.conn.command = command(WORKER)
        self.assertEqual(self.conn.call('stat', str(self.path))[0], len(self.data))

    def test_stalled_read_then_recovery(self):
        self.conn.attempt_timeout = 0.3
        self.conn.command = command("import time; input(); time.sleep(60)")
        with self.assertRaisesRegex(ValueError, 'SSH'):
            self.conn.call('stat', str(self.path))
        self.assertIsNone(self.conn.proc)
        self.conn.attempt_timeout = 13
        self.conn.command = command(WORKER)
        self.assertEqual(self.conn.call('stat', str(self.path))[0], len(self.data))

    def test_repeated_disconnects(self):
        src = Source(self.conn, str(self.path))
        for i in range(20):
            proc = self.conn.proc
            proc.kill()
            proc.wait(timeout=5)
            src.seek(1048574)
            self.assertEqual(src.read(), b'aabcde')
            self.assertTrue(proc.stdin.closed and proc.stdout.closed)
