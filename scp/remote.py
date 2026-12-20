"""Read-only SSH transport. Only a constant program goes through the shell."""
import base64
import hashlib
import io
import json
import math
import os
import re
import subprocess
import threading
from collections import OrderedDict
from contextlib import suppress
from functools import cached_property
from pathlib import Path, PurePosixPath
import shlex


def aliases(config=None):
    """Expose only literal Host names from the current user's SSH config."""
    config = config or Path.home()/'.ssh'/'config'
    names = set()
    try:
        for line in config.read_text(encoding='utf-8-sig',errors='replace').splitlines():
            match = re.match(r'^\s*host(?:\s*=\s*|\s+)(.*)', line, re.I)
            if match:
                try:
                    names.update(name for name in shlex.split(match[1],comments=True)
                                 if re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}',name))
                except ValueError:
                    continue
    except OSError:
        pass
    return sorted(names,key=str.casefold)


import tifffile
from PIL import Image
from .slides import TILE, number, Raster, RASTER_EXT
from .stains import transform, profile

WORKER = r"""
import os,sys,json,stat
out=sys.stdout.buffer
def fingerprint(s):
    if not stat.S_ISREG(s.st_mode): raise ValueError('Regular file required')
    return [s.st_size,s.st_mtime_ns,s.st_ino]

for line in sys.stdin:
 try:
    req=json.loads(line)
    if req['op']=='home':
        buf=json.dumps(os.path.expanduser('~')).encode()
        out.write(str(len(buf)).encode()+b'\n'+buf)
        out.flush()
        continue
    p=req['path']
    if not os.path.isabs(p): raise ValueError('Absolute path required')
    if req['op']=='list':
        rows=[]
        with os.scandir(p) as entries:
            for i,e in enumerate(entries):
                if i>=5000: raise ValueError('Directory too large. Enter a subdirectory or file directly.')
                if e.is_symlink(): continue
                d=e.is_dir()
                if d or e.name.lower().endswith(('.svs','.tif','.tiff','.bif','.png','.jpg','.jpeg','.bmp','.webp')):
                    rows.append([e.name,d])
        buf=json.dumps(rows).encode()
    else:
        key=fingerprint(os.stat(p))
        if req['op']=='stat': buf=json.dumps(key).encode()
        elif req['op']=='read':
            if key!=req['key']: raise ValueError('Slide changed. Reopen it.')
            with open(p,'rb') as f:
                if fingerprint(os.fstat(f.fileno()))!=key: raise ValueError('Slide changed. Reopen it.')
                f.seek(req['offset'])
                buf=f.read(min(req['size'],4194304))
                if fingerprint(os.fstat(f.fileno()))!=key: raise ValueError('Slide changed. Reopen it.')
        else: raise ValueError('Unknown operation')
    out.write(str(len(buf)).encode()+b'\n'+buf)
 except Exception as e:
    out.write(b'!'+json.dumps(str(e)).encode()+b'\n')
 out.flush()
"""
class Connection:
    # Two attempts should fit within the viewer’s 30 s request timeout.
    attempt_timeout = 13

    def __init__(self, host, command=None):
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', host):
            raise ValueError('请输入 SSH 配置中的 Host 别名')
        self.host = host
        code = base64.b64encode(WORKER.encode()).decode()
        self.command = command or [
            'ssh.exe', '-T', '-oBatchMode=yes', '-oConnectTimeout=10',
            '-oStrictHostKeyChecking=yes', '-oClearAllForwardings=yes',
            '-oForwardAgent=no', '-oServerAliveInterval=15', '-oServerAliveCountMax=2',
            host, f"""python3 -u -c "import base64;exec(base64.b64decode('{code}'))" """]
        self.lock = threading.Lock()
        self.proc = None
        self.total = 0

    def _disconnect(self):
        p, self.proc = self.proc, None
        if p is not None:
            with p:
                if p.poll() is None:
                    p.kill()
                # Flush may fail again when a broken pipe is closed.
                with suppress(OSError):
                    p.stdin.close()

    def close(self):
        with self.lock:
            self._disconnect()

    def call(self, op, path, **params):
        request = json.dumps(dict(op=op,path=path,**params)).encode()+b'\n'
        with self.lock:
            # All operations are read-only. Replay once with the original file key.
            for _ in range(2):
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._disconnect()
                        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    return self._exchange(request, op)
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    self._disconnect()
            raise ValueError('SSH 连接失败或超时，请检查网络、主机指纹、免密登录和远端 python3')

    def _exchange(self, request, op):
        p = self.proc
        timer = threading.Timer(self.attempt_timeout, p.kill)
        timer.start()
        try:
            p.stdin.write(request)
            p.stdin.flush()
            line = p.stdout.readline(8192)
            if not line.endswith(b'\n'):
                raise OSError()
            if line.startswith(b'!'):
                raise ValueError(json.loads(line[1:]))
            if len(line)>8 or not line[:-1].isdigit() or int(line)>4194304:
                raise OSError()
            buf = p.stdout.read(int(line))
            if len(buf)!=int(line):
                raise OSError()
            result = buf if op=='read' else json.loads(buf)
            self.total += len(buf)
            return result
        finally:
            timer.cancel()


