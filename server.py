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
from urllib.parse import urlsplit, parse_qs
import webbrowser
import http.client

import numpy as np
import psutil
from scp.data import ROOT, draft, register, matrix_file, LegacyResults, jsonable, nuclei_file, preferences, recent
from scp.slides import Store, EXT

WEB = ROOT/'web'
store = Store()
from scp.staging import NeedsCopy
from scp.remote import Connection, Remote, aliases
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


def browse(kind):
    with dialog_lock:
        value = subprocess.check_output([sys.executable, str(ROOT/'picker.py'), kind], timeout=600,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return value.decode('utf-8').strip()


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
    for p in sorted(folder.iterdir(), key=lambda f: (f.name.startswith('Benchmark-'), f.name.casefold())):
        if p.is_dir() and not p.is_symlink() and test_tiles is None:
            try:
                nested = next((item for item in p.iterdir() if item.suffix.lower() in EXT
                               and item.is_file() and not item.is_symlink()), None)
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
    return dict(startup=startup, files=files, folder=str(folder), preferences=preferences(), history=history)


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
            if path == '/api/matrix/read':
                if len(raw) > 2048:
                    raise ValueError('配准矩阵过大')
                m = np.load(io.BytesIO(raw), allow_pickle=False)
                return self.send_data(register(dict(matrix=m)))
            data = json.loads(raw)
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
                return self.send_data(dict(hosts=aliases(), extensions=sorted(EXT), last=preferences().get('sshLast')))
            if path in ('/api/ssh/list','/api/ssh/open'):
                host, target = data['host'], data['path']
                if test_tiles is not None or (target and not target.startswith('/')) or len(target)>4096:
                    raise ValueError('请输入服务器绝对路径')
                files_only = data.get('sftpOnly') is True
                endpoint = host,files_only
                with remote_lock:
                    if endpoint not in connections:
                        if len(connections)>=4:
                            raise ValueError('连接数已达上限，请重启客户端')
                        connections[endpoint]=Connection(host,sftp_only=files_only)
                    conn=connections[endpoint]
                if path.endswith('/list'):
                    target = target or conn.call('home','')
                    rows = conn.call('list', target)
                    return self.send_data(dict(path=target, rows=rows,sftpOnly=conn.sftp_only))
                if not target:
                    raise ValueError('请选择文件或填写完整路径')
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
                preferences({'sshLast':dict(host=host,sftpOnly=files_only,path=target.rsplit('/',1)[0] or '/')})
                return self.send_data(slide.info())
            if path == '/api/preferences':
                return self.send_data(preferences(data))
            if path == '/api/result-folder':
                picked = browse('folder')
                if picked:
                    result_folder = Path(picked)
                return self.send_data(dict(folder=str(result_folder or '')))
            if path == '/api/paired-result':
                return self.send_data(paired_result(data['id']))
            if path == '/api/open':
                kind = data['kind']
                if kind not in ('file', 'folder', 'results'):
                    raise ValueError('未知选择类型')
                result = browse(kind)
                if not result:
                    return self.send_data(None)
                if kind == 'folder':
                    folder = Path(result)
                    return self.send_data(library())
                if kind == 'results':
                    with open(result, 'rb') as file:
                        return self.send_data(LegacyResults(file).load())
                return self.send_data(dict(id=store.add(result)))
            if path == '/api/register':
                return self.send_data(register(data))
            if path == '/api/matrix':
                return self.send_data(matrix_file(data), 'application/octet-stream')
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
        elif path.startswith('/api/slide/'):
            key = path.split('/')[-1]
            source = get_remote(key)
            if source:
                return self.send_data(dict(**source.info(), **draft(key)))
            info = store.get(key).info()
            info['sample'] = Path(info['path']) == ROOT/'slides'/'CMU-1-Small-Region.svs'
            recent(info['path'])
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
