"""Loopback-only, local workstation HTTP service. No external file URLs or uploads."""
import argparse
import os
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
from pathlib import Path, PurePosixPath
import subprocess
import sys
import threading
import tempfile
from urllib.parse import urlsplit, parse_qs, unquote
import webbrowser
import http.client

import numpy as np
import psutil
from scp.data import ROOT, draft, register, matrix_file, LegacyResults, jsonable, nuclei_file, annotation_pkl, preferences, recent, locations
from scp.slides import Store, EXT
from scp import exchange, matching, login, heat

WEB = ROOT/'web'
store = Store()
from scp.staging import NeedsCopy
from scp.remote import Connection, Remote, aliases, BROWSE_EXT
remote_lock = threading.Lock()
connections = {}
remote = OrderedDict()
remote_paths = {}
startup = None


def remember_remote(slide):
    with remote_lock:
        remote_paths[slide.id] = (slide.src.conn, slide.src.path)
        remote[slide.id] = slide
        remote.move_to_end(slide.id)
        # Keep approved temporary files until their owning tab is released.
        ordinary = [k for k,r in remote.items() if not getattr(r,'staged',None)]
        for old in ordinary[:-4]:
            remote.pop(old)


def get_remote(key):
    with remote_lock:
        if key in remote:
            remote.move_to_end(key)
            return remote[key]
        if key not in remote_paths:
            return None
        conn, path = remote_paths[key]
    slide = Remote(conn, path)
    if slide.id != key:
        raise ValueError('远程切片已变化，请重新打开')
    remember_remote(slide)
    return slide
folder = ROOT/'slides'
result_folder = None
test_tiles = None


def use_public_test():
    """Limit a temporary range cache to verified data. Never list it as a normal slide."""
    global folder, test_tiles
    import scp.data
    scp.data.DB = ROOT/'.local'/'nd'/'cases.sqlite3'
    folder = ROOT/'.local'/'nd'
    test_tiles = json.loads((folder/'verified.json').read_text())
    path=folder/'Hamamatsu-1.ndpi'
    if path.stat().st_size!=6901027524 or path.stat().st_mtime_ns!=test_tiles['mtime']:
        raise ValueError('未验证的 NDPI 缓存')
    test_tiles.update(requests=[],rejected=[])
dialog_lock = threading.Lock()
export_slot = threading.Lock()
export_state = {}


def picker_dir(scope):
    previous=locations(scope)
    if previous:
        return previous[0]['path']
    if scope=='localSlides':
        for item in recent():
            path=Path(item)
            if path.parent!=ROOT/'slides' and not path.parent.name.startswith('scp-patch-'):
                return str(path.parent)
    return ''


def ssh_scope(kind):
    if kind=="heat":return "sshHeat"
    if not kind:return 'sshSlides'
    if kind in ('labels','results','marks','array','arrayInfo'):return 'sshLabels'
    if kind in ('export','tasks','matrix'):return 'ssh'+kind.capitalize()
    raise ValueError('未知目录用途')


def ssh_options(kind,slide_id=None):
    saved=locations(ssh_scope(kind))
    slides=locations('sshSlides')
    legacy=preferences().get('sshLast')
    if legacy and not any(r['host']==legacy['host'] for r in slides):
        slides.append(legacy)
    if not kind:saved=slides
    with remote_lock:
        entry=remote_paths.get(slide_id)
        active=entry[0].host if entry and entry[0] else None
    return dict(profiles=login.profiles(),hosts=aliases(),extensions=sorted(BROWSE_EXT),locations=saved,slides=slides,active=active)