class Source(io.RawIOBase):
    def __init__(self, conn, path):
        self.conn, self.path = conn, path
        self.key = conn.call('stat',path)
        self.worker = conn.proc
        self.length = self.key[0]
        self.pos = 0
        self.cache = OrderedDict()

    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos

    def seek(self, offset, whence=0):
        self.pos = (0,self.pos,self.length)[whence]+offset
        if self.pos<0: raise ValueError('负偏移')
        return self.pos

    def read(self, size=-1):
        size = self.length-self.pos if size<0 else min(size,self.length-self.pos)
        if size>32<<20: raise ValueError('单次读取过大')
        out = bytearray()
        if size>0 and self.cache and (self.worker is not self.conn.proc or
                                     self.worker is None or self.worker.poll() is not None):
            if self.conn.call('stat',self.path)!=self.key:
                raise ValueError('Slide changed. Reopen it.')
            self.worker = self.conn.proc
        while len(out)<size:
            pos = self.pos+len(out)
            start = pos//1048576*1048576
            if start not in self.cache:
                # A failed read must not leave older blocks marked as verified.
                self.worker = None
                buf = self.conn.call('read',self.path,key=self.key,offset=start,size=1048576)
                if len(buf)!=min(1048576,self.length-start): raise IOError('远程数据不完整')
                self.worker = self.conn.proc
                self.cache[start]=buf
                if len(self.cache)>32: self.cache.popitem(last=False)
            self.cache.move_to_end(start)
            part = self.cache[start][pos-start:pos-start+size-len(out)]
            out.extend(part)
        self.pos+=len(out)
        return bytes(out)

    def readinto(self, b):
        part=self.read(len(b))
        b[:len(part)]=part
        return len(part)


class RasterStream:
    """File interface for Pillow. WebP calls read() for the entire stream."""
    def __init__(self, src):
        self.src = src
        self.path = src.path
        self.seek, self.tell = src.seek, src.tell

    def read(self, size=-1):
        left = self.src.length-self.tell()
        size = left if size < 0 else min(size,left)
        if size <= 0:
            return b''
        if size <= 32 << 20:
            return self.src.read(size)
        Raster.check_memory(size*3)
        output = io.BytesIO()
        while size:
            chunk = self.src.read(min(size, 4 << 20))
            output.write(chunk)
            size -= len(chunk)
        return output.getvalue()

    def readline(self):
        return self.src.readline()

    def close(self):
        pass  # Source belongs to Remote.


