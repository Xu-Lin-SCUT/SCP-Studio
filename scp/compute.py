"""SSH deployment and job records for slide-native inference."""
import threading
import io
import json
import re
import shlex
import subprocess
import uuid
import zipfile
from pathlib import Path

from .heatjobs import directory,record
from .remote import Connection

ROOT=Path(__file__).resolve().parents[1]
DEFAULT='~/SCP-Compute'
INSTALL="""import sys,io,zipfile,os,pathlib
os.umask(0o077)
root=pathlib.Path(sys.argv[1]).expanduser()
root.mkdir(parents=True,exist_ok=True)
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as z:
 for name in z.namelist():
    dest=root/name
    if dest.is_symlink() or root.resolve() not in dest.resolve().parents:raise ValueError('Unsafe deployment path')
    if name.startswith('plugins/') and dest.exists():continue
    dest.parent.mkdir(parents=True,exist_ok=True)
    tmp=dest.with_suffix('.'+os.urandom(8).hex())
    tmp.write_bytes(z.read(name))
    tmp.replace(dest)
print('{}')
"""


def bundle():
    payload=io.BytesIO()
    with zipfile.ZipFile(payload,'w',zipfile.ZIP_DEFLATED) as z:
        z.write(ROOT/'scp'/'kfb.py','agent/scp_kfb.py')
        z.write(ROOT/'scp'/'vendor.py','agent/scp_vendor.py')
        for name in ('worker.py','control.py'):
            z.write(ROOT/'compute'/name,'agent/'+name)
        for name in ('versatile_he.onnx','LICENSE.txt','README.txt'):
            z.write(ROOT/'models'/name,'builtin/he/'+name)
        z.write(ROOT/'compute/he.py','builtin/he/inference.py')
        z.writestr('builtin/he/model.json',json.dumps(dict(title='StarDist HE · 平均核中心得分',engine='onnx',
                        tile=256,weights='versatile_he.onnx')))
        z.write(ROOT/'compute/kather.py','plugins/kather/inference.py')
        z.writestr('plugins/kather/model.json',json.dumps(dict(title='Kather ResNet18',engine='torch',
            tile=224,classes='BACK NORM DEB TUM ADI MUC MUS STR LYM'.split(),weights='model.safetensors')))
    return payload.getvalue()


def ssh(host,argv,payload=b'',timeout=120):
    conn=Connection(host)
    command=conn.command[:-1]+[' '.join(shlex.quote(str(a)) for a in argv)]
    from .login import run as run_ssh
    proc = run_ssh(host,command,payload,timeout)
    if proc.returncode:
        raise ValueError(proc.stderr.decode('utf8','replace')[-600:] or 'SSH 命令失败')
    return json.loads(proc.stdout)


def invoke(cfg,body):
    return ssh(cfg['host'],['python3','-B','-c',
        'import os,runpy,sys;runpy.run_path(os.path.expanduser(sys.argv[1]),run_name="__main__")',
        cfg['root']+'/agent/control.py'],json.dumps(body).encode())


def check(q,size):
    out={}
    for k,lo,hi in [('tile',32,1024),('stride',16,1024),('batch',1,32),('scale',1,256),
                    ('cpus',1,16),('mem',1,64),('minutes',1,1440),('classIndex',0,9999)]:
        value=q.get(k)
        if type(value)!=int or not lo<=value<=hi:
            raise ValueError(f'{k} 应为 {lo} 至 {hi} 的整数')
        out[k]=value
    if out['stride']>out['tile'] or out['batch']*out['tile']**2>4194304:
        raise ValueError('步长不能超过块边长，单批最多 4194304 像素')
    rect=q['rect']
    x,y,w,h=rect
    if any(type(v)!=int for v in rect) or min(x,y)<0 or min(w,h)<1 or x+w>size[0] or y+h>size[1]:
        raise ValueError('区域越界')
    if q['mode']=='existing':
        if not re.fullmatch('[0-9]{1,20}',q.get('parent','')) or not q.get('started'):
            raise ValueError('请选择已有作业')
        out.update(parent=q['parent'],started=q['started'])
    devices=('cpu','cuda','auto') if q['mode']=='existing' else ('cpu','cuda')
    if q['device'] not in devices or q['mode'] not in ('slurm','direct','existing'):
        raise ValueError('无效运行方式')
    if not re.fullmatch('[a-zA-Z0-9_.-]{0,80}',q['partition']):
        raise ValueError('分区名无效')
    for k in ('rect','model','digest','mode','device','partition'):
        out[k]=q[k]
    return out


