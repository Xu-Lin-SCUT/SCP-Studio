"""Bounded local and remote reads for tiled slide formats."""
from collections import OrderedDict
from functools import cached_property
from io import BytesIO
import math
import struct
import threading
import uuid

import numpy as np
from PIL import Image



class Vendor:
    channels = 0
    raster = None

    def __init__(self,path,src=None):
        self.path,self.src=path,src
        self.size=src.length if src else path.stat().st_size
        self.lock=threading.RLock()
        self.cache=OrderedDict()
        self.pyramid=[]
        self.open()
        self.max_level=(max(self.w,self.h)-1).bit_length()
        self.levels=len(self.pyramid)

    def readat(self,pos,n):
        if pos<0 or n<1 or n>4194304 or pos+n>self.size:
            raise ValueError('切片数据范围异常')
        if self.src:
            data=self.src.conn.call('read',self.src.path,key=self.src.key,offset=pos,size=n)
        else:
            with self.path.open('rb') as f:
                f.seek(pos)
                data=f.read(n)
        if len(data)!=n: raise ValueError('切片数据不完整')
        return data

    def info(self):
        from .slides import identity
        return dict(name=self.path.name,path=str(self.path),id=identity(self.path) if not self.src else '',
                    height=self.h,width=self.w,levels=self.levels,pyramid=self.pyramid,channels=0,
                    vendor=self.vendor,mpp=self.mpp,power=self.power,size=self.size,tile=512,maxLevel=self.max_level)

    @cached_property
    def basis(self):
        from .stains import profile
        return profile(self.read(min(9,self.max_level),0,0,'rgb'))

    def read(self,z,x,y,mode):
        if not 0<=z<=self.max_level or min(x,y)<0: raise ValueError('无效坐标')
        step=1<<(self.max_level-z)
        w,h=min(512,math.ceil(self.w/step)-x*512),min(512,math.ceil(self.h/step)-y*512)
        if min(w,h)<=0: raise ValueError('视野越界')
        level=max(i for i,v in enumerate(self.pyramid) if v['downsample']<=step)
        factor=step//self.pyramid[level]['downsample']
        if w*h*factor**2>16777216: raise ValueError('缺少安全的概览层')
        a,b=x*512*factor,y*512*factor
        if hasattr(self,'origin'):
            a+=self.origin[0]>>level
            b+=self.origin[1]>>level
        image=Image.new('RGB',(w*factor,h*factor),'white')
        with self.lock:
            if self.src and hasattr(self,'tiles'):
                spans=[self.tiles[key] for j in range(b//self.th,math.ceil((b+h*factor)/self.th))
                       for i in range(a//self.tw,math.ceil((a+w*factor)/self.tw))
                       for key in [(level,i,j)] if key not in self.cache and key in self.tiles]
                self.batch={}
                if spans and len(spans)<=512 and sum(n for _,n in spans)<=4194304:
                    data=self.src.conn.call('ranges',self.src.path,key=self.src.key,spans=spans)
                    cursor=0
                    for pos,n in spans:
                        self.batch[pos]=data[cursor:cursor+n]
                        cursor+=n
            for j in range(b//self.th,math.ceil((b+h*factor)/self.th)):
                for i in range(a//self.tw,math.ceil((a+w*factor)/self.tw)):
                    key=level,i,j
                    if key not in self.cache:
                        tile=self.decode(*key)
                        self.cache[key]=tile
                        if len(self.cache)>max(2,min(100,12000000//(self.tw*self.th))):
                            self.cache.popitem(last=False)
                    self.cache.move_to_end(key)
                    image.paste(self.cache[key],(i*self.tw-a,j*self.th-b))
        if factor>1: image=image.resize((w,h),Image.Resampling.LANCZOS)
        if mode=="rgb":return image
        from .stains import transform
        return transform(image,mode,self.basis if mode=='norm' else None)


def remote_db(src):
    import apsw
    class File:
        def xFileSize(self):return src.length
        def xRead(self,n,offset):
            src.seek(offset)
            return src.read(n)
        def xClose(self):pass
        def xLock(self,level):pass
        def xUnlock(self,level):pass
        def xFileControl(self,op,ptr):return False
        def xSectorSize(self):return 4096
        def xDeviceCharacteristics(self):return apsw.SQLITE_IOCAP_IMMUTABLE
    class VFS(apsw.VFS):
        def xOpen(self,name,flags):
            if not flags[0]&apsw.SQLITE_OPEN_MAIN_DB: raise apsw.CantOpenError()
            flags[1]=apsw.SQLITE_OPEN_READONLY
            return File()
    name=uuid.uuid4().hex
    vfs=VFS(name,'')
    db=apsw.Connection('file:slide.ibl?immutable=1',flags=apsw.SQLITE_OPEN_READONLY|apsw.SQLITE_OPEN_URI,vfs=name)
    return db,vfs


class IBL(Vendor):
    vendor='IBL'
    def open(self):
        if self.readat(0,16)!=b'SQLite format 3\0':
            raise ValueError('IBL 文件头无效')
        try:
            self._connect()
        except Exception as exc:
            if hasattr(self,'db'):self.db.close()
            raise ValueError('IBL 数据库或图块索引无法读取') from exc

    def _connect(self):
        if self.src:
            import apsw
            self.db,self.vfs=remote_db(self.src)
            self.db.config(apsw.SQLITE_DBCONFIG_TRUSTED_SCHEMA,0)
            self.db.limit(apsw.SQLITE_LIMIT_LENGTH,8388608)
        else:
            import sqlite3
            self.db=sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro&immutable=1',
                                    uri=True,check_same_thread=False)
            self.db.execute('pragma trusted_schema=off')
            if hasattr(self.db,'setlimit'):
                self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,8388608)
        self.db.execute('pragma query_only=on')
        self.db.execute('pragma cache_size=-8192')
        self.w,self.h,self.tw,self.th,self.power,mm=next(self.db.execute(
            'select total_img_width,total_img_height,tile_width,tile_height,max_zoom_rate,pixel_size from tbl_base_info limit 1'))
        self.mpp=[float(mm)*1000 if mm else None]*2
        n=next(self.db.execute('select max(layer) from tbl_tileex_info'))[0]
        if not (0<=n<=24 and 0<min(self.tw,self.th)<=max(self.tw,self.th)<=2048 and
                0<min(self.w,self.h)<=max(self.w,self.h)<=2000000):raise ValueError('IBL 层级或尺寸异常')
        for i in range(n+1):
            self.pyramid.append(dict(width=math.ceil(self.w/2**i),height=math.ceil(self.h/2**i),downsample=2**i))

    def decode(self,level,x,y):
        row=next(self.db.execute('select case when length(data)<=8388608 then data end from tbl_tileex_info where layer=? and col=? and row=?',(level,x,y)),None)
        if row is None:return Image.new('RGB',(self.tw,self.th),'white')
        if not row[0]:raise ValueError('IBL 图块过大或为空')
        with Image.open(BytesIO(row[0]),formats=['JPEG','PNG']) as im:
            if im.width>self.tw or im.height>self.th: raise ValueError('IBL 图块尺寸不匹配')
            return im.convert('RGB')


class SDPC(Vendor):
    vendor='SDPC'
    def open(self):
        b=self.readat(0,min(self.size,1048576))
        if not b.startswith(b'SQDPSCAN'):raise ValueError('SDPC 文件头不匹配')
        n,self.w,self.h,self.tw,self.th=struct.unpack_from('<5I',b,38)
        mpp,self.power=struct.unpack_from('<dI',b,76)
        self.mpp=[mpp if 0<mpp<100 else None]*2
        if not (0<n<=24 and 0<min(self.tw,self.th)<=max(self.tw,self.th)<=2048 and
                0<min(self.w,self.h)<=max(self.w,self.h)<=2000000):raise ValueError('SDPC 尺寸异常')
        pos=b.find(b'IF'+struct.pack('<II',122,1))
        self.offsets=[]
        for i in range(n):
            if pos<0:raise ValueError('未找到 SDPC 图像索引')
            header=b[pos:pos+42] if pos+42<=len(b) else self.readat(pos,42)
            length,num,count,cols,rows,size,nxt,scale=struct.unpack_from('<5IQQf',header,2)
            if (header[:2]!=b'IF' or length!=122 or num!=i+1 or count!=cols*rows or
                    count>1000000 or scale!=2**(-i) or pos+length+4*count+size!=nxt or nxt>self.size):
                raise ValueError('SDPC 图块索引异常')
            start=pos+length
            data=b[start:start+4*count] if start+count*4<=len(b) else self.readat(start,count*4)
            offsets=np.empty(count+1,dtype=np.int64)
            offsets[0]=0
            np.cumsum(np.frombuffer(data,'<u4'),dtype=np.int64,out=offsets[1:])
            if offsets[-1]!=size: raise ValueError('SDPC 图块长度不匹配')
            self.offsets.append((cols,rows,offsets+start+4*count))
            self.pyramid.append(dict(width=math.ceil(self.w/2**i),height=math.ceil(self.h/2**i),downsample=2**i))
            pos=nxt

    def decode(self,level,x,y):
        cols,rows,offsets=self.offsets[level]
        if x>=cols or y>=rows:raise ValueError('SDPC 索引越界')
        idx=y*cols+x
        a,b=map(int,offsets[idx:idx+2])
        data=self.readat(a,b-a)
        if data.startswith(b'\xff\xd8'):
            with Image.open(BytesIO(data),formats=['JPEG']) as im:
                if im.size!=(self.tw,self.th):raise ValueError('SDPC 图块尺寸异常')
                return im.convert('RGB')
        try:
            import av
        except ImportError as exc:
            raise ValueError('此 SDPC 使用 HEVC 编码，计算 Python 环境需要 PyAV（av）') from exc
        ctx=av.CodecContext.create('hevc','r')
        ctx.thread_count=1
        ctx.options={'max_pixels':'4194304'}
        frames=ctx.decode(av.Packet(data))+ctx.decode(None)
        if len(frames)!=1 or (frames[0].width,frames[0].height)!=(self.tw,self.th):
            raise ValueError('SDPC 视频图块尺寸异常')
        return frames[0].to_image()


READERS={'.ibl':IBL,'.sdpc':SDPC}

class ZYP(Vendor):
    vendor='ZYP'
    def open(self):
        import re
        tail=self.readat(self.size-52,52)
        start,end=struct.unpack_from('<QQ',tail)
        if not (0<start<end<=self.size and tail[32:44]==b'\xff\xfe\xff\x04'+'2.01'.encode('utf-16le')):
            raise ValueError('仅支持 ZYP 2.01 单焦面 JPEG')
        if end-start>48<<20:raise ValueError('ZYP 索引超过 48 MiB')
        data=self.readat(max(0,start-65536),min(start,65536))
        def fields(buf):
            # Iterate without allocating a list of all metadata fields.
            delimiter=b'\xff\xfe\xff'
            offset=buf.find(delimiter)
            while offset>=0:
                offset+=3
                end=buf.find(delimiter,offset)
                item=buf[offset:offset+511 if end<0 else min(offset+511,end)]
                offset=end
                if item:yield item[1:1+item[0]*2].decode('utf-16le','replace')
        items=list(fields(data))
        values={k:v for k,v in zip(items,items[1:]) if k in ('ScanZoom','MicrometersPerPixel','ROILeft','ROITop','SliceSize','FlatNum','ScanMode')}
        if values.get('FlatNum')!='1' or values.get('ScanMode')!='0':
            raise ValueError('不支持多焦面 ZYP')
        self.w,self.h=map(int,values['SliceSize'].split('×'))
        if not 0<min(self.w,self.h)<=max(self.w,self.h)<=2000000:raise ValueError('ZYP 尺寸异常')
        self.power=float(values['ScanZoom'])
        self.mpp=[float(values['MicrometersPerPixel'])]*2
        self.tw=self.th=256
        self.origin=(int(values['ROILeft'])*512,int(values['ROITop'])*512)
        self.tiles={}
        buf=b''.join(self.readat(p,min(end-p,4194304)) for p in range(start,end,4194304))
        it=fields(buf)
        for item in it:
            if not re.fullmatch(r'0,0,\d+,\d+,\d+',item):continue
            _,_,level,x,y=map(int,item.split(','))
            if next(it,None)!='StartPosition':raise ValueError('ZYP 图块起始索引异常')
            pos=int(next(it))
            if next(it,None)!='DataLength':raise ValueError('ZYP 图块长度索引异常')
            n=int(next(it))
            if not 0<=pos<pos+n<=start or level>24: raise ValueError('ZYP 数据越界')
            self.tiles[level,x,y]=pos,n
        for i in range(25):
            if not any(key[0]==i for key in self.tiles):break
            self.pyramid.append(dict(width=math.ceil(self.w/2**i),height=math.ceil(self.h/2**i),downsample=2**i))
        if not self.pyramid:raise ValueError('无法解析 ZYP 索引')

    def decode(self,level,x,y):
        data=self.tiles.get((level,x,y))
        if not data:return Image.new('RGB',(256,256),'white')
        blob=getattr(self,'batch',{}).get(data[0]) or self.readat(*data)
        with Image.open(BytesIO(blob),formats=['JPEG']) as im:
            if im.size!=(256,256):raise ValueError('ZYP 图块尺寸不匹配')
            return im.convert('RGB')

READERS['.zyp']=ZYP
