"""Only native-picker approved Python environments can run the fixed ONNX worker."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import numpy as np

from .onnx_worker import PROVIDERS
_driver=None
_extra=Path(__file__).resolve().parents[1]/'accelerators'/'directml'
def invoke(python,extra=None,args=(),data=None):
    options=['-I','-X','utf8']
    if extra:
        options+=['-c',"import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_path(sys.argv.pop(1),run_name='__main__')",str(extra)]
    env=os.environ.copy()
    if getattr(sys,'frozen',False):
        if 'LD_LIBRARY_PATH_ORIG' in env:env['LD_LIBRARY_PATH']=env['LD_LIBRARY_PATH_ORIG']
        else:env.pop('LD_LIBRARY_PATH',None)
    try:
        r=subprocess.run([str(python),*options,str(Path(__file__).with_name('onnx_worker.py')),*args],input=data or b'',capture_output=True,
            timeout=120 if args else 25,env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except (OSError,subprocess.TimeoutExpired) as e:raise ValueError('无法启动本机 Python 或运行超时') from e
    if r.returncode:raise ValueError('请检查 NumPy、ONNX Runtime 和显卡驱动。'+r.stderr.decode('utf8','replace')[-350:])
    return r.stdout

def environments(selected=None):
    global _driver
    import onnxruntime as ort
    if selected:
        path=Path(selected)
        if not path.is_absolute() or not path.is_file() or not re.fullmatch(r'python(?:3(?:[.]\d+)?)?(?:[.]exe)?',path.name,re.I):
            raise ValueError('请选择可信环境中的 python.exe 或 python3')
        version,providers=json.loads(invoke(path))
        _driver=(path,version,providers)
    items=[]
    def add(key,label,version,providers):
        items.append(dict(id=key,label=label+' · ORT '+version,devices=[k for k,v in PROVIDERS.items() if v in providers]))
    add('builtin','内置环境',ort.__version__,ort.get_available_providers())
    if sys.platform=='win32' and not getattr(sys,'frozen',False) and (_extra/'onnxruntime').is_dir():
        try:
            version,providers=json.loads(invoke(sys.executable,_extra))
            if 'DmlExecutionProvider' in providers:add('dml','本机 GPU · DirectML',version,['DmlExecutionProvider'])
        except (ValueError,ImportError):pass
    if _driver:add(hashlib.sha256(str(_driver[0]).encode()).hexdigest(),str(_driver[0]),*_driver[1:])
    return items

def external_candidates(env,device,path,digest,pixels,grid,threshold):
    driver=_driver
    if env=='dml' and device=='directml' and not getattr(sys,'frozen',False) and (_extra/'onnxruntime').is_dir():
        python,extra=sys.executable,_extra
    elif driver and env==hashlib.sha256(str(driver[0]).encode()).hexdigest():
        python,extra=driver[0],None
    else:raise ValueError('请重新选择本机环境')
    buf=io.BytesIO()
    np.save(buf,pixels,allow_pickle=False)
    result=invoke(python,extra,[str(path),digest,device,str(grid),str(threshold)],buf.getvalue())
    with np.load(io.BytesIO(result),allow_pickle=False) as arrays:
        return tuple(arrays[k] for k in ('arr_0','arr_1','arr_2'))
