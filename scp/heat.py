"""View-sized heatmap sampling. Coordinates and extents are level-zero pixels."""
import io
import math
import secrets
import threading
from collections import OrderedDict
from pathlib import Path
import numpy as np
from PIL import Image
from .heatfiles import EXT,Source,Rows,Tiff,data,fields,numeric,bounded

maps=OrderedDict()
guard=threading.RLock()
slots=threading.BoundedSemaphore(2)
colors={
    'Jet':'000080 0000ff 0080ff 00ffff 80ff80 ffff00 ff8000 ff0000 800000',
    'Turbo':'30123b 466be3 28bceb 32f298 a4fc3c edd039 fb8022 d12f05 7a0403',
    'Viridis':'440154 3b528b 21918c 5ec962 fde725',
    'Plasma':'0d0887 7e03a8 cc4778 f89540 f0f921',
    'Inferno':'000004 57106e bc3754 f98e09 fcffa4',
    'Hot':'000000 ff0000 ffff00 ffffff',
    'Coolwarm':'3b4cc0 8db0fe dddddd f4987a b40426',
}


def array(a):
    return bounded(a) if not isinstance(a,np.ndarray) else a


def scalar(d,key,default):
    value=d.get(key,default)
    return float(np.asarray(value).flat[0])


class Heat:
    def __init__(self,src,ext,name,inline=None):
        self.src=src
        self.name=name
        self.lock=threading.Lock()
        self.obj=fields(data(src,ext) if inline is None else inline)
        d=self.obj
        self.xy=None
        if 'coords' in d:
            self.xy=array(numeric(d['coords']))
            if self.xy.ndim!=2 or self.xy.shape[1]!=2 or len(self.xy)>3000000 or not np.isfinite(self.xy).all():
                raise ValueError('需要 N×2 坐标，最多 300 万块')
        self.choices={}
        skip={'coords','width','height','x','y','patch_size','downsample','patch_level','features','stride','slide_id','overview'}
        for k,v in d.items():
            if k in skip or not isinstance(k,str):continue
            try:a=numeric(v)
            except (ValueError,TypeError):continue
            shape=a.shape
            if self.xy is not None:
                if len(shape)>2 or shape[0]!=len(self.xy):continue
                count=shape[1] if len(shape)>1 else 1
            elif len(shape)==2:count=1
            elif len(shape)==3 and shape[-1]<=512:count=shape[-1]
            else:continue
            if count>512:continue
            self.choices[k]=(a,count)
        if not self.choices:raise ValueError('未找到 H×W、H×W×C 热图或与 coords 配对的分数')
        self.config=None
        self.version=0

    def close(self):
        with self.lock:
            for value in self.obj.values():
                if isinstance(value,Tiff):
                    value.file.close()
                elif isinstance(value,np.memmap):
                    value._mmap.close()
                elif type(value).__module__.startswith('h5py.') and value.id.valid:
                    value.file.close()
            if isinstance(self.src,Source):
                self.src.close()

    def info(self):
        d=self.obj
        patch=scalar(d,'patch_size',0)
        return dict(name=self.name,sparse=self.xy is not None,
            choices=[dict(key=k,count=n,shape=list(a.shape)) for k,(a,n) in self.choices.items()],
            patch=patch*scalar(d,'downsample',1),level=scalar(d,'patch_level',0),
            x=scalar(d,'x',0),y=scalar(d,'y',0),width=scalar(d,'width',0),height=scalar(d,'height',0),
            step=scalar(d,'downsample',0),palettes=list(colors))

    def configure(self,q):
        key=q['key']
        channel=int(q['channel'])
        a,count=self.choices[key]
        if not 0<=channel<count:raise ValueError('通道编号无效')
        W,H=int(q['W']),int(q['H'])
        if not 0<W<=2**32 or not 0<H<=2**32:raise ValueError('无效切片尺寸')
        self.channel=channel
        self.a=a
        self.last_grid=None
        self.overview=None
        if self.xy is None and key=='heatmap' and 'overview' in self.obj:
            low=numeric(self.obj['overview'])
            if (len(low.shape)==len(a.shape) and low.shape[2:]==a.shape[2:] and low.shape[0]<a.shape[0]
                    and low.shape[1]<a.shape[1] and math.prod(low.shape)*low.dtype.itemsize<=16<<20):
                self.overview=array(low)
        self.bounds=(0,0,W,H)
        if self.xy is not None:
            values=array(a)
            self.s=values if values.ndim==1 else values[:,channel]
            self.x,self.y=self.xy.astype(float).T
            self.w,self.h=[np.broadcast_to(np.asarray(self.obj.get(k,q['patch']),dtype=float),self.s.shape) for k in ('width','height')]
            if not all(np.isfinite(v).all() and v.min()>0 for v in (self.w,self.h)):raise ValueError('请填写原图上的图块边长')
            valid=(self.x<W)&(self.y<H)&(self.x+self.w>0)&(self.y+self.h>0)
            if not valid.any():raise ValueError('所有图块均在切片外，请检查坐标')
            sample=self.s[valid]
            skipped=int((~valid).sum())
        else:
            x,y,w,h=[float(q[k]) for k in ('x','y','width','height')]
            if not all(map(math.isfinite,(x,y,w,h))) or min(w,h)<=0 or x>=W or y>=H or x+w<=0 or y+h<=0:
                raise ValueError('热图范围无效或与切片无交集')
            self.bounds=x,y,w,h
            rows,cols=a.shape[:2]
            n=64 if isinstance(self.src,Source) or not isinstance(a,np.ndarray) else 512
            if isinstance(self.src,Source) and rows*cols>16000000:n=8
            if isinstance(a,Tiff) and len(a.levels)==1 and rows*cols>64000000:n=12
            if self.overview is not None:
                sample=self.overview if self.overview.ndim==2 else self.overview[:,:,channel]
                sample=sample[::max(1,math.ceil(sample.size/524288)),:]
            else:
                sample=self.pixels(np.unique(np.linspace(0,rows-1,min(n,rows),dtype=int)),
                                   np.unique(np.linspace(0,cols-1,min(n,cols),dtype=int)))
            skipped=0
        vals=sample[np.isfinite(sample)]
        stats=np.percentile(vals.astype(np.float64,copy=False),[0,2,98,100]).tolist() if vals.size else [0,0,1,1]
        self.version+=1
        self.config=dict(version=self.version,bounds=self.bounds,stats=stats,skipped=skipped,
                         sampled=self.xy is None and sample.size<a.shape[0]*a.shape[1])
        return self.config

    def pixels(self,ys,xs):
        a=self.a
        if self.overview is not None and min(len(ys),len(xs))>1:
            low=self.overview
            if ((ys[-1]-ys[0])*low.shape[0]>=(len(ys)-1)*a.shape[0] and
                (xs[-1]-xs[0])*low.shape[1]>=(len(xs)-1)*a.shape[1]):
                return (low if low.ndim==2 else low[:,:,self.channel])[np.ix_(
                    ys*low.shape[0]//a.shape[0],xs*low.shape[1]//a.shape[1])]
        if isinstance(a,(Rows,Tiff)):return a[ys,xs,self.channel] if len(a.shape)==3 else a[ys,xs]
        if isinstance(a,np.ndarray):
            return (a if a.ndim==2 else a[:,:,self.channel])[np.ix_(ys,xs)]
        # Read small windows once; whole-slide requests use sampled hyperslabs.
        if (int(xs[-1]-xs[0])+1)*(int(ys[-1]-ys[0])+1)*a.dtype.itemsize<=16<<20:
            y=slice(int(ys[0]),int(ys[-1])+1)
            x=slice(int(xs[0]),int(xs[-1])+1)
            block=a[y,x] if a.ndim==2 else a[y,x,self.channel]
            return block[np.ix_(ys-ys[0],xs-xs[0])]
        def runs(v):
            i=0
            while i<len(v):
                step=int(v[i+1]-v[i]) if i+1<len(v) else 1
                j=i+1
                while j<len(v) and v[j]-v[j-1]==step:j+=1
                yield slice(i,j),slice(int(v[i]),int(v[j-1])+1,step)
                i=j
        out=np.empty((len(ys),len(xs)),a.dtype)
        if len(ys)>1 and len(xs)>1 and (len(ys)>256 or len(xs)>256):
            # Strided HDF5 selections with irregular pixel spacing.
            for i,y in enumerate(ys):
                out[i]=a[int(y),xs] if a.ndim==2 else a[int(y),xs,self.channel]
            return out
        for j,y in runs(ys):
            for i,x in runs(xs):
                out[j,i]=a[y,x] if a.ndim==2 else a[y,x,self.channel]
        return out

    def point(self,x,y):
        if self.xy is not None:
            mask=(self.x<=x)&(self.y<=y)&(x<self.x+self.w)&(y<self.y+self.h)
            values=self.s[mask]
            return dict(scores=values[np.isfinite(values)][:12].tolist(),count=int(mask.sum()))
        left,top,w,h=self.bounds
        i,j=math.floor((x-left)*self.a.shape[1]/w),math.floor((y-top)*self.a.shape[0]/h)
        if not (0<=i<self.a.shape[1] and 0<=j<self.a.shape[0]):return dict(scores=[])
        v=self.pixels(np.array([j]),np.array([i]))[0,0]
        return dict(scores=[v.item()] if np.isfinite(v) else [])

    def sample(self,x,y,w,h,n,m):
        if self.xy is not None:
            use=(self.x<x+w)&(self.y<y+h)&(self.x+self.w>x)&(self.y+self.h>y)&np.isfinite(self.s)
            total=np.zeros((m+1,n+1))
            count=np.zeros_like(total)
            ids=np.flatnonzero(use)
            for start in range(0,len(ids),100000):
                k=ids[start:start+100000]
                def edges(p,d,o,length,size):
                    left=np.clip(np.ceil((p[k]-o)*size/length-.5),0,size-1).astype(int)
                    right=np.clip(np.ceil((p[k]+d[k]-o)*size/length-.5),left+1,size).astype(int)
                    return left,right
                l,r=edges(self.x,self.w,x,w,n)
                t,b=edges(self.y,self.h,y,h,m)
                for i,j,sign in ((t,l,1),(b,r,1),(t,r,-1),(b,l,-1)):
                    np.add.at(total,(i,j),self.s[k].astype(float)*sign)
                    np.add.at(count,(i,j),sign)
            for a in (count,total):
                np.cumsum(a,axis=0,out=a)
                np.cumsum(a,axis=1,out=a)
            return np.divide(total,count,out=np.full_like(total,np.nan),where=count>0)[:-1,:-1]
        left,top,width,height=self.bounds
        def indices(start,size,o,length,dim,steps):
            q=np.floor((start-o+(np.arange(steps)+.5)*size/steps)*dim/length).astype(int)
            return np.unique(np.clip(q,0,dim-1),return_inverse=True)
        xs,ix=indices(x,w,left,width,self.a.shape[1],n)
        ys,iy=indices(y,h,top,height,self.a.shape[0],m)
        return self.pixels(ys,xs)[np.ix_(iy,ix)].astype(float)

    def render(self,q):
        x,y,w,h=map(float,q['rect'])
        n,m=map(int,q['size'])
        if not (0<n<=1536 and 0<m<=1536 and 0<w<=2**32 and 0<h<=2**32):raise ValueError('显示范围无效')
        if self.xy is None:
            # Bound overview work even for non-pyramidal WSI grids. Zooming in
            # progressively restores the full local sampling resolution.
            rows,cols=self.a.shape[:2]
            dx,dy=cols*w/self.bounds[2],rows*h/self.bounds[3]
            if isinstance(self.a,np.memmap) and dx*dy>64000000:
                n,m=min(n,320),min(m,320)
            if isinstance(self.a,Rows):
                m=min(m,max(16,int((24<<20)/(max(1,dx)*self.a.dtype.itemsize*math.prod(self.a.shape[2:])))))
            elif not isinstance(self.a,np.ndarray):
                remote=isinstance(self.src,Source)
                if self.overview is not None and dx*dy*self.a.dtype.itemsize>16<<20 and dx*self.overview.shape[1]/cols>=2 and dy*self.overview.shape[0]/rows>=2:
                    n=min(n,max(1,int(dx*self.overview.shape[1]/cols)-1))
                    m=min(m,max(1,int(dy*self.overview.shape[0]/rows)-1))
                    dx,dy=n,m
                if isinstance(self.a,Tiff):
                    reduction=cols/self.a.levels[-1].imagewidth
                    dx,dy=dx/reduction,dy/reduction
                if dx*dy>16000000:
                    cap=24 if remote else 96
                    n,m=min(n,cap),min(m,cap)
                elif dx*dy>1000000 and remote and not isinstance(self.a,Tiff):
                    n,m=min(n,256),min(m,256)
        grid=(x,y,w,h,n,m)
        if self.last_grid is None or self.last_grid[0]!=grid:
            self.last_grid=grid,self.sample(x,y,w,h,n,m)
        a=self.last_grid[1]
        mask=np.isfinite(a)
        if q.get("hideZero"):mask &= a!=0
        if q.get('threshold') is not None:mask &= a>=float(q['threshold'])
        sigma=min(16,max(0,float(q['smooth'])))
        if sigma:
            from scipy.ndimage import gaussian_filter
            a=gaussian_filter(np.where(mask,a,0),sigma)/np.maximum(1e-12,gaussian_filter(mask.astype(float),sigma))
        lo,hi=map(float,q['range'])
        if not math.isfinite(lo+hi) or lo>=hi:raise ValueError('归一化上限须大于下限')
        lut=np.array([list(bytes.fromhex(c)) for c in colors[q['palette']].split()])
        u=np.clip((np.where(mask,a,lo)-lo)/(hi-lo),0,1)
        rgba=np.empty(a.shape+(4,),np.uint8)
        for i in range(3):rgba[:,:,i]=np.interp(u,np.linspace(0,1,len(lut)),lut[:,i])
        rgba[:,:,3]=mask*255
        buf=io.BytesIO()
        Image.fromarray(rgba).save(buf,'PNG',compress_level=1)
        return buf.getvalue()


def load(path,conn=None):
    ext=Path(path).suffix.lower()
    if ext not in EXT:raise ValueError('不支持该热图类型')
    with slots:
        item=Heat(Source(conn,path) if conn else Path(path),ext,Path(path).name)
    return remember(item)


def remember(item):
    info=item.info()
    with guard:
        token=secrets.token_hex(16)
        maps[token]=item
        old=maps.popitem(last=False)[1] if len(maps)>8 else None
    if old:old.close()
    return dict(token=token,**info)


def request(q):
    if q['action']=='inline':
        with slots:
            return remember(Heat(None,None,'SCP',q['result']))
    token=q['token']
    if q['action']=='close':
        with guard:old=maps.pop(token,None)
        if old:old.close()
        return {}
    with guard:
        if token not in maps:raise ValueError('热图缓存已释放，请重新导入')
        maps.move_to_end(token)
        item=maps[token]
    with item.lock,slots:
        with guard:
            if token not in maps:raise ValueError('热图已关闭')
        if q['action']=='configure':
            previous=vars(item).copy()
            try:return item.configure(q)
            except Exception:
                vars(item).update(previous)
                raise
        if not item.config or q['version']!=item.version:raise ValueError('热图参数已变更')
        if q['action']=='point':return item.point(*q['point'])
        if q['action']=='render':return item.render(q)
        raise ValueError('无效热图操作')