def browse(kind):
    scope='localHeat' if kind=='heat' else 'localResults' if kind in ('results','resultFolder') else 'localSlides'
    with dialog_lock:
        value = subprocess.check_output([sys.executable, str(ROOT/'picker.py'), kind, picker_dir(scope)], timeout=600,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return value.decode('utf-8').strip()


array_dir=None
array_lock=threading.Lock()

def array_image(a,name,index):
    import hashlib
    from PIL import Image
    global array_dir
    if a.shape[0]*a.shape[1]>4194304 or not np.isfinite(a).all() or a.min()<0 or a.max()>255:
        raise ValueError('需要 0 至 255 的 RGB 图像块')
    pixels=np.rint(a*255 if a.dtype.kind=='f' and a.max()<=1 else a).astype('u1')
    digest=hashlib.sha256(pixels.tobytes()).hexdigest()[:16]
    with array_lock:
        if array_dir is None:
            array_dir=tempfile.TemporaryDirectory(prefix="scp-patch-",ignore_cleanup_errors=True)
        path=Path(array_dir.name)/f"PanNuke-{int(index)}-{digest}.png"
        if not path.exists():
            if sum(p.stat().st_size for p in path.parent.iterdir())>128<<20:
                raise ValueError('临时图块已满，请先导出标注再重启')
            Image.fromarray(pixels).save(path)
        return dict(id=store.add(path))

def save_dialog(name):
    with dialog_lock:
        return subprocess.check_output([sys.executable,str(ROOT/'picker.py'),'save',name,picker_dir('localExport')],
            timeout=600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)).decode('utf8').strip()


def save_export(name, payload):
    if not name or len(name)>250 or any(ch in name for ch in '/\\:\0'):
        raise ValueError('导出文件名无效')
    suffix=Path(name).suffix.lower()
    if suffix not in {'.json','.pkl','.png','.npy','.geojson','.xml','.csv','.mat','.zip'}:
        raise ValueError('不支持该导出类型')
    selected=save_dialog(name)
    if not selected:
        return dict(saved=False)
    dest=Path(selected)
    if dest.suffix.lower()!=suffix:
        raise ValueError('请保留文件扩展名 '+suffix)
    with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as tmp:
        path=Path(tmp.name)
    try:
        path.write_bytes(payload)
        os.replace(path,dest)
    finally:
        path.unlink(missing_ok=True)
    locations('localExport',directory=dest.parent)
    return dict(saved=True,path=str(dest))


IMPORT_EXT={ 'heat':heat.EXT, 'arrayInfo':('.npy',), 'array':('.npy',), 'labels':('.pkl','.pickle','.npy','.mat','.json','.xml','.csv','.png','.geojson'), 'marks':('.json',), 'results':('.json','.pkl','.pickle'), 'matrix':('.npy',), 'tasks':('.json',) }


def import_ssh(conn,target,kind,trusted=False,options=None):
    suffix=PurePosixPath(target).suffix.lower()
    if suffix not in IMPORT_EXT.get(kind,()):
        raise ValueError('文件类型与导入用途不匹配')
    if suffix in ('.pkl','.pickle') and not trusted:
        raise ValueError('请先确认 PKL 来源可信')
    if kind=='heat':return heat.load(target,conn)
    key=conn.call('stat',target)
    size=key[0]
    if kind=='arrayInfo':
        return exchange.npy_spec(conn.call('read',target,key=key,offset=0,size=min(size,65536)))
    if kind in ('array','labels') and suffix=='.npy':
        def read(offset,n):
            if offset+n>size:raise ValueError('NPY 未完整保存')
            return b''.join(conn.call('read',target,key=key,offset=i,size=min(4<<20,offset+n-i))
                            for i in range(offset,offset+n,4<<20))
        if kind=='array':
            return array_image(exchange.npy_slice(read(0,min(size,65536)),read,int(options['index']),3),target,options['index'])
        a=exchange.npy_slice(read(0,min(size,65536)),read,int(options['index']))
        return exchange.decode(a,suffix,selected=options['name'],dims=options['dims'])
    if not 0<size<=(2048 if kind=='matrix' else 128<<20):
        raise ValueError('文件为空或超过上限（矩阵 2 KiB，其他文件 128 MiB）')
    buf=io.BytesIO()
    for offset in range(0,size,4<<20):
        n=min(4<<20,size-offset)
        chunk=conn.call('read',target,key=key,offset=offset,size=n)
        if len(chunk)!=n: raise ValueError('远程文件读取不完整')
        buf.write(chunk)
    buf.seek(0)
    if kind=='labels' and suffix not in ('.pkl','.pickle'):
        return exchange.decode(buf.getvalue(),suffix,selected=options['name'],dims=options['dims'])
    if kind=='matrix':
        return register(dict(matrix=np.load(buf,allow_pickle=False)))
    if suffix=='.json':
        return json.load(buf)
    return LegacyResults(buf).load()


