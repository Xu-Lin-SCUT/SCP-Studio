"""Numeric heatmap adapters. Never import model code or unpickle arbitrary globals."""
import csv
import io
import json
import math
import pickle
import zipfile
from collections import OrderedDict
from pathlib import Path
import numpy as np
from PIL import Image
from .data import LegacyResults
from .remote import Source, HEAT_EXT as EXT

LIMIT=128<<20


def numeric(a):
    if not hasattr(a,'shape'):a=np.asarray(a)
    if a.dtype.kind not in 'iufb' or not 1<=len(a.shape)<=4 or min(a.shape)<1:
        raise ValueError('需要非空数值型数组')
    return a


def bounded(a):
    if math.prod(a.shape)*a.dtype.itemsize>LIMIT:
        raise ValueError('此数据超过 128 MiB，请改用分块 H5、NPY 或金字塔 TIFF')
    return a[...]


class Rows:
    """Range access for remote C-order NPY. Batch disjoint spans into one SSH RPC."""
    def __init__(self,src):
        self.src=src
        version=np.lib.format.read_magic(src)
        if version not in [(1,0),(2,0)]:raise ValueError('需要 NPY v1/v2')
        self.shape,order,self.dtype=(np.lib.format.read_array_header_1_0 if version==(1,0)
                                    else np.lib.format.read_array_header_2_0)(src)
        self.start=src.tell()
        numeric(self)
        if order or self.start+math.prod(self.shape)*self.dtype.itemsize!=src.length:
            raise ValueError('远程 NPY 需要完整的 C 顺序数组')
    def __getitem__(self,key):
        if key is Ellipsis:
            self.src.seek(self.start)
            n=self.src.length-self.start
            return np.frombuffer(b''.join(self.src.read(min(4<<20,n-i)) for i in range(0,n,4<<20)),self.dtype).reshape(self.shape)
        ys,xs=key[:2]
        channels=self.shape[2] if len(self.shape)==3 else 1
        step=self.dtype.itemsize*channels
        row=self.shape[1]*step
        count=(xs[-1]-xs[0]+1)*step
        if count>4<<20:raise ValueError('远程 NPY 行过宽，请使用金字塔 TIFF')
        batch=min(512,(4<<20)//count)
        out=[]
        for i in range(0,len(ys),batch):
            spans=[(int(self.start+y*row+xs[0]*step),int(count)) for y in ys[i:i+batch]]
            buf=self.src.conn.call('ranges',self.src.path,key=self.src.key,spans=spans)
            values=np.frombuffer(buf,self.dtype).reshape(len(spans),-1,channels)
            out.append(values[:,xs-xs[0],key[2] if len(key)>2 else 0])
        return np.vstack(out)


class Tiff:
    def __init__(self,src):
        import tifffile
        self.file=tifffile.TiffFile(src,_multifile=False)
        page=self.file.pages[0]
        self.shape=page.shape
        self.dtype=page.dtype
        if page.axes!='YX':raise ValueError('TIFF 热图需单通道数值页')
        self.levels=[page]
        for p in list(self.file.series[0].levels)[1:]:
            if p.axes=='YX':self.levels.append(p.pages[0])
        self.cache=OrderedDict()
    def __getitem__(self,key):
        ys,xs=key
        scale=min(xs[1]-xs[0],ys[1]-ys[0]) if min(len(xs),len(ys))>1 else 1
        page=self.levels[0]
        for p in self.levels[1:]:
            if self.shape[1]/p.imagewidth<=scale*1.1:page=p
        xx=xs*page.imagewidth//self.shape[1]
        yy=ys*page.imagelength//self.shape[0]
        w,h=(page.tilewidth,page.tilelength) if page.is_tiled else (page.imagewidth,min(page.rowsperstrip,page.imagelength))
        if w*h*self.dtype.itemsize>32<<20:raise ValueError('TIFF 单块过大，请转换为分块 TIFF')
        out=np.empty((len(yy),len(xx)),self.dtype)
        for j in np.unique(yy//h):
            y=np.flatnonzero(yy//h==j)
            for i in np.unique(xx//w):
                x=np.flatnonzero(xx//w==i)
                n=int(j*((page.imagewidth+w-1)//w)+i)
                offset,size=page.dataoffsets[n],page.databytecounts[n]
                if not size:
                    out[np.ix_(y,x)]=0
                    continue
                if offset not in self.cache:
                    fh=self.file.filehandle
                    fh.seek(offset)
                    block=page.decode(fh.read(size),n,jpegtables=page.jpegtables)[0][0,:,:,0]
                    self.cache[offset]=block
                    while len(self.cache)>1 and len(self.cache)*block.nbytes>16<<20:self.cache.popitem(last=False)
                out[np.ix_(y,x)]=self.cache[offset][np.ix_(yy[y]%h,xx[x]%w)]
        return out


class TorchArrays(pickle.Unpickler):
    """Plain torch.save ZIP CPU/GPU tensor storage, with no PyTorch dependency."""
    types={'FloatStorage':'f4','DoubleStorage':'f8','HalfStorage':'f2','LongStorage':'i8',
           'IntStorage':'i4','ByteStorage':'u1','ShortStorage':'i2','BoolStorage':'?'}
    def persistent_load(self,pid):
        tag,dtype,key,_,n=pid
        if tag!='storage' or not str(key).isdigit() or dtype not in self.types.values():raise ValueError('未知 Tensor 存储')
        if key not in self.buffers:self.buffers[key]=self.z.read(self.folder+'data/'+str(key))
        return np.frombuffer(self.buffers[key],dtype,count=n)
    def find_class(self,m,n):
        if m=='torch' and n in self.types:return self.types[n]
        if m=='collections' and n=='OrderedDict':return OrderedDict
        if m=='torch._utils' and n in ('_rebuild_tensor','_rebuild_tensor_v2'):
            def tensor(a,start,shape,strides,*_):
                if not isinstance(a,np.ndarray) or len(shape)>4 or math.prod(shape)*a.itemsize>LIMIT:
                    raise ValueError('Tensor 过大')
                return np.ndarray(shape,dtype=a.dtype,buffer=a,offset=start*a.itemsize,
                                  strides=tuple(i*a.itemsize for i in strides))
            return tensor
        raise ValueError('仅支持纯 Tensor 或数值字典，不能加载模型或自定义对象')


def data(src,ext):
    if ext=='.npy':return Rows(src) if isinstance(src,Source) else np.load(src,mmap_mode='r',allow_pickle=False)
    if ext in ('.tif','.tiff'):return Tiff(src)
    if ext in ('.h5','.hdf5'):
        import h5py
        f=h5py.File(src,'r')
        result={k:f.attrs[k] for k in ('patch_size','patch_level','downsample','width','height','x','y') if k in f.attrs}
        for k in ('coords','scores','score','attention_scores','attention','probabilities','heatmap','overview','map','predictions','patch_size','downsample','x','y','width','height'):
            if not isinstance(f.get(k,getlink=True),h5py.HardLink):continue
            d=f[k]
            if not isinstance(d,h5py.Dataset) or d.external or d.is_virtual or d.dtype.kind not in 'iufb':continue
            if d.chunks and math.prod(d.chunks)*d.dtype.itemsize>32<<20:raise ValueError('H5 分块过大')
            result[k]=d if d.ndim else d[()]
            if k=='coords':
                for name in ('patch_size','patch_level','downsample'):
                    if name in d.attrs:result[name]=d.attrs[name]
        return result
    size=src.length if isinstance(src,Source) else src.stat().st_size
    if size>LIMIT:raise ValueError('该格式需完整解析，上限 128 MiB。大热图请用 NPY、H5 或金字塔 TIFF')
    raw=b''.join(src.read(min(4<<20,size-i)) for i in range(0,size,4<<20)) if isinstance(src,Source) else src.read_bytes()
    stream=io.BytesIO(raw)
    if ext in ('.npz','.pt','.pth'):
        with zipfile.ZipFile(stream) as z:
            if sum(i.file_size for i in z.infolist())>LIMIT:raise ValueError('解压后超过 128 MiB')
            if ext=='.npz':
                result={}
                for name in z.namelist():
                    if not name.endswith('.npy') or name=='features.npy':continue
                    part=io.BytesIO(z.read(name))
                    version=np.lib.format.read_magic(part)
                    shape,_,dt=(np.lib.format.read_array_header_1_0 if version==(1,0) else np.lib.format.read_array_header_2_0)(part)
                    if dt.hasobject or math.prod(shape)*dt.itemsize>part.getbuffer().nbytes-part.tell():raise ValueError('NPZ 数组无效')
                    part.seek(0)
                    result[name[:-4]]=np.load(part,allow_pickle=False)
                return result
            name=next((n for n in z.namelist() if n.endswith('/data.pkl')),None)
            if not name:raise ValueError('需要 torch.save ZIP 格式')
            obj=TorchArrays(io.BytesIO(z.read(name)))
            obj.z,obj.folder,obj.buffers=z,name[:-8],{}
            result=obj.load()
            if isinstance(result,dict) and any('.weight' in str(k) or '.bias' in str(k) for k in result):raise ValueError('这是模型权重，请选择推理分数')
            return result
    if ext=='.png':
        with Image.open(stream) as im:
            if im.width*im.height>32000000 or im.mode not in ('L','I','I;16','1'):raise ValueError('需要单通道 PNG，伪彩色图无法还原原始分数')
            return np.array(im)
    if ext=='.csv':
        table=np.genfromtxt(io.StringIO(raw.decode('utf-8-sig')),delimiter=',',names=True,ndmin=1,case_sensitive='lower')
        return {k:table[k] for k in table.dtype.names}
    if ext=='.json':return json.loads(raw.decode('utf-8-sig'))
    return LegacyResults(stream).load()


def fields(obj):
    if isinstance(obj,list) and obj and isinstance(obj[0],dict):
        obj={k:[r[k] for r in obj] for k in obj[0]}
    if not isinstance(obj,dict):obj={'heatmap':obj}
    if 'heatmap_info' in obj:
        props=obj.get('properties',{}).get('heatmap_info',{})
        obj={**props,**obj['heatmap_info']}
        if props.get('tiles') and props.get('downsample'):
            obj.pop('width',None)
            obj.pop('height',None)
    if 'coords' not in obj and 'x' in obj and 'y' in obj and np.ndim(obj['x']):
        obj['coords']=np.column_stack([obj.pop('x'),obj.pop('y')])
    return obj
