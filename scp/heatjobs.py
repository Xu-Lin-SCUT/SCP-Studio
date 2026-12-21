"""Slurm jobs for the currently open SSH slide. Never replay a submission."""
import io
import json
import re
import subprocess
from .remote import external_environment
import uuid
from PIL import Image


def record(slide_id, value=None):
    import sqlite3
    from contextlib import closing
    from . import data
    with closing(sqlite3.connect(data.DB,timeout=8)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS heatjobs (id TEXT PRIMARY KEY, body TEXT)')
        if value is not None:
            db.execute('INSERT OR REPLACE INTO heatjobs VALUES (?,?)',(slide_id,json.dumps(value)))
        row=db.execute('SELECT body FROM heatjobs WHERE id=?',(slide_id,)).fetchone()
        return json.loads(row[0]) if row else {}

DEFAULT_ROOT = '~/SCP-Models'


def directory(path):
    if not isinstance(path,str) or not re.fullmatch(r'(?:~)?/[\w .+/\-]{1,500}',path) or '..' in path.split('/'):
        raise ValueError('请输入绝对目录或 ~/ 开头的目录，不支持特殊字符和上级路径')
    if not path.strip('~/ '):raise ValueError('请选择具体目录')
    return path.rstrip('/')


def resolve(conn,path):
    path = directory(path)
    if path.startswith('~/'):
        path = directory(conn.call('home','')+path[1:])
    return path


def execute(conn,root,args,payload=b''):
    import shlex
    # Use one shell-quoted command. Only the fixed runner and validated arguments are allowed.
    cmd = conn.command[:-1] + ['cd -- '+shlex.quote(root)+' && '+shlex.join(args)]
    try:
        proc = subprocess.run(cmd,input=payload,capture_output=True,timeout=90,
                              env=external_environment(),creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:
        raise ValueError('SSH 超时，请检查作业目录和队列，避免重复提交')
    if proc.returncode:
        raise ValueError('请检查服务器模型目录和 Slurm 权限。'+proc.stderr.decode('utf8','replace')[-400:])
    return proc.stdout.decode('utf8').strip()


def patch_image(slide,rect,scale,mode):
    x,y,w,h = rect
    if min(x,y)<0 or min(w,h)<16 or x+w>slide.w or y+h>slide.h:
        raise ValueError('区域超出切片范围或小于 16 像素')
    if scale<1 or scale & (scale-1) or scale.bit_length()-1>slide.maxlevel:
        raise ValueError('无效的降采样倍数')
    z = slide.maxlevel-(scale.bit_length()-1)
    size = ((w+scale-1)//scale,(h+scale-1)//scale)
    if min(size)<16 or max(size)>2048:
        raise ValueError('推理输入每边需为 16 至 2048 像素，请调整区域或降采样')
    l,t = x//scale,y//scale
    r,b = (x+w+scale-1)//scale,(y+h+scale-1)//scale
    out = Image.new('RGB',(r-l,b-t))
    for row in range(t//512,(b+511)//512):
        for col in range(l//512,(r+511)//512):
            out.paste(slide.read(z,col,row,mode),(col*512-l,row*512-t))
    if scale>1:
        out = out.resize(size,Image.Resampling.BILINEAR,box=(x/scale-l,y/scale-t,(x+w)/scale-l,(y+h)/scale-t))
    return out


def run(slide, data):
    if slide is None or not hasattr(slide,'src'):
        raise ValueError('请先通过 SSH 打开切片')
    conn = slide.src.conn
    if conn.sftp_only or not conn.sftp_command:
        raise ValueError('作业需要 SSH 命令权限，请关闭仅 SFTP 模式')
    prefix = slide.id + '-'
    action = data['action']
    settings = 'server:'+conn.host
    if action == 'last':
        return record(slide.id)
    if action == 'settings':
        return record(settings)
    if action == 'models':
        root = resolve(conn,data.get('root',DEFAULT_ROOT))
        models = json.loads(execute(conn,root,['cat','heatmap/models.json']))
        return {k:dict(title=str(v['title'])[:80],channels=v['channels']) for k,v in models.items()
                if re.fullmatch('[a-zA-Z0-9_-]{1,80}',k) and v['channels'] in (1,3)}
    if action == 'submit':
        rect = list(map(int,data['rect']))
        scale = int(data.get('scale',1))
        model = data.get('model','versatile_he')
        if not re.fullmatch('[a-zA-Z0-9_-]{1,80}',model):
            raise ValueError('无效模型名')
        root = resolve(conn,data.get('root',DEFAULT_ROOT))
        output = resolve(conn,data['output']) if data.get('output') else root+'/heatmap/jobs'
        if conn.call('stat',slide.src.path) != slide.src.key:
            raise ValueError('切片已变化，请重新打开')
        channels = int(getattr(getattr(slide,'fluorescence',None),'channels',0) or 0)
        mode = 'rgb'
        if channels:
            ch = int(data.get('channel',0))
            if not 0<=ch<channels or model=='versatile_he':
                raise ValueError('请选择荧光模型和核染通道')
            mode = ','.join('1' if i==ch else '0' for i in range(channels))
        buf = io.BytesIO()
        patch_image(slide,rect,scale,mode).save(buf,'PNG')
        key = prefix + uuid.uuid4().hex
        args = ['bash','heatmap/submit.sh',action,output,key,model,*map(str,rect),str(scale)]
        reply = execute(conn,root,args,buf.getvalue())
        if not re.fullmatch('[0-9]+',reply):
            raise ValueError('未收到作业号，请检查队列后再提交')
        config = dict(root=root,output=output if data.get('output') else '',model=model)
        record(settings,config)
        return record(slide.id,dict(key=key,job=reply,rect=rect,root=root,output=output,model=model,scale=scale))
    if action != 'status':
        raise ValueError('未知操作')
    key = data['key']
    job = record(slide.id)
    if key!=job.get('key') or not key.startswith(prefix) or not re.fullmatch('[a-f0-9]{24}-[a-f0-9]{32}',key):
        raise ValueError('作业与当前切片不匹配')
    root = resolve(conn,job.get('root',DEFAULT_ROOT))
    output = job.get('output',root+'/heatmap/jobs')
    reply = execute(conn,root,['bash','heatmap/submit.sh',action,output,key])
    if reply.startswith('{'):
        doc = json.loads(reply)
        props = doc['properties']['heatmap_info']
        if [props[k] for k in ('x','y','width','height')]!=job['rect'] or props.get('model')!=job.get('model'):
            raise ValueError('结果区域或模型与作业不一致')
        return dict(state='READY',result=dict(properties={'heatmap_info':props},heatmap_info=doc['heatmap_info']))
    return dict(state=reply[:64])
