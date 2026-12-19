"""Isolated runner. Browser edits must never touch a user's drafts."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import scp.data
import server

with tempfile.TemporaryDirectory() as scratch, server.Server(('127.0.0.1', 0), server.Handler) as http:
    if '--real' in sys.argv:
        server.use_public_test()
    scp.data.DB = Path(scratch)/'drafts.sqlite'
    threading.Thread(target=http.serve_forever, daemon=True).start()
    env = dict(os.environ, SCP_URL=f'http://127.0.0.1:{http.server_port}/')
    env.update(TEMP=scratch, TMP=scratch)
    try:
        subprocess.run(['node', 'tests/matrix.cjs' if '--matrix' in sys.argv else 'tests/browser.cjs', *sys.argv[1:]], env=env, check=True)
    finally:
        http.shutdown()
