"""Assemble the Windows local interpreter from a clean Python 3.12 venv."""
import sys
import shutil
from pathlib import Path

src = Path(sys.base_prefix)
dst = Path(__file__).resolve().parents[1]/'runtime'
dst.mkdir(exist_ok=True)
for pattern in ['python*.exe', '*.dll', 'LICENSE.txt']:
    for p in src.glob(pattern):
        shutil.copy2(p, dst/p.name)
for name in ['DLLs', 'Lib', 'tcl']:
    shutil.copytree(src/name, dst/name, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('site-packages', '__pycache__', 'test', 'tests', 'idlelib', 'ensurepip'))
shutil.copytree(Path(sys.prefix)/'Lib/site-packages', dst/'Lib/site-packages', dirs_exist_ok=True,
                ignore=shutil.ignore_patterns('pip', 'pip-*', '__pycache__', 'tests', 'test'))
