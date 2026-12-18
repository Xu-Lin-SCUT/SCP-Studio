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
from functools import cached_property
from pathlib import PurePosixPath

import tifffile
from PIL import Image
from .slides import TILE, number
from .stains import transform, profile

WORKER = r"""
import os,sys,json,stat
out=sys.stdout.buffer
for line in sys.stdin:
 try:
    req=json.loads(line)
    p=req['path']
    if not os.path.isabs(p): raise ValueError('Absolute path required')
    if req['op']=='list':
        rows=[]
        with os.scandir(p) as entries:
            for i,e in enumerate(entries):
                if i>=5000: raise ValueError('Directory too large. Enter a subdirectory or file directly.')
                if e.is_symlink(): continue
                d=e.is_dir()
                if d or e.name.lower().endswith(('.svs','.tif','.tiff','.bif')):
                    rows.append([e.name,d])
        buf=json.dumps(rows).encode()
    else:
        s=os.stat(p)
        if not stat.S_ISREG(s.st_mode): raise ValueError('Regular file required')
        key=[s.st_size,s.st_mtime_ns,s.st_ino]
        if req['op']=='stat': buf=json.dumps(key).encode()
        else:
            if key!=req['key']: raise ValueError('Slide changed. Reopen it.')
            with open(p,'rb') as f:
                f.seek(req['offset'])
                buf=f.read(min(req['size'],4194304))
    out.write(str(len(buf)).encode()+b'\n'+buf)
 except Exception as e:
    out.write(b'!'+json.dumps(str(e)).encode()+b'\n')
 out.flush()
"""
class Connection:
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

    def call(self, op, path, **params):
        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            p = self.proc
            timer = threading.Timer(25, p.kill)
            timer.start()
            try:
                p.stdin.write(json.dumps(dict(op=op,path=path,**params)).encode()+b'\n')
                p.stdin.flush()
                line = p.stdout.readline(8192)
                if line.startswith(b'!'):
                    raise ValueError(json.loads(line[1:]))
                if not line.strip().isdigit() or int(line)>4194304:
                    raise OSError()
                buf = p.stdout.read(int(line))
                if len(buf)!=int(line):
                    raise OSError()
                self.total += len(buf)
                return buf if op=='read' else json.loads(buf)
            except OSError:
                p.kill()
                raise ValueError('SSH 连接失败或超时，请检查网络、主机指纹、免密登录和远端 python3') from None
            finally:
                timer.cancel()


class Source(io.RawIOBase):
    def __init__(self, conn, path):
        self.conn, self.path = conn, path
        self.key = conn.call('stat',path)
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
        while len(out)<size:
            start = self.pos//1048576*1048576
            if start not in self.cache:
                buf = self.conn.call('read',self.path,key=self.key,offset=start,size=1048576)
                if len(buf)!=min(1048576,self.length-start): raise IOError('远程数据不完整')
                self.cache[start]=buf
                if len(self.cache)>32: self.cache.popitem(last=False)
            self.cache.move_to_end(start)
            part = self.cache[start][self.pos-start:self.pos-start+size-len(out)]
            out.extend(part)
            self.pos+=len(part)
        return bytes(out)

    def readinto(self, b):
        part=self.read(len(b))
        b[:len(part)]=part
        return len(part)


class Remote:
    def __init__(self, conn, path):
        self.src = Source(conn,path)
        self.lock = threading.RLock()
        self.id = hashlib.sha256(json.dumps([conn.host,path,self.src.key]).encode()).hexdigest()[:24]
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
            channels=0,mpp=[prop('MPP')]*2,power=prop('AppMag'),vendor='SSH · TIFF',
            maxLevel=self.maxlevel,tile=TILE)

    @cached_property
    def basis(self):
        return profile(self.read(min(9,self.maxlevel),0,0,'rgb'))

    def read(self,z,x,y,mode):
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




