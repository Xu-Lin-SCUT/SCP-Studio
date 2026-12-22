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
from . import login


def external_environment():
    # Frozen Linux apps prepend private shared libraries to LD_LIBRARY_PATH.
    if os.name=='nt':
        return None
    env=os.environ.copy()
    if getattr(__import__('sys'),'frozen',False):
        env.pop('LD_LIBRARY_PATH',None)
        if env.get('LD_LIBRARY_PATH_ORIG'):
            env['LD_LIBRARY_PATH']=env['LD_LIBRARY_PATH_ORIG']
    return env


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


import imagecodecs
import numpy as np
import tifffile
from PIL import Image
from .slides import TILE, number, Raster, RASTER_EXT, EXT, Fluorescence, pyramid, tiff_calibration, source_pyramid
from .staging import Staged
from .sftp import SFTP
from .native import NATIVE_WORKER, RemoteOpenSlide
from .stains import transform, profile

WORKER = r"""
import os,sys,json,stat
try: os.nice(10)
except (AttributeError,OSError): pass
out=sys.stdout.buffer
def fingerprint(s):
    if not stat.S_ISREG(s.st_mode): raise ValueError('Regular file required')
    return [s.st_size,s.st_mtime_ns,s.st_ino]

def fastjpeg(p,key,req):
    # Baseline RGB JPEG tiles only. libjpeg-turbo performs 1/8 IDCT directly.
    import ctypes as C,ctypes.util,glob,base64
    global turbo,decoder
    if 'turbo' not in globals():
        turbo=None
        for name in [ctypes.util.find_library('turbojpeg')]+sorted(glob.glob(os.path.expanduser('~/.conda/envs/*/lib/libturbojpeg.so'))):
            if not name: continue
            try:
                t=C.CDLL(name)
                t.tjInitDecompress.restype=C.c_void_p
                t.tjDecompress2.argtypes=[C.c_void_p,C.c_char_p,C.c_ulong,C.c_void_p]+[C.c_int]*5
                decoder=t.tjInitDecompress()
                if decoder:
                    turbo=t
                    break
            except (OSError,AttributeError): pass
    if not turbo: raise ValueError('No TurboJPEG')
    spans=req['spans']
    tables=base64.b64decode(req['tables'])[:-2]
    if not 0<len(spans)<=4096: raise ValueError('Invalid count')
    pos=spans[0][0]
    end=sum(n for _,n in spans)+pos
    if pos<0 or end>key[0] or end-pos>33554432: raise ValueError('Invalid size')
    with open(p,'rb') as f:
        if fingerprint(os.fstat(f.fileno()))!=key: raise ValueError('Slide changed. Reopen it.')
        f.seek(pos)
        data=f.read(end-pos)
    if len(data)!=end-pos: raise ValueError('Short read')
    raw=C.create_string_buffer(768)
    buf=bytearray()
    mask=int.from_bytes(b'\xff\x00'*384,'little')
    low=int.from_bytes(b'\xff\xff\xff\0\0\0'*128,'little')
    rows=int.from_bytes((b'\xff'*48+b'\0'*48)*8,'little')
    off=0
    for start,n in spans:
        if start!=pos+off or n<36: raise ValueError('Invalid span')
        tile=data[off:off+n]
        if tile[:12]!=b'\xff\xd8\xff\xc0\x00\x11\x08\x00\x80\x00\x80\x03':
            raise ValueError('Unexpected JPEG layout')
        jpeg=tables+tile[2:]
        if turbo.tjDecompress2(decoder,jpeg,len(jpeg),raw,16,48,16,0,0):
            raise ValueError('JPEG decode failed')
        # Average 2x2 RGB pixels using independent 16-bit lanes.
        v=int.from_bytes(raw.raw,'little')
        # Adjacent RGB samples are 3 bytes apart, so split into even/odd lanes.
        even=(v&mask)+((v>>24)&mask)
        odd=((v>>8)&mask)+((v>>32)&mask)
        even=((even+(even>>384))>>2)&mask
        odd=((odd+(odd>>384))>>2)&mask
        result=((even|(odd<<8))&low&rows).to_bytes(768,'little')
        buf.extend(b''.join(result[i:i+3] for i in range(0,768,6) if i%96<48))
        off+=n
    return buf

def overview(p,key,req):
    # One bounded batch, no temporary files. Keep the TIFF handle across
    # requests so each batch does not re-read the full tile directory.
    import ctypes as C
    global handle,opened,lib,cr
    P,I,U,D=C.c_void_p,C.c_int,C.c_uint32,C.c_double
    if 'lib' not in globals():
        import ctypes.util
        def bind(dll,name,ret,*args):
            f=getattr(dll,name)
            f.restype=ret
            f.argtypes=args
        lib=C.CDLL(ctypes.util.find_library('tiff') or 'libtiff.so')
        cr=C.CDLL(ctypes.util.find_library('cairo') or 'libcairo.so.2')
        bind(lib,'TIFFOpen',P,C.c_char_p,C.c_char_p)
        bind(lib,'TIFFClose',None,P)
        bind(lib,'TIFFGetField',I,P,U,P)
        bind(lib,'TIFFReadRGBATile',I,P,U,U,P)
        bind(lib,'TIFFIsTiled',I,P)
        bind(cr,'cairo_image_surface_create_for_data',P,P,I,I,I,I)
        bind(cr,'cairo_create',P,P)
        bind(cr,'cairo_scale',None,P,D,D)
        bind(cr,'cairo_set_source_surface',None,P,P,D,D)
        bind(cr,'cairo_paint',None,P)
        bind(cr,'cairo_surface_mark_dirty',None,P)
        bind(cr,'cairo_surface_flush',None,P)
        bind(cr,'cairo_destroy',None,P)
        bind(cr,'cairo_surface_destroy',None,P)
        handle=None
    if not handle or opened!=(p,key):
        if handle: lib.TIFFClose(handle)
        handle=lib.TIFFOpen(os.fsencode(p),b'r')
        if not handle: raise ValueError('Cannot open TIFF')
        opened=(p,key)
    def tag(t):
        n=U()
        if not lib.TIFFGetField(handle,t,C.byref(n)): raise ValueError('Missing tag')
        return n.value
    w,h,tw,th=map(tag,(256,257,322,323))
    step=req['step']
    if (not lib.TIFFIsTiled(handle) or not 64<=tw<=512 or not 64<=th<=512
        or step not in (8,16,32,64) or tw%step or th%step
        or [w,h,tw,th]!=req['dims']): raise ValueError('Unsupported layout')
    x,y,n=req['start']
    cols=(w+tw-1)//tw
    if min(x,y)<0 or not 1<=n<=4096 or y*cols+x+n>cols*((h+th-1)//th):
        raise ValueError('Invalid tile batch')
    a,b=tw//step,th//step
    if n*a*b*4>4194304: raise ValueError('Batch too large')
    raw=C.create_string_buffer(tw*th*4)
    small=C.create_string_buffer(a*b*4)
    src=cr.cairo_image_surface_create_for_data(raw,1,tw,th,tw*4)
    dst=cr.cairo_image_surface_create_for_data(small,1,a,b,a*4)
    ctx=cr.cairo_create(dst)
    try:
        cr.cairo_scale(ctx,1./step,1./step)
        cr.cairo_set_source_surface(ctx,src,0.,0.)
        outbuf=bytearray()
        for k in range(y*cols+x,y*cols+x+n):
            if not lib.TIFFReadRGBATile(handle,k%cols*tw,k//cols*th,raw):
                raise ValueError('TIFF tile decode failed')
            cr.cairo_surface_mark_dirty(src)
            cr.cairo_paint(ctx)
            cr.cairo_surface_flush(dst)
            outbuf.extend(small.raw)
        return outbuf
    finally:
        cr.cairo_destroy(ctx)
        cr.cairo_surface_destroy(src)
        cr.cairo_surface_destroy(dst)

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
    if req['op'] in ('list','companions'):
        rows=[]
        with os.scandir(p) as entries:
            for i,e in enumerate(entries):
                if i>=250000: raise ValueError('Directory exceeds 250000 entries. Enter the file path directly.')
                if e.is_symlink(): continue
                d=e.is_dir()
                if req['op']=='companions' or d or e.name.lower().endswith(SLIDE_EXT):
                    rows.append([e.name,d])
                    if len(rows)==1024:
                        part=json.dumps(rows,ensure_ascii=False).encode('utf8','replace')
                        out.write(b'+'+str(len(part)).encode()+b'\n'+part)
                        out.flush()
                        rows=[]
        buf=json.dumps(rows).encode()
    else:
        key=fingerprint(os.stat(p))
        if req['op']=='stat': buf=json.dumps(key).encode()
        elif req['op'] in ('osinfo','osregion','osicc'):
            if key!=req['key']: raise ValueError('Slide changed. Reopen it.')
            buf=native(p,key,req)
            if fingerprint(os.stat(p))!=key: raise ValueError('Slide changed. Reopen it.')
        elif req['op'] in ('overview','fastjpeg'):
            if key!=req['key']: raise ValueError('Slide changed. Reopen it.')
            buf=(fastjpeg if req['op']=='fastjpeg' else overview)(p,key,req)
            if fingerprint(os.stat(p))!=key: raise ValueError('Slide changed. Reopen it.')
        elif req['op']=='ranges':
            if key!=req['key']: raise ValueError('Slide changed. Reopen it.')
            spans=req['spans']
            if len(spans)>512 or sum(n for _,n in spans)>4194304:
                raise ValueError('Too many ranges')
            with open(p,'rb',buffering=0) as f:
                if fingerprint(os.fstat(f.fileno()))!=key: raise ValueError('Slide changed. Reopen it.')
                buf=bytearray()
                for offset,n in spans:
                    if offset<0 or n<=0 or offset+n>key[0]: raise ValueError('Invalid range')
                    f.seek(offset)
                    part=f.read(n)
                    if len(part)!=n: raise ValueError('Short read')
                    buf.extend(part)
                if fingerprint(os.fstat(f.fileno()))!=key: raise ValueError('Slide changed. Reopen it.')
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
HEAT_EXT=('.npy','.npz','.h5','.hdf5','.pt','.pth','.pkl','.pickle','.csv','.json','.png','.tif','.tiff')
BROWSE_EXT=set(EXT).union(HEAT_EXT)
WORKER = 'SLIDE_EXT='+repr(tuple(sorted(BROWSE_EXT)))+'\n'+NATIVE_WORKER+WORKER


class Connection:
    # Two attempts should fit within the viewer’s 30 s request timeout.
    attempt_timeout = 13

    def __init__(self, host, command=None, *, sftp_only=False, ssh_options=()):
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', host):
            raise ValueError('请输入 SSH 配置中的 Host 别名')
        self.host = host
        import zlib
        code = base64.b64encode(zlib.compress(WORKER.encode())).decode()
        self.command = command or [
            'ssh.exe' if os.name=='nt' else '/usr/bin/ssh', '-T', '-oBatchMode=yes', '-oConnectTimeout=10',
            '-oStrictHostKeyChecking=yes', '-oClearAllForwardings=yes',
            '-oForwardAgent=no', '-oServerAliveInterval=15', '-oServerAliveCountMax=2',
            *ssh_options, host, f"""python3 -B -u -c "import base64,zlib;exec(zlib.decompress(base64.b64decode('{code}')))" """]
        self.sftp_command=self.command[:-2]+['-s',host,'sftp'] if command is None else None
        self.sftp_only=sftp_only
        self.sftp=None
        self.connected=False
        self.failed=False
        self.lock = threading.Lock()
        self.proc = None
        self.total = 0

    def _spawn(self, command, **kwargs):
        if login.password_host(self.host):
            return login.Channel(self.host,None if command is self.sftp_command else command[-1])
        return subprocess.Popen(command,env=external_environment(),**kwargs)

    def export_new(self, path, payload):
        """Keep writes separate from the reconnecting read-only session."""
        if not self.sftp_command:
            raise ValueError('导出需要 SFTP')
        with self._spawn(self.sftp_command, stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
            timer=threading.Timer(180,proc.kill)
            timer.start()
            try:
                SFTP(proc,()).publish(path,payload)
            except OSError as exc:
                raise ValueError('连接中断，请检查服务器上的目标文件后再重试') from exc
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()

    def _disconnect(self):
        self.sftp=None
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

    def _timeout(self,op):
        return max(60,self.attempt_timeout) if op in ('list','companions') else self.attempt_timeout

    def call(self, op, path, **params):
        request = json.dumps(dict(op=op,path=path,**params)).encode()+b'\n'
        with self.lock:
            self.failed=False
            # All operations are read-only. Replay once with the original file key.
            retries = 1
            while True:
                try:
                    if self.proc is None or self.proc.poll() is not None:
                        self._disconnect()
                        self.proc = self._spawn(self.sftp_command if self.sftp_only else self.command, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    if self.sftp_only:
                        timer=threading.Timer(self._timeout(op),self.proc.kill)
                        timer.start()
                        try:
                            if self.sftp is None: self.sftp=SFTP(self.proc,tuple(BROWSE_EXT))
                            result=self.sftp.call(op,path,params)
                            if isinstance(result,bytes): self.total+=len(result)
                        finally:
                            timer.cancel()
                    else:
                        result=self._exchange(request, op)
                    self.connected=True
                    return result
                except (OSError,EOFError,json.JSONDecodeError,UnicodeDecodeError):
                    self._disconnect()
                    if self.sftp_command and not self.connected and not self.sftp_only:
                        self.sftp_only=True
                    elif retries:
                        retries -= 1
                    else:
                        break
                except ValueError:
                    self.failed=not self.connected
                    if self.failed:self._disconnect()
                    raise
            self.failed=not self.connected
            raise ValueError('SSH 连接失败或超时，请检查网络、主机指纹、免密登录和 SFTP 文件访问权限')

    def _exchange(self, request, op):
        p = self.proc
        timer = threading.Timer(self._timeout(op), p.kill)
        timer.start()
        try:
            p.stdin.write(request)
            p.stdin.flush()
            line = p.stdout.readline(8192)
            rows = []
            while op in ('list','companions') and line.startswith(b'+'):
                if not line.endswith(b'\n') or not line[1:-1].isdigit() or len(line)>9:
                    raise OSError()
                size=int(line[1:-1])
                if size>4194304 or len(rows)>=250000:
                    raise OSError()
                part=p.stdout.read(size)
                if len(part)!=size: raise OSError()
                rows.extend(json.loads(part))
                self.total+=size
                line=p.stdout.readline(8192)
            if not line.endswith(b'\n'):
                raise OSError()
            if line.startswith(b'!'):
                raise ValueError(json.loads(line[1:]))
            if len(line)>8 or not line[:-1].isdigit() or int(line)>4194304:
                raise OSError()
            buf = p.stdout.read(int(line))
            if len(buf)!=int(line):
                raise OSError()
            result = buf if op in ('read','ranges','overview','fastjpeg','osregion','osicc') else json.loads(buf)
            self.total += len(buf)
            return rows+result if rows else result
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
        # Small TIFF directory reads may be scattered across hundreds of MiB.
        self.chunk = 1048576 if PurePosixPath(path).suffix.lower() in RASTER_EXT else 131072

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
            start = pos//self.chunk*self.chunk
            if start not in self.cache:
                # A failed read must not leave older blocks marked as verified.
                self.worker = None
                buf = self.conn.call('read',self.path,key=self.key,offset=start,size=self.chunk)
                if len(buf)!=min(self.chunk,self.length-start): raise IOError('远程数据不完整')
                self.worker = self.conn.proc
                self.cache[start]=buf
                if len(self.cache)*self.chunk>32<<20: self.cache.popitem(last=False)
            self.cache.move_to_end(start)
            part = self.cache[start][pos-start:pos-start+size-len(out)]
            out.extend(part)
        self.pos+=len(out)
        return bytes(out)

    def readinto(self, b):
        b=memoryview(b).cast("B")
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
        if size <= 4 << 20:
            return self.src.read(size)
        Raster.check_memory(size*3)
        output = io.BytesIO()
        while size:
            n = min(size,4 << 20)
            chunk = self.src.conn.call('read',self.path,key=self.src.key,offset=self.tell(),size=n)
            if len(chunk)!=n:
                raise ValueError('远程图片数据不完整')
            self.seek(n,1)
            output.write(chunk)
            size -= len(chunk)
        return output.getvalue()

    def readline(self):
        return self.src.readline()

    def close(self):
        pass  # Source belongs to Remote.


class Remote:
    vendor_reader = None
    kfb = None
    native = None
    ndpi = False

    def _ndpi_index(self):
        self.ndpi=True
        self.levels=[]
        self.blocks=OrderedDict()
        self.block_bytes=0
        self.low=None
        for p in self.tf.pages:
            if (p.tags.valueof(65421,0)<=0 or p.tags.valueof(65424,0)!=0 or
                p.samplesperpixel!=3 or p.compression!=7 or p.bitspersample!=8 or
                p.tags.valueof(274,1)!=1 or p.photometric not in (2,6)):
                continue
            if p.is_tiled and p.jpegheader and p.tilewidth*p.tilelength<=4194304:
                self.levels.append(p)
            elif len(p.dataoffsets)==1 and p.imagewidth*p.imagelength<=16777216:
                self.levels.append(p)
        if not self.levels or self.levels[0]!=self.tf.pages[0]:
            raise ValueError('NDPI 缺少可用的 JPEG 分段索引')
        p=self.levels[0]
        self.w,self.h=p.imagewidth,p.imagelength
        self.maxlevel=(max(self.w,self.h)-1).bit_length()
        self.desc=p.description or ''
        self.ndpi_power=number(p.tags.valueof(65421))
        def resolution(tag):
            a,b=p.tags.valueof(tag,(0,1))
            unit={2:25400,3:10000}.get(p.tags.valueof(296))
            return number(unit*b/a) if a and unit else None
        self.ndpi_mpp=[resolution(282),resolution(283)]

    def _ndpi_read(self,p,l,t,r,d,size):
        with self.lock:
            if p is self.levels[-1] and p.imagewidth*p.imagelength<=16777216:
                if self.low is None:
                    offset=int(p.tags.valueof(273)[0] if isinstance(p.tags.valueof(273),tuple) else p.tags.valueof(273))
                    count=sum(p.databytecounts)+p.dataoffsets[0]-offset
                    if count>32<<20: raise ValueError('NDPI 概览过大')
                    self.src.seek(offset)
                    data=self.src.read(count)
                    with Image.open(io.BytesIO(data)) as jpeg:
                        if jpeg.size!=(p.imagewidth,p.imagelength): raise ValueError('NDPI 概览尺寸不符')
                        self.low=jpeg.convert('RGB')
                return self.low.crop((l,t,r,d)).resize(size,Image.Resampling.LANCZOS)
            if not p.is_tiled: raise ValueError('NDPI 缺少分段索引')
            tw,th=p.tilewidth,p.tilelength
            cols=math.ceil(p.imagewidth/tw)
            indices=[j*cols+i for j in range(t//th,math.ceil(d/th))
                     for i in range(l//tw,math.ceil(r/tw))]
            image=Image.new('RGB',(r-l,d-t),'white')
            for k,data in self._blocks(p,indices):
                tile=imagecodecs.jpeg8_decode(data,header=p.jpegheader,outcolorspace='RGB')
                if tile.shape[:2]!=(th,tw): raise ValueError('NDPI 图块尺寸异常')
                image.paste(Image.fromarray(tile),(k%cols*tw-l,k//cols*th-t))
            return image.resize(size,Image.Resampling.LANCZOS)

    fluorescence = None

    def _native(self):
        try:
            reader=RemoteOpenSlide(self.src)
        except ValueError as exc:
            if str(exc)=='OPENSLIDE_MISSING':
                raise ValueError('远程未找到可用的 OpenSlide，无法分块读取此格式') from None
            if str(exc)=='OPENSLIDE_UNSUPPORTED':
                raise ValueError('服务器 OpenSlide 不识别该文件，请检查编码和配套目录') from None
            raise
        self.source_layers=source_pyramid(reader,PurePosixPath(self.src.path),self.src)
        self.native=reader
        self.w,self.h=reader.dimensions
        self.maxlevel=reader.dz.level_count-1
        self.levels=reader.level_dimensions
        self.desc=''

    raster = None
    flat = False
    overview_image = None
    overview_index = 0
    overview_revision = 0
    fast = False
    cache_dir = Path(__file__).resolve().parents[1]/'.local'/'overviews'

    def _restore(self):
        try:
            with Image.open(self.cache_dir/(self.id+'.png')) as im:
                step=int(im.info['step'])
                w,h = self.w,self.h
                if not w:
                    w,h = int(im.info['width']),int(im.info['height'])
                if (step not in (16,32,64) or not 0<w<=2**32 or not 0<h<=2**32
                        or im.width*im.height>18000000 or im.size!=(math.ceil(w/step),math.ceil(h/step))):
                    return
                self.overview_image=im.convert('RGB')
                self.w,self.h=w,h
                self.desc=im.info.get('calibration','')
                if 'stain' in im.info:
                    from .stain_hint import metadata
                    self.stain_hint=metadata({'stain':im.info['stain']})
                if 'pixelSize' in im.info:
                    values=json.loads(im.info['pixelSize'])
                    if isinstance(values,list) and len(values)==3:
                        self.calibration=([number(v) for v in values[:2]],number(values[2]))
                self.overview_step=step
                self.overview_revision=5
        except (OSError,ValueError,KeyError,Image.DecompressionBombError):
            pass

    def _persist(self):
        if not getattr(self,'id',None): return
        import tempfile
        from PIL.PngImagePlugin import PngInfo
        try:
            self.cache_dir.mkdir(mode=0o700,parents=True,exist_ok=True)
            info=PngInfo()
            info.add_text('step',str(self.overview_step))
            if getattr(self,'stain_hint',None):info.add_text('stain',self.stain_hint['label'])
            if hasattr(self,'calibration'):
                mpp,power=self.calibration
                info.add_text('pixelSize',json.dumps([*mpp,power]))
            info.add_text('width',str(self.w))
            info.add_text('height',str(self.h))
            info.add_text('calibration',' '.join(re.findall(r'(?:MPP|AppMag)\s*=\s*[0-9.]+',getattr(self,'desc',''))))
            with tempfile.NamedTemporaryFile(dir=self.cache_dir,delete=False) as tmp:
                name=tmp.name
            try:
                self.overview_image.save(name,format='PNG',pnginfo=info,compress_level=1)
                os.replace(name,self.cache_dir/(self.id+'.png'))
            finally:
                Path(name).unlink(missing_ok=True)
            size=0
            for file in sorted(self.cache_dir.glob('*.png'),key=lambda f:f.stat().st_mtime,reverse=True):
                if not re.fullmatch(r'[0-9a-f]{24}\.png',file.name): continue
                size+=file.stat().st_size
                if size>128<<20: file.unlink()
        except OSError:
            pass

    def _fast_tiles(self, p, first, n):
        spans=list(zip(p.dataoffsets[first:first+n],p.databytecounts[first:first+n]))
        if sum(length for _,length in spans)>33554432:
            raise ValueError('Batch too large')
        buf=self.src.conn.call('fastjpeg',self.src.path,key=self.src.key,
            tables=base64.b64encode(p.jpegtables).decode(),spans=spans)
        return np.frombuffer(buf,np.uint8).reshape(n,8,8,3)


    def refine(self):
        if not self.flat:
            raise ValueError('无需生成概览')
        with self.refine_lock:
            if self.overview_revision == 5:
                return 100
            p = self.levels[0]
            tw,th = p.tilewidth,p.tilelength
            cols,rows = math.ceil(self.w/tw),math.ceil(self.h/th)
            step = next((d for d in (16,32,64) if tw%d==th%d==0 and
                         cols*rows*(tw//d)*(th//d)<=18000000),None)
            if not step or max(tw,th)>512:
                raise ValueError('无法生成完整概览')
            self.overview_step = step
            a,b = tw//step,th//step
            first = self.overview_index
            n = min(4096,1048576//(a*b),cols*rows-first)
            tiles=None
            if self.fast and step==16 and not getattr(self.src.conn,'sftp_only',False):
                try:
                    tiles=self._fast_tiles(p,first,n)
                except ValueError as exc:
                    if 'changed' in str(exc) or 'SSH' in str(exc): raise
                    self.fast=False
            if tiles is None:
                try:
                    if getattr(self,'local_overview',False): raise ValueError('Use local decoder')
                    buf = self.src.conn.call('overview',self.src.path,key=self.src.key,
                        dims=[self.w,self.h,tw,th],step=step,start=[first%cols,first//cols,n])
                    tiles = np.frombuffer(buf,np.uint8).reshape(n,b,a,4)[:,::-1,:,:3]
                except ValueError as exc:
                    if 'SSH' in str(exc) or 'changed' in str(exc): raise
                    self.local_overview=True
                    n=min(n,512,16777216//(tw*th))
                    tiles=np.full((n,b,a,3),255,np.uint8)
                    with self.lock:
                        for k,data in self._blocks(p,range(first,first+n)):
                            tile=p.decode(data,k,jpegtables=p.jpegtables)[0]
                            if tile is not None:
                                tiles[k-first]=np.asarray(Image.fromarray(tile[0]).resize(
                                    (a,b),Image.Resampling.BOX))
            if not first:
                size = (math.ceil(self.w/step),math.ceil(self.h/step))
                with self.lock:
                    sample = self._preview
                    sx,sy = self.preview_step
                    box = (0,0,self.w/sx,self.h/sy)
                    self._overview_buffer = sample.resize(size,Image.Resampling.BILINEAR,box=box)
            i = 0
            while i<n:
                y,x = divmod(first+i,cols)
                count = min(n-i,cols-x)
                strip = tiles[i:i+count].transpose(1,0,2,3).reshape(b,count*a,3)
                with self.lock:
                    self._overview_buffer.paste(Image.fromarray(strip),(x*a,y*b))
                i += count
            self.overview_index += n
            progress = self.overview_index*100//(cols*rows)
            if progress//20 > self.overview_revision:
                with self.lock:
                    self.overview_image = self._overview_buffer
                    self.overview_revision = progress//20
                    if progress==100:
                        self.__dict__.pop('basis',None)
            if progress==100: self._persist()
            return progress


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

    staged = None

    def __init__(self, conn, path, *, copy_size=None):
        self.src = Source(conn,path)
        try:
            self._open(conn,path)
        except (ValueError,OSError) as exc:
            if any(m in str(exc) for m in ('SSH','changed','已变化','读取权限','内存不足')): raise
            if PurePosixPath(path).suffix.lower() in ('.kfb','.ibl','.sdpc','.zyp'): raise
            if PurePosixPath(path).suffix.lower() not in EXT.difference(RASTER_EXT): raise
            self.src.cache.clear()
            self.staged=Staged(self.src,copy_size)
            reader=self.staged.reader
            self.w,self.h=reader.w,reader.h
            self.maxlevel=reader.max_level

    def _open(self,conn,path):
        self.lock = threading.RLock()
        self.id = hashlib.sha256(json.dumps([conn.host,path,self.src.key]).encode()).hexdigest()[:24]
        suffix=PurePosixPath(path).suffix.lower()
        if suffix not in EXT:
            raise ValueError('不支持的切片格式')
        from .vendor import READERS
        if suffix in READERS:
            k=self.vendor_reader=READERS[suffix](PurePosixPath(path),self.src)
            self.w,self.h,self.maxlevel=k.w,k.h,k.max_level
            return
        if suffix=='.kfb':
            from .kfb import KFB
            k = self.kfb = KFB(path,self.src)
            self.w,self.h,self.maxlevel = k.w,k.h,k.max_level
            self.desc = ''
            return
        if suffix=='.ndpi':
            if not getattr(conn,'sftp_only',False):
                try:
                    self._native()
                    return
                except ValueError as exc:
                    if 'SSH' in str(exc) or 'changed' in str(exc): raise
            self.tf=tifffile.TiffFile(self.src,name=PurePosixPath(path).name)
            self._ndpi_index()
            return
        if suffix not in RASTER_EXT+('.tif','.tiff','.qptiff','.svs'):
            self._native()
            return
        if suffix in RASTER_EXT:
            self._ordinary()
            return
        self.blocks = OrderedDict()
        self.block_bytes = 0
        self.w = self.h = 0
        self._restore()
        if self.overview_image is not None:
            self.flat = True
            self.refine_lock = threading.Lock()
            self.blocks = OrderedDict()
            self.block_bytes = 0
            self.maxlevel = (max(self.w,self.h)-1).bit_length()
            self.levels = None
            return
        try:
            self._read_index()
        except (ValueError,tifffile.TiffFileError) as exc:
            if 'SSH' in str(exc) or 'changed' in str(exc): raise
            self._native()

    def _read_index(self):
        path = self.src.path
        self.src.seek(0)
        self.tf = tifffile.TiffFile(self.src,name=PurePosixPath(path).name)
        first = self.tf.pages[0]
        self.w,self.h = first.imagewidth,first.imagelength
        from .stain_hint import metadata
        self.stain_hint=metadata(descriptions=[first.description])
        self.calibration=tiff_calibration(first)
        if first.is_tiled and first.samplesperpixel==1 and PurePosixPath(path).suffix.lower() in ('.tif','.tiff','.qptiff'):
            reader=Fluorescence(PurePosixPath(path),self.src,self.tf)
            self.fluorescence=reader
            self.w,self.h=reader.w,reader.h
            self.maxlevel=reader.max_level
            self.levels=reader.pages
            self.desc=''
            return
        self.levels=[]
        self.padded_steps={}
        for p in [*self.tf.pages, *(first.pages or ())]:
            if (p.is_tiled and p.samplesperpixel==3 and p.planarconfig==1 and p.bitspersample==8
                and p.photometric in (2,6) and p.tilewidth*p.tilelength<=4194304
                and p.imagewidth<=self.w and p.imagelength<=self.h
                and p.tags.valueof(274,1)==1):
                # Some scanners pad each pyramid level up to a whole tile.
                # Keep physical coordinates tied to the unpadded image.
                if len(self.levels) and p.tilewidth==first.tilewidth and p.tilelength==first.tilelength:
                    prev=self.levels[-1]
                    step=1<<len(self.levels)
                    if (p.imagewidth==math.ceil(self.w/(step*p.tilewidth))*p.tilewidth and
                        p.imagelength==math.ceil(self.h/(step*p.tilelength))*p.tilelength and
                        (p.imagewidth<prev.imagewidth or p.imagelength<prev.imagelength) and
                        not re.search(r'\b(label|macro|thumbnail)\b',p.description or '',re.I)):
                        self.padded_steps[id(p)]=step
                        self.levels.append(p)
                        continue
                if abs(p.imagelength-self.h*p.imagewidth/self.w)<4:
                    self.levels.append(p)
        if (PurePosixPath(path).suffix.lower() in ('.tif','.tiff')
                and len(self.tf.pages)==1 and not first.pages
                and first not in self.levels):
            self._ordinary()
            return
        if first not in self.levels:
            raise ValueError('远程仅支持平铺 8 位 RGB / JPEG SVS、TIFF')
        if min(p.imagewidth*p.imagelength for p in self.levels)>16777216:
            if (len(self.levels)!=1 or first.tilewidth*first.tilelength > 512*512
                    or min(first.tilewidth,first.tilelength)<64):
                raise ValueError('缺少低倍率金字塔，且图块过大或层级不兼容')
            self.flat = True
            self.fast = (first.compression==7 and first.photometric==2 and
                         first.tilewidth==first.tilelength==128 and bool(first.jpegtables))
            if self.overview_revision!=5:
                self._restore()
                if self.overview_revision==5:
                    self.desc=first.description or ''
                    self._persist()
            self.refine_lock = threading.Lock()
            self.blocks = OrderedDict()
            self.block_bytes = 0
        self.maxlevel = math.ceil(math.log2(max(self.w,self.h)))
        self.desc=first.description or ''

    def _initial_point(self):
        # Choose a central, non-empty detailed tile for navigation only.
        p=self.levels[0]
        nx,ny=math.ceil(self.w/p.tilewidth),math.ceil(self.h/p.tilelength)
        cx,cy=nx//2,ny//2
        xs=range(max(0,cx-24),min(nx,cx+25))
        ys=range(max(0,cy-24),min(ny,cy+25))
        if p.compression==1:
            return [self.w//2,self.h//2]
        x,y=max(((x,y) for x in xs for y in ys),key=lambda q:
            p.databytecounts[q[1]*nx+q[0]]/(1+((q[0]-cx)**2+(q[1]-cy)**2)/1200))
        return [min(self.w-1,(x+.5)*p.tilewidth),min(self.h-1,(y+.5)*p.tilelength)]

    def info(self):
        if self.vendor_reader:
            info=self.vendor_reader.info()
            info.update(id=self.id,remote=True,sftpOnly=self.src.conn.sftp_only,vendor='SSH · '+info['vendor'])
            return info
        if self.staged:
            info=self.staged.reader.info()
            info.update(id=self.id,path=self.src.path,remote=True,vendor='SSH · 本机 · '+info['vendor'])
            return info
        def prop(name):
            m=re.search(name+r'\s*=\s*([0-9.]+)',self.desc)
            return number(m[1]) if m else None
        mpp,power=getattr(self,'calibration',([prop('MPP')]*2,prop('AppMag')))
        if self.kfb:
            layers,mpp,power = self.kfb.pyramid,self.kfb.mpp,self.kfb.power
        elif self.native:
            mpp,power=self.native.mpp,self.native.power
            layers=self.source_layers
        elif self.fluorescence:
            layers=self.fluorescence.pyramid
            mpp,power=self.fluorescence.mpp,self.fluorescence.power
        elif self.flat or self.raster:
            layers=pyramid([(self.w,self.h)])
        else:
            if self.ndpi:
                mpp,power=self.ndpi_mpp,self.ndpi_power
            padded=getattr(self,'padded_steps',{})
            pages=sorted(self.levels,key=lambda p:-p.imagewidth)
            layers=pyramid([(p.imagewidth,p.imagelength) for p in pages],
                           [padded.get(id(p),self.w/p.imagewidth) for p in pages])
            if self.ndpi:
                for layer,page in zip(layers,pages):
                    layer['power']=number(page.tags.valueof(65421))
        path=self.src.path
        vendor='Hamamatsu · 分段' if self.ndpi else self.native.vendor if self.native else ('Fluorescence' if self.fluorescence else self.raster.format if self.raster else 'TIFF')
        return dict(id=self.id,name=PurePosixPath(path).name,path=path,remote=True,
            width=self.w,height=self.h,size=self.src.length,levels=len(layers),pyramid=layers,
            sampled=self.flat,sftpOnly=getattr(self.src.conn,'sftp_only',False),overviewRevision=self.overview_revision,
            initialPoint=self._initial_point() if self.flat and self.overview_revision<5 else None,
            channels=self.fluorescence.channels if self.fluorescence else 0,
            mpp=mpp,
            missingBlocks=self.kfb.missing if self.kfb else 0,
            power=power,vendor='SSH · '+(self.kfb.vendor if self.kfb else vendor),
            maxLevel=self.maxlevel,tile=TILE)

    @cached_property
    def basis(self):
        return profile(self.read(min(9,self.maxlevel),0,0,'rgb'))

    def _blocks(self, page, indices):
        # Fetch only requested compressed blocks. The ordinary 1 MiB read-ahead
        # would otherwise transfer entire rows for a sparse overview.
        if getattr(self,'block_page',None) is not page:
            self.blocks.clear()
            self.block_bytes=0
            self.block_page=page
        todo = [k for k in indices if k not in self.blocks and page.databytecounts[k]]
        fetched = {}
        while todo:
            spans = []
            total = 0
            for k in todo[:512]:
                n = int(page.databytecounts[k])
                if total+n > 4194304:
                    break
                spans.append((int(page.dataoffsets[k]),n))
                total += n
            if not spans:
                raise ValueError('单个压缩图块超过 4 MiB')
            buf = self.src.conn.call('ranges',self.src.path,key=self.src.key,spans=spans)
            if len(buf)!=total:
                raise ValueError('远程图块数据不完整')
            pos = 0
            for k,(_,n) in zip(todo,spans):
                fetched[k] = buf[pos:pos+n]
                pos += n
            del todo[:len(spans)]
        for k in indices:
            if not page.databytecounts[k]:
                continue
            if k in fetched:
                self.blocks[k] = fetched[k]
                self.block_bytes += len(fetched[k])
            self.blocks.move_to_end(k)
            yield k, self.blocks[k]
        while self.block_bytes > 24 << 20 or len(self.blocks)>16384:
            self.block_bytes -= len(self.blocks.popitem(last=False)[1])

    def _flat_region(self, left, top, right, bottom, stride):
        p = self.levels[0]
        tw,th = p.tilewidth,p.tilelength
        cols = math.ceil(self.w/tw)
        xs = range(left//tw, math.ceil(right/tw),stride)
        ys = range(top//th, math.ceil(bottom/th),stride)
        # The preview represents each sampled cell by the mean of its centre tile.
        if stride>1:
            im = Image.new('RGB',(len(xs),len(ys)),'white')
        else:
            im = Image.new('RGB',(right-left,bottom-top),'white')
        positions = {}
        for j,y in enumerate(ys):
            for i,x in enumerate(xs):
                u = x + (min(stride,math.ceil(right/tw)-x)-1)//2
                v = y + (min(stride,math.ceil(bottom/th)-y)-1)//2
                positions[v*cols+u] = (i,j) if stride>1 else (x*tw-left,y*th-top)
        decode,tables = p.decode,p.jpegtables
        for k,data in self._blocks(p,list(positions)):
            tile = decode(data,k,jpegtables=tables)[0]
            if tile is None:
                continue
            src = Image.fromarray(tile[0])
            if stride>1:
                w = min(tw,self.w-k%cols*tw)
                h = min(th,self.h-k//cols*th)
                src = src.crop((0,0,w,h)).resize((1,1),Image.Resampling.BOX)
            im.paste(src,positions[k])
        return im

    @cached_property
    def _preview(self):
        p = self.levels[0]
        stride = max(2,math.ceil(math.sqrt(len(p.dataoffsets)/4096)))
        self.preview_step = (stride*p.tilewidth,stride*p.tilelength)
        return self._flat_region(0,0,self.w,self.h,stride)

    def _flat_tile(self, step, a, b, size):
        l,t = a*step,b*step
        r,d = min(self.w,l+size[0]*step),min(self.h,t+size[1]*step)
        if self.overview_image is not None and step>4:
            d0 = self.overview_step
            box = (l/d0,t/d0,r/d0,d/d0)
            with self.lock:
                return self.overview_image.resize(size,Image.Resampling.LANCZOS,box=box)
        with self.lock:
            if self.levels is None:
                try:
                    self._read_index()
                except Exception:
                    self.levels=None
                    raise
            if step>=32:
                im = self._preview
                sx,sy = self.preview_step
                box = (l/sx,t/sy,r/sx,d/sy)
                return im.resize(size,Image.Resampling.BILINEAR,box=box)
            stride = 1 if step<=4 else step//4
            im = self._flat_region(l,t,r,d,stride)
        return im.resize(size,Image.Resampling.BILINEAR if stride>1 else Image.Resampling.LANCZOS)

    def read(self,z,x,y,mode):
        if self.vendor_reader:return self.vendor_reader.read(z,x,y,mode)
        if self.staged:
            return self.staged.reader.read(z,x,y,mode)
        if self.kfb:
            im=self.kfb.tile(z,x,y)
            return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
        if self.native:
            im=self.native.dz.get_tile(z,(x,y))
            return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
        if self.fluorescence:
            with self.lock:
                return self.fluorescence.read(z,x,y,mode)
        if self.raster is not None:
            im = self.raster.tile(z,x,y)
            return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
        if not 0<=z<=self.maxlevel or min(x,y)<0: raise ValueError('无效坐标')
        step=2**(self.maxlevel-z)
        a,b=x*TILE,y*TILE
        size=min(TILE,math.ceil(self.w/step)-a),min(TILE,math.ceil(self.h/step)-b)
        if min(size)<=0: raise ValueError('视野越界')
        if self.flat:
            im = self._flat_tile(step,a,b,size)
            return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
        padded=getattr(self,'padded_steps',{})
        def scale(p):
            return padded.get(id(p),self.w/p.imagewidth)
        p=max((p for p in self.levels if scale(p)<=step*1.02),key=scale)
        w,h=p.imagewidth,p.imagelength
        sx,sy=scale(p),padded.get(id(p),self.h/h)
        l,r=[min(math.ceil(self.w/sx),round(i*step/sx)) for i in (a,a+size[0])]
        t,d=[min(math.ceil(self.h/sy),round(i*step/sy)) for i in (b,b+size[1])]
        if (r-l)*(d-t)>16777216: raise ValueError('缺少合适的金字塔层级')
        if self.ndpi:
            im=self._ndpi_read(p,l,t,r,d,size)
            return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
        tw,th=p.tilewidth,p.tilelength
        im=Image.new('RGB',(r-l,d-t),'white')
        with self.lock:
            cols=math.ceil(w/tw)
            indices=[j*cols+i for j in range(t//th,math.ceil(d/th))
                     for i in range(l//tw,math.ceil(r/tw))]
            for k,data in self._blocks(p,indices):
                tile=p.decode(data,k,jpegtables=p.jpegtables)[0]
                if tile is not None:
                    im.paste(Image.fromarray(tile[0]),(k%cols*tw-l,k//cols*th-t))
        im=im.resize(size,Image.Resampling.LANCZOS)
        return im if mode=='rgb' else transform(im,mode,self.basis if mode=='norm' else None)
