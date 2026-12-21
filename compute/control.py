"""Lightweight controller. No ML imports on login nodes."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
os.umask(0o077)

def read(path,default=None):
    return json.loads(path.read_text('utf8')) if path.is_file() else default


def catalog():
    out={}
    for group in (ROOT/'builtin',ROOT/'plugins'):
        for p in sorted(group.glob('*/model.json')):
            if not re.fullmatch('[a-zA-Z0-9_-]{1,60}',p.parent.name):
                continue
            try:
                meta=read(p)
                name=p.parent.name
                plugin=p.parent/'inference.py'
                if name in out or not plugin.is_file() or not (p.parent/meta['weights']).is_file():
                    continue
                out[name]=dict(title=meta['title'],tile=int(meta.get('tile',224)),classes=meta.get('classes',[]),
                   plugin=str(plugin),digest=hashlib.sha256(plugin.read_bytes()).hexdigest(),python=meta.get('python',''),
                   engine=meta.get('engine','torch'),gpu=meta.get('gpu',True) is True and meta.get('engine','torch') in ('torch','onnx'))
            except (KeyError,TypeError,ValueError,OSError):
                continue
    return out


def allocations():
    if not shutil.which('srun') or not shutil.which('squeue'):
        return []
    result=subprocess.run(['squeue','-u',str(os.getuid()),'-t','RUNNING','-h','-o','%i|%P|%L|%C|%b|%S|%j'],
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12)
    rows=[]
    for line in result.stdout.decode('utf8','replace').splitlines():
        parts=line.split('|',6)
        if len(parts)!=7:continue
        job,queue,left,cores,gres,start,name=parts
        if job.isdigit() and cores.isdigit():
            rows.append(dict(id=job,partition=queue,left=left,cpus=int(cores),gres=gres,start=start,name=name))
    return rows


def step_command(q,cmd):
    parent=q.get('parent','')
    row=next((v for v in allocations() if v['id']==parent),None)
    if not row or row['start']!=q.get('started'):
        raise ValueError('作业已结束、重启或不属于当前账号，请重新检测')
    if q['cpus']>row['cpus']:
        raise ValueError('请求 CPU 超出已有分配')
    if q['device']=='auto':
        gpu=q.get('gpu',False) and bool(re.search(r'(?:^|[:,/])gpu(?=[:=,]|$)',row['gres']))
        q['try_gpu']=gpu
    else:
        gpu=q['device']=='cuda'
    return ['srun','--jobid='+parent,'--exact','--exclusive','--immediate=5','--nodes=1','--ntasks=1',
        '--cpus-per-task='+str(q['cpus']),'--time='+str(q['minutes']),
        '--gres='+('gpu:1' if gpu else 'none'),'--job-name=scp-wsi']+cmd


def main(q):
    action=q['action']
    slurm=bool(shutil.which('sbatch'))
    if action=='probe':
        return dict(models=catalog(),slurm=slurm,autoDevice=True,root=str(ROOT),hasVenv=(ROOT/'venv/bin/python').is_file(),
                    defaults=read(ROOT/'defaults.json',{}),cuda=bool(shutil.which('nvidia-smi')),
                    python=sys.executable,envs=[str(p) for p in (Path.home()/'.conda/envs').glob('*/bin/python')][:60],
                    allocations=allocations() if slurm else [],partitions=partitions() if slurm else [])
    key=q['key']
    if not re.fullmatch('[a-f0-9]{32}',key):
        raise ValueError('Invalid key')
    folder=Path(q.get('output') or ROOT/'jobs').expanduser()/key
    if not folder.is_absolute():
        raise ValueError('请填写绝对输出目录')
    if action=='submit':
        if q['mode']=='direct' and slurm and not os.environ.get('SLURM_JOB_ID'):
            raise ValueError('检测到 Slurm，请使用集群模式，禁止在登录节点直接计算')
        if q['mode'] not in ('slurm','direct','existing'):
            raise ValueError('未知运行方式')
        spec=catalog()[q['model']]
        if q['device']=='auto' and q['mode']!='existing':
            raise ValueError('自动设备仅用于已有作业')
        q['gpu']=spec['gpu']
        if q['device']=='cuda' and not spec['gpu']:
            raise ValueError('插件未声明 GPU 支持')
        q['engine']=spec['engine']
        if spec['digest']!=q['digest']:
            raise ValueError('模型插件已更新，请重新检测')
        py=str(Path(spec['python'] or q['python'] or ROOT/'venv/bin/python').expanduser())
        if not Path(py).is_absolute() or not os.access(py,os.X_OK):
            raise ValueError('请指定有执行权限的推理 Python，或一键安装独立环境')
        title=spec['title']
        if spec['classes']:
            title+=' · '+spec['classes'][q['classIndex']]
        q.update(plugin=spec['plugin'],title=title)
        folder.mkdir(parents=True)
        runtime=str(Path(q.get('runtime') or ROOT/'runtime').expanduser())
        env=dict(os.environ,OMP_NUM_THREADS=str(q['cpus']),MKL_NUM_THREADS=str(q['cpus']),
                 OPENBLAS_NUM_THREADS='1',PYTHONPATH=runtime,PYTHONNOUSERSITE='1',
                 PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1')
        cmd=[py,'-B','-s',str(Path(__file__).with_name('worker.py')),str(folder)]
        if q['mode']=='existing':
            if q['device']=='auto' and q['gpu'] and q['engine']=='onnx':
                # Inspect package metadata without importing the runtime on a login node.
                providers=Path(runtime)/'onnxruntime/capi'
                if providers.is_dir() and not list(providers.glob('libonnxruntime_providers_cuda.so*')):
                    q['gpu']=False
            args=step_command(q,cmd)
        (folder/'request.json').write_text(json.dumps(q),'utf8')
        if q['mode']=='existing':
            # A wrapper writes the exit code if srun fails before the worker starts.
            with (folder/'job.log').open('wb') as log:
                proc=subprocess.Popen(['bash','-c','"$@"; echo $? > exit.code','scp-step']+args,
                     cwd=str(folder),env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
            job=q['parent']
        elif q['mode']=='slurm':
            import shlex
            args=['sbatch','--parsable','--job-name=scp-wsi','--ntasks=1','--output='+str(folder/'job.log'),
                '--cpus-per-task='+str(q['cpus']),'--mem='+str(q['mem'])+'G','--time='+str(q['minutes'])]
            if q['partition']:
                args+=['--partition='+q['partition']]
            if q['device']=='cuda':
                args+=['--gres=gpu:1']
            job=subprocess.check_output(args+['--wrap','exec '+' '.join(map(shlex.quote,cmd))],env=env).decode().strip().split(';')[0]
            if not job.isdigit():
                raise ValueError('未收到作业号')
        else:
            with (folder/'job.log').open('wb') as log:
                proc=subprocess.Popen(cmd,env=env,stdout=log,stderr=log,stdin=subprocess.DEVNULL,start_new_session=True)
                job=str(proc.pid)
        (folder/'job').write_text(job)
        return dict(job=job,folder=str(folder),title=title)
    job=(folder/'job').read_text().strip()
    if job!=q['job'] or not job.isdigit():
        raise ValueError('作业号不符')
    info=read(folder/'request.json')
    if info['slide']!=q['slide']:
        raise ValueError('切片不匹配')
    if (folder/'result.json').is_file():
        return dict(state='READY',result=read(folder/'result.json'))
    state='RUNNING'
    if (folder/'error.json').exists():
        state='FAILED'
    elif (folder/'cancelled.json').exists():
        state='CANCELLED'
    elif info['mode']=='existing':
        if (folder/'exit.code').exists():
            state='FAILED'
        elif not any(a['id']==job and a['start']==info['started'] for a in allocations()):
            state='STOPPED'
        elif (folder/'cancel').exists():
            state='CANCELLING'
    elif info['mode']=='slurm':
        state=subprocess.run(['squeue','-h','-j',job,'-o','%T'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.decode().strip()
        if not state:
            state='UNKNOWN'
            if shutil.which('sacct'):
                lines=subprocess.run(['sacct','-nX','-j',job,'-o','State','-P'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout.decode().splitlines()
                if lines:state=lines[0].strip()
    elif not Path('/proc',job).exists():
        state='STOPPED'
    if action=='cancel' and state in ('RUNNING','PENDING','CONFIGURING'):
        (folder/'cancel').touch()
        if info['mode']=='slurm':
            # Never cancel an unrelated job.
            # Only cancel a job whose unique log path matches this request.
            detail=subprocess.check_output(['scontrol','show','job',job]).decode()
            if 'StdOut='+str(folder/'job.log') not in detail:
                raise ValueError('无法核对作业归属')
            subprocess.check_call(['scancel',job])
        state='CANCELLING'
    log=folder/'job.log'
    tail=''
    if log.exists():
        with log.open('rb') as f:
            f.seek(max(0,log.stat().st_size-1600))
            tail=f.read().decode('utf8','replace')
    return dict(state=state,progress=read(folder/'progress.json',{}),log=tail,error=read(folder/'error.json',''))


def partitions():
    if not shutil.which('sinfo'):return []
    p=subprocess.run(['sinfo','-h','-o','%P'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    return [v.strip('*') for v in p.stdout.decode().splitlines()][:100]


if __name__=='__main__':
    print(json.dumps(main(json.load(sys.stdin))))
