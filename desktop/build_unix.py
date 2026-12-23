"""Build from the repository root on native macOS or Linux."""
import sys
from pathlib import Path
import subprocess

args = [sys.executable,'-m','PyInstaller','--clean','--noconfirm','--onedir',
        '--name','SCP Studio','--paths','.', '--add-data','web:web',
        '--add-data','models:models','--add-data','scp/onnx_worker.py:scp','--add-data','scp/kfb.py:scp','--add-data','scp/vendor.py:scp','--add-data','compute/*.py:compute',
        '--collect-binaries','onnxruntime','--collect-all','shapely','--collect-all','h5py','--collect-all','nacl',
        '--add-data','slides/CMU-1-Small-Region.svs:slides',
        '--collect-all','openslide_bin','--collect-all','imagecodecs',
        '--collect-all','openslide','--collect-all','PIL',
        '--exclude-module','matplotlib','--exclude-module','IPython']
if sys.platform=='darwin':
    args += ['--windowed','--osx-bundle-identifier','org.scpstudio.viewer']
subprocess.run(args+['desktop/unix.py'],check=True)