_lock=threading.Lock()


def handle(q,slide=None):
    action=q['action']
    host=q['host']
    Connection(host)
    profile='compute:'+host
    if action=='profiles':
        from . import data
        import sqlite3
        from contextlib import closing
        record(profile)
        with closing(sqlite3.connect(data.DB)) as db:
            return [row[0][8:] for row in db.execute("SELECT id FROM heatjobs WHERE id LIKE 'compute:%' AND body!='{}'")]
    if action=='settings':
        return record(profile) or dict(host=host,root=DEFAULT)
    if action=='forget':
        return record(profile,{})
    if action=='history':
        return record('jobs:'+slide.id).get('items',[])
    if action in ('status','cancel'):
        job=record('job:'+q['key'])
        if not job or job['host']!=host or job['slide']!=slide.id:
            raise ValueError('作业不属于这张切片')
        res=invoke(job,dict(action=action,key=q['key'],job=job['job'],slide=slide.id,output=job['folder'].rsplit('/',1)[0]))
        if res.get('state')=='READY':
            doc=res['result']
            props=doc['properties']['heatmap_info']
            if props['slide']!=slide.id or props['model']!=job['model'] or [props[k] for k in ('x','y','width','height')]!=job['rect']:
                raise ValueError('切片或模型不匹配')
            res['result']=dict(properties=dict(heatmap_info=props),heatmap_info=doc['heatmap_info'])
        return res
    cfg=dict(host=host,root=directory(q['root']))
    for field in ('output','python','runtime'):
        cfg[field]=directory(q[field]) if q.get(field) else ''
    if action in ('deploy','probe','install'):
        if action=='deploy':
            ssh(host,['python3','-B','-c',INSTALL,cfg['root']],bundle())
        info=invoke(cfg,dict(action='probe'))
        if not cfg['python'] and not info.get('hasVenv'):
            for field in ('python','runtime'):
                if not cfg[field] and info.get('defaults',{}).get(field):
                    cfg[field]=directory(info['defaults'][field])
        if action=='install':
            if info['slurm']:
                raise ValueError('集群请选用已有推理环境，登录节点不自动安装')
            ssh(host,['python3','-B','-c',INSTALL_ENV,cfg['root']],timeout=600)
            cfg['python']=cfg['root']+'/venv/bin/python'
        record(profile,cfg)
        return dict(**info,config=cfg)
    if action!='submit' or slide is None or slide.src.conn.host!=host or slide.src.conn.sftp_only:
        raise ValueError('请用当前计算服务器的 SSH 命令模式打开切片')
    size=[slide.w,slide.h]
    args=check(q,size)
    if slide.src.conn.call('stat',slide.src.path)!=slide.src.key:
        raise ValueError('切片已变化')
    key=uuid.uuid4().hex
    req=dict(**cfg,**args,action=action,key=key,slide=slide.id,size=size,
             path=slide.src.path,fingerprint=slide.src.key[:2])
    result=invoke(cfg,req)
    record(profile,cfg)
    job=record('job:'+key,dict(**result,host=host,root=cfg['root'],slide=slide.id,model=args['model'],
                               rect=args['rect'],key=key,mode=args['mode']))
    index='jobs:'+slide.id
    with _lock:
        record(index,dict(items=([job]+record(index).get('items',[]))[:40]))
    return job


INSTALL_ENV="""import pathlib,sys,subprocess
root=pathlib.Path(sys.argv[1]).expanduser()
v=root/'venv'
if not v.exists():subprocess.check_call([sys.executable,'-m','venv',str(v)])
subprocess.check_call([str(v/'bin/python'),'-m','pip','install','--only-binary=:all:','numpy','Pillow','openslide-python','openslide-bin','onnxruntime'],stdout=sys.stderr)
for extra in (['av'],['pyvips','pyvips-binary']):
    subprocess.run([str(v/'bin/python'),'-m','pip','install','--only-binary=:all:',*extra],stdout=sys.stderr)
print('{}')
"""