def match_labels(data):
    """Search only the selected slide's directory; decode only the selected candidate."""
    key=data['id']
    with remote_lock:
        entry=remote_paths.get(key)
    if entry:
        conn,path=entry
        image=PurePosixPath(path)
    else:
        conn=None
        with store.lock:
            image=store.paths.get(key)
        if not image:raise ValueError('请重新打开切片')
        if array_dir and image.parent==Path(array_dir.name):
            return [] if 'name' not in data else None
    directory=image.parent
    if conn:
        names=(n for n,d in conn.call('companions',str(directory)) if not d)
        found=matching.candidates(image.name,names,IMPORT_EXT['labels'])
    else:
        with os.scandir(directory) as entries:
            found=matching.candidates(image.name,(f.name for f in entries
                if f.name.lower().endswith(IMPORT_EXT['labels'])
                and f.is_file(follow_symlinks=False)),IMPORT_EXT['labels'])
    if 'name' not in data:return found
    name=data['name']
    if not any(item['name']==name for item in found):
        raise ValueError('候选标注已变化，请重新匹配')
    target=directory/name
    suffix=target.suffix.lower()
    binary=suffix in ('.pkl','.pickle')
    trusted=data.get('trusted') is True
    if binary and not trusted:raise ValueError('请先确认 PKL 来源可信')
    slide=get_remote(key) if entry else store.get(key)
    options=dict(name=image.name,dims=[slide.w,slide.h],index=data.get('index'))
    inspect=suffix=='.npy' and options['index'] is None
    if conn:
        return import_ssh(conn,str(target),'arrayInfo' if inspect else 'labels',trusted,options)
    if target.is_symlink() or target.resolve().parent!=directory:
        raise ValueError('请选择同目录中的普通文件')
    with target.open('rb') as f:
        if suffix=='.npy':
            header=f.read(65536)
            if inspect:return exchange.npy_spec(header)
            def read(offset,length):
                f.seek(offset)
                return f.read(length)
            raw=exchange.npy_slice(header,read,int(options['index']))
        else:
            raw=f.read((128<<20)+1)
            if len(raw)>128<<20:raise ValueError('标注文件超过 128 MiB')
            if binary:return LegacyResults(io.BytesIO(raw)).load()
    return exchange.decode(raw,suffix,selected=image.name,dims=options['dims'])


def paired_result(key):
    directory = result_folder
    if not directory:
        raise ValueError('请先选择本机结果文件夹')
    with remote_lock:
        entry = remote_paths.get(key)
    if entry:
        stem = PurePosixPath(entry[1]).stem
    else:
        with store.lock:
            slide = store.paths.get(key)
        if slide is None:
            raise ValueError('请重新打开切片')
        stem = slide.stem
    if not stem or any(c in stem for c in '/\\:'):
        raise ValueError('切片名无法匹配本机文件，请手动导入 PKL')
    result = directory/(stem+'.pkl')
    if not result.is_file() or result.resolve().parent != directory.resolve():
        raise ValueError('在本机结果目录中未找到 '+result.name)
    with result.open('rb') as file:
        return LegacyResults(file).load()