class Remote:
    raster = None

    def _ordinary(self):
        self.src.seek(0)
        self.raster = Raster(RasterStream(self.src),self.src.length)
        if self.src.conn.call('stat',self.src.path) != self.src.key:
            raise ValueError('远程图片已变化，请重新打开')
        self.src.cache.clear()
        self.w, self.h = self.raster.w, self.raster.h
        self.levels = self.raster.images
        self.maxlevel = self.raster.max_level
        self.desc = ''

    def __init__(self, conn, path):
        self.src = Source(conn,path)
        self.lock = threading.RLock()
        self.id = hashlib.sha256(json.dumps([conn.host,path,self.src.key]).encode()).hexdigest()[:24]
        if PurePosixPath(path).suffix.lower() in RASTER_EXT:
            self._ordinary()
            return
        self.tf = tifffile.TiffFile(self.src,name=PurePosixPath(path).name)
        first = self.tf.pages[0]
        self.w,self.h = first.imagewidth,first.imagelength
        self.levels=[]
        for p in [*self.tf.pages, *(first.pages or ())]:
            if (p.is_tiled and p.samplesperpixel==3 and p.planarconfig==1 and p.bitspersample==8
                and p.photometric in (2,6) and p.tilewidth*p.tilelength<=4194304
                and p.imagewidth<=self.w and abs(p.imagelength-self.h*p.imagewidth/self.w)<4
                and p.tags.valueof(274,1)==1):
                self.levels.append(p)
        if (PurePosixPath(path).suffix.lower() in ('.tif','.tiff')
                and len(self.tf.pages)==1 and not first.pages
                and (first not in self.levels or self.w*self.h>16777216)):
            self._ordinary()
            return
        if first not in self.levels:
            raise ValueError('远程仅支持平铺 8 位 RGB / JPEG SVS、TIFF')
        if min(p.imagewidth*p.imagelength for p in self.levels)>16777216:
            raise ValueError('切片缺少低倍率金字塔')
        self.maxlevel = math.ceil(math.log2(max(self.w,self.h)))
        self.desc=first.description or ''

    def info(self):
        def prop(name):
            m=re.search(name+r'\s*=\s*([0-9.]+)',self.desc)
            return number(m[1]) if m else None
        path=self.src.path
        return dict(id=self.id,name=PurePosixPath(path).name,path=path,remote=True,
            width=self.w,height=self.h,size=self.src.length,levels=len(self.levels),
            channels=0,mpp=[prop('MPP')]*2,power=prop('AppMag'),vendor='SSH · '+(self.raster.format if self.raster else 'TIFF'),
            maxLevel=self.maxlevel,tile=TILE)

    @cached_property
    def basis(self):
        return profile(self.read(min(9,self.maxlevel),0,0,'rgb'))

    def read(self,z,x,y,mode):
        if self.raster is not None:
            im = self.raster.tile(z,x,y)
            return im if mode=='rgb' else transform(im,mode,self.basis)
        if not 0<=z<=self.maxlevel or min(x,y)<0: raise ValueError('无效坐标')
        step=2**(self.maxlevel-z)
        a,b=x*TILE,y*TILE
        size=min(TILE,math.ceil(self.w/step)-a),min(TILE,math.ceil(self.h/step)-b)
        if min(size)<=0: raise ValueError('视野越界')
        p=max((p for p in self.levels if self.w/p.imagewidth<=step*1.02),
              key=lambda p:self.w/p.imagewidth)
        w,h=p.imagewidth,p.imagelength
        l,r=[min(w,round(i*step*w/self.w)) for i in (a,a+size[0])]
        t,d=[min(h,round(i*step*h/self.h)) for i in (b,b+size[1])]
        if (r-l)*(d-t)>16777216: raise ValueError('缺少合适的金字塔层级')
        tw,th=p.tilewidth,p.tilelength
        im=Image.new('RGB',(r-l,d-t),'white')
        with self.lock:
            for j in range(t//th,math.ceil(d/th)):
                for i in range(l//tw,math.ceil(r/tw)):
                    k=j*math.ceil(w/tw)+i
                    n=p.databytecounts[k]
                    if not n: continue
                    decode,tables=p.decode,p.jpegtables
                    self.src.seek(p.dataoffsets[k])
                    tile=decode(self.src.read(n),k,jpegtables=tables)[0]
                    if tile is not None:
                        im.paste(Image.fromarray(tile[0]),(i*tw-l,j*th-t))
        im=im.resize(size,Image.Resampling.LANCZOS)
        return im if mode=='rgb' else transform(im,mode,self.basis)