def library():
    files = []
    entry=folder.with_suffix(folder.suffix+'.mrxs')
    if (folder/'Slidedat.ini').is_file() and entry.is_file():
        files.append(dict(name=entry.name,id=store.add(entry),size=entry.stat().st_size))
    for p in sorted(folder.iterdir(), key=lambda f: (f.name.startswith('Benchmark-'), f.name.casefold())):
        if p.is_dir() and not p.is_symlink() and test_tiles is None:
            try:
                nested=None
                for item in p.iterdir():
                    if item.suffix.lower() not in EXT or item.is_symlink() or not item.is_file():
                        continue
                    nested=item
                    if not matching.is_mask(item.name):break
            except OSError:
                continue
            if nested:
                files.append(dict(name=p.name+'/'+nested.name, id=store.add(nested),size=nested.stat().st_size))
        elif p.suffix.lower() in EXT and p.is_file():
            files.append(dict(name=p.name, id=store.add(p), size=p.stat().st_size))
    history = []
    for value in recent():
        p = Path(value)
        try:
            if p.is_file():
                history.append(dict(name=p.name, id=store.add(p), size=p.stat().st_size))
        except OSError:
            continue
    return dict(nativeSave=bool(getattr(sys,"frozen",False)),startup=startup, files=files, folder=str(folder), preferences=preferences(), history=history)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def handle(self):
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection=True

    def log_message(self, *args):
        pass

    def send_data(self, body, ctype='application/json', status=200, cache=False):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, default=jsonable, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'private, max-age=3600' if cache else 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        global folder, result_folder
        host = '127.0.0.1:'+str(self.server.server_port)
        landing = self.command == 'GET' and self.path == '/'
        if self.headers.get('Host') != host or (not landing and (self.headers.get('Origin', 'http://'+host) != 'http://'+host or self.headers.get('Sec-Fetch-Site', 'none') not in ('same-origin', 'none'))):
            self.close_connection = True
            return self.send_data({'error': '仅允许本机工作台访问'}, status=403)
        url = urlsplit(self.path)
        path = url.path
        if self.command == 'POST':
            n = int(self.headers.get('Content-Length', 0))
            if self.headers.get('X-SCP') != '1' or n > 128*1024**2:
                self.close_connection = True
                return self.send_data({'error': '请求无效或超过 128 MiB'}, status=400)
            raw = self.rfile.read(n)
            if len(raw)!=n:
                raise ValueError('请求数据不完整')
            if path == '/api/ssh/export':
                args=parse_qs(url.query)
                target=args['path'][0]
                dest=PurePosixPath(target)
                if (not raw or not target.startswith('/') or target.startswith('//') or len(target)>4096
                        or '..' in dest.parts or any(ord(c)<32 for c in target)
                        or dest.name.startswith('.') or str(dest)!=target
                        or dest.suffix.lower() not in {'.json','.pkl','.png','.npy','.geojson','.xml','.csv','.mat','.zip'}):
                    raise ValueError('请填写有效的服务器目录和导出文件名')
                Connection(args['host'][0],sftp_only=True).export_new(target,raw)
                locations('sshExport',args['host'][0],str(dest.parent),True)
                return self.send_data(dict(saved=True,path=target))
            if path == '/api/export':
                return self.send_data(save_export(unquote(url.query),raw))
            if path == '/api/array-info':
                return self.send_data(exchange.npy_spec(raw[:65536]))
            if path == '/api/array-image':
                index=int(parse_qs(url.query)['index'][0])
                a=exchange.npy_slice(raw[:65536],lambda off,n:raw[off:off+n],0,3)
                return self.send_data(array_image(a,'images.npy',index))
            if path == '/api/trusted-result':
                if self.headers.get('X-SCP-Trusted')!='1':
                    raise ValueError('请确认 PKL 来源可信')
                return self.send_data(LegacyResults(io.BytesIO(raw)).load())
            if path == '/api/labels':
                args=parse_qs(url.query)
                ext=args['ext'][0]
                if ext not in IMPORT_EXT['labels'] or ext in ('.pkl','.pickle'):raise ValueError('不支持的文件类型')
                return self.send_data(exchange.decode(raw,ext,int(args['index'][0]),args['name'][0],
                                      [int(args['width'][0]),int(args['height'][0])]))
            if path == '/api/matrix/read':
                if len(raw) > 2048:
                    raise ValueError('配准矩阵过大')
                m = np.load(io.BytesIO(raw), allow_pickle=False)
                return self.send_data(register(dict(matrix=m)))
            data = json.loads(raw)
            if path == '/api/heat':
                if data['action']=='open':
                    selected=browse('heat')
                    if not selected:return self.send_data(None)
                    result=heat.load(selected)
                    locations('localHeat',directory=Path(selected).parent)
                else:result=heat.request(data)
                return self.send_data(result,'image/png' if isinstance(result,bytes) else 'application/json')
            if path == '/api/ssh/login':
                return self.send_data(login.login(data))
            if path == '/api/ssh/logout':
                login.logout(data['host'])
                return self.send_data(dict(ok=True))
            if path == '/api/release-detail':
                key = data['id']
                with remote_lock:
                    slide = remote.get(key)
                    if slide and slide.staged:
                        remote.pop(key)
                        remote_paths.pop(key,None)
                if slide is None:
                    with store.lock:
                        slide = store.slides.get(key)
                raster = getattr(slide,'raster',None)
                if raster is not None:
                    raster.release_detail()
                return self.send_data(dict(ok=True))
            if path == '/api/ssh/refine':
                with remote_lock:
                    source = remote.get(data['id'])
                if source is None:
                    raise ValueError('请重新打开切片')
                return self.send_data(dict(progress=source.refine()))
            if path == '/api/ssh/options':
                return self.send_data(ssh_options(data.get('kind'),data.get('slideId')))
            if path in ('/api/ssh/list','/api/ssh/open','/api/ssh/import'):
                host, target = data['host'], data['path']
                if test_tiles is not None or (target and not target.startswith('/')) or len(target)>4096:
                    raise ValueError('请输入服务器绝对路径')
                files_only = data.get('sftpOnly') is True
                endpoint = host,files_only
                with remote_lock:
                    if endpoint not in connections:
                        for old in list(connections):
                            if (login.password_host(old[0]) and old[0] not in login.sessions) or connections[old].failed:
                                connections.pop(old)
                        if len(connections)>=4:
                            raise ValueError('连接数已达上限，请重启客户端')
                        connections[endpoint]=Connection(host,sftp_only=files_only)
                    conn=connections[endpoint]
                if path.endswith('/list'):
                    target = target or conn.call('home','')
                    kind=data.get('kind')
                    if kind=='export':
                        rows=[(name,d) for name,d in conn.call('companions',target) if d]
                    elif kind in IMPORT_EXT:
                        rows=[(name,d) for name,d in conn.call('companions',target)
                              if d or name.lower().endswith(IMPORT_EXT[kind])]
                    else:
                        rows = conn.call('list', target)
                    entry=None
                    if not kind and not rows and target.rstrip('/'):
                        candidate=target.rstrip('/')+'.mrxs'
                        try:
                            conn.call('stat',candidate)
                            entry=candidate
                        except ValueError:
                            pass
                    if kind!='export':
                        locations(ssh_scope(kind),host,target,files_only)
                    return self.send_data(dict(path=target,rows=rows,sftpOnly=conn.sftp_only,entry=entry))
                if not target:
                    raise ValueError('请选择文件或填写完整路径')
                if path.endswith('/import'):
                    payload=import_ssh(conn,target,data['kind'],data.get('trusted') is True,data.get('options'))
                    if data['kind']!='arrayInfo':
                        locations(ssh_scope(data['kind']),host,str(PurePosixPath(target).parent),files_only)
                    return self.send_data(dict(payload=payload))
                with remote_lock:
                    known = next((r for r in reversed(remote.values())
                                  if r.src.conn is conn and r.src.path==target),None)
                if known is not None and known.src.key==conn.call('stat',target):
                    slide=known
                else:
                    try:
                        slide=Remote(conn,target,copy_size=data.get('copySize'))
                    except NeedsCopy as exc:
                        return self.send_data(dict(copySize=exc.size,question=str(exc)))
                remember_remote(slide)
                info=slide.info()
                locations('sshSlides',host,str(PurePosixPath(target).parent),files_only)
                return self.send_data(info)
            if path == '/api/preferences':
                return self.send_data(preferences(data))
            if path == '/api/result-folder':
                picked = browse('resultFolder')
                if picked:
                    result_folder = Path(picked)
                    locations('localResults',directory=result_folder)
                return self.send_data(dict(folder=str(result_folder or '')))
            if path == '/api/match-labels':
                return self.send_data(match_labels(data))
            if path == '/api/paired-result':
                return self.send_data(paired_result(data['id']))
            if path == '/api/open':
                kind = data['kind']
                if kind not in ('file', 'folder', 'results'):
                    raise ValueError('未知选择类型')
                result = browse(kind)
                if not result:
                    return self.send_data(None)
                if kind=='file' and Path(result).suffix.lower() in BROWSE_EXT-EXT:
                    info=heat.load(result)
                    locations('localHeat',directory=Path(result).parent)
                    return self.send_data(dict(heat=info))
                if kind == 'folder':
                    folder = Path(result)
                    listing=library()
                    locations('localSlides',directory=folder)
                    return self.send_data(listing)
                if kind == 'results':
                    with open(result, 'rb') as file:
                        payload=LegacyResults(file).load()
                    locations('localResults',directory=Path(result).parent)
                    return self.send_data(payload)
                return self.send_data(dict(id=store.add(result)))
            if path == '/api/register':
                return self.send_data(register(data))
            if path == '/api/matrix':
                return self.send_data(matrix_file(data), 'application/octet-stream')
            if path == '/api/dataset-progress':
                state=export_state.get(data['token'])
                if not state:return self.send_data({})
                if data.get('cancel'):state['cancel']=True
                return self.send_data(dict(state))
            if path == '/api/stain-matrix':
                from scp.stains import matrix
                return self.send_data(matrix(get_remote(data['id']) or store.get(data['id']),
                    data['scheme'],data['method'],data.get('rows')))
            if path == '/api/local-engines':
                from scp.local_engine import environments
                selected=browse('python') if data.get('choose') else None
                return self.send_data([] if selected=='' else environments(selected))
            if path == '/api/models':
                from scp.inference import MODELS,ROOT as model_dir
                return self.send_data([m for m in MODELS if (model_dir/(m+'.onnx')).is_file()])
            if path == '/api/compute':
                from scp.compute import handle
                slide=None
                if data.get('action') in ('history','submit','cancel','status'):
                    slide=get_remote(data['id'])
                    if slide is None or slide.src.conn.host!=data.get('host'):
                        raise ValueError('请打开该服务器上的切片')
                return self.send_data(handle(data,slide))
            if path == '/api/heatjob':
                from scp.heatjobs import run
                return self.send_data(run(get_remote(data['id']),data))
            if path == '/api/predict':
                from scp.inference import predict
                slide=get_remote(data['id']) or store.get(data['id'])
                return self.send_data(predict(slide,data))
            if path == '/api/dataset':
                slide=get_remote(data['id']) or store.get(data['id'])
                if not export_slot.acquire(False):raise ValueError('另一个导出任务正在运行')
                try:
                    token=data.get('token','')
                    state=export_state[token]=dict(current=0,total=0)
                    def tick(current,total):
                        if state.get('cancel'):raise ValueError('已停止导出')
                        state.update(current=current,total=total)
                    result=exchange.export(slide,data,tick)
                    if len(result)>128<<20:raise ValueError('导出文件超过 128 MiB')
                    return self.send_data(result,'application/octet-stream')
                finally:
                    export_state.clear()
                    export_slot.release()
            if path == '/api/annotation-pkl':
                return self.send_data(annotation_pkl(data), 'application/octet-stream')
            if path == '/api/nuclei':
                return self.send_data(nuclei_file(data), 'application/octet-stream')
            if path == '/api/draft' and (data['id'] in store.paths or data['id'] in remote_paths):
                return self.send_data(draft(data['id'], data))
        elif path == '/api/library':
            return self.send_data(library())
        elif path == '/api/health':
            mem = psutil.Process().memory_info()
            return self.send_data(dict(service='SCP Studio', test=test_tiles, rss=mem.rss, peak=getattr(mem, 'peak_wset', None),
                                       bytes=store.bytes, hits=store.hits, misses=store.misses))
        elif path.startswith('/api/stain/'):
            from scp.stain_hint import detect
            key=path.split('/')[-1]
            slide=get_remote(key) or store.get(key)
            return self.send_data(detect(slide))
        elif path.startswith('/api/slide/'):
            key = path.split('/')[-1]
            source = get_remote(key)
            if source:
                return self.send_data(dict(**source.info(), **draft(key)))
            info = store.get(key).info()
            info['sample'] = Path(info['path']) == ROOT/'slides'/'CMU-1-Small-Region.svs'
            if not array_dir or Path(info['path']).parent!=Path(array_dir.name):
                recent(info['path'])
                if not info['sample'] and not test_tiles:
                    locations('localSlides',directory=Path(info['path']).parent)
            return self.send_data(dict(**info, **draft(key)))
        elif path.startswith('/tiles/'):
            _, _, key, z, x, y = path.split('/')
            if test_tiles is not None:
                coords=[int(z),int(x),int(y)]
                test_tiles['requests'].append(coords)
                if int(z)>13 and coords not in test_tiles['verified']:
                    test_tiles['rejected'].append(coords)
                    raise ValueError('未缓存原片范围')
            mode = parse_qs(url.query).get('mode', ['rgb'])[0]
            buf = store.tile(key, int(z), int(x), int(y), mode, get_remote(key))
            return self.send_data(buf, 'image/jpeg', cache=True)
        elif path == '/' or path.count('/') == 1:
            file = WEB/(path.strip('/') or 'index.html')
            if file.is_file() and file.resolve().parent == WEB:
                mime = {'.js': 'text/javascript', '.svg': 'image/svg+xml'}.get(
                    file.suffix) or mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
                return self.send_data(file.read_bytes(), mime)
        self.send_data(dict(error='未找到资源'), status=404)

    def do_GET(self):
        try:
            self.dispatch()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as err:
            self.close_connection = True
            try:
                self.send_data(dict(error=str(err) or type(err).__name__), status=400)
            except OSError:
                pass

    do_POST = do_GET


class Server(ThreadingHTTPServer):
    request_queue_size = 64

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(120)
        return sock, addr


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', default=18763, type=int)
    parser.add_argument('--browser', action='store_true')
    parser.add_argument('--real-test', action='store_true')
    parser.add_argument('--ui-check', action='store_true')
    parser.add_argument('--folder', type=Path, default=folder)
    args = parser.parse_args()
    if args.folder == folder:
        folder.mkdir(exist_ok=True)
    folder = args.folder.resolve(strict=True)
    if os.getenv('SCP_OPEN_FILE') and not args.ui_check and not args.real_test:
        try:
            startup = store.add(os.environ['SCP_OPEN_FILE'])
        except (OSError, ValueError):
            startup = 'unsupported'
    if args.real_test:
        use_public_test()
    if args.ui_check:
        import tempfile
        import scp.data
        (ROOT/'.local').mkdir(exist_ok=True)
        scratch=tempfile.TemporaryDirectory(dir=ROOT/'.local')
        scp.data.DB=Path(scratch.name)/'test.sqlite3'
        if os.environ.get('SCP_TEST_COLD')=='1':
            Remote.cache_dir=Path(scratch.name)/'overviews'
    if args.browser and args.port:
        connection = http.client.HTTPConnection('127.0.0.1', args.port, timeout=1)
        try:
            connection.request('GET', '/api/health')
            if json.loads(connection.getresponse().read()).get('service') == 'SCP Studio':
                webbrowser.open(f'http://127.0.0.1:{args.port}/')
                sys.exit(0)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            connection.close()
    with Server(('127.0.0.1', args.port), Handler) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print(url, flush=True)
        if args.browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
