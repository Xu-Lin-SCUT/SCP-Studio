"""Tile a slide on its storage host. No whole-slide RGB buffer."""
import importlib.util
import json
import math
import os
import sys
import traceback
from pathlib import Path

def save(path,value):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf8')
    tmp.replace(path)


def gpu_idle(query,processes):
    import time
    for i in range(2):
        if i:time.sleep(.4)
        used,util=map(int,query('memory.used,utilization.gpu').split(','))
        if used>512 or util>5 or processes():
            raise ValueError('GPU 正忙，已停止推理。显存已用 %d MiB，利用率 %d%%'%(used,util))


def check_gpu(spec):
    import ctypes as ct
    import subprocess
    import uuid
    if spec.get('device')!='cuda':
        return 'CPU'
    if spec.get('mode')=='existing':
        if os.getenv('SLURM_JOB_ID')!=spec['parent'] or not os.getenv('CUDA_VISIBLE_DEVICES'):
            raise ValueError('未获得作业内的 GPU 绑定')
    # Match the CUDA-visible ordinal to its physical UUID, even under Slurm remapping.
    driver=ct.CDLL('libcuda.so.1')
    device=ct.c_int()
    raw=ct.create_string_buffer(16)
    if driver.cuInit(0) or driver.cuDeviceGet(ct.byref(device),0) or driver.cuDeviceGetUuid(raw,device):
        raise ValueError('计算节点 CUDA 初始化失败或没有可见 GPU')
    gpu='GPU-'+str(uuid.UUID(bytes=raw.raw))
    def query(fields):
        return subprocess.check_output(['nvidia-smi','-i',gpu,'--query-gpu='+fields,
                '--format=csv,noheader,nounits'],timeout=10).decode().strip()
    if spec.get('mode')=='existing':
        def processes():
            return subprocess.check_output(['nvidia-smi','-i',gpu,'--query-compute-apps=pid',
                '--format=csv,noheader,nounits'],timeout=10).strip()
        gpu_idle(query,processes)
    if spec.get('engine')=='torch':
        import torch
        if not torch.cuda.is_available():
            raise ValueError('当前 PyTorch 环境不能使用 CUDA')
        torch.cuda.set_device(0)
    return 'CUDA · '+query('name')


def select_device(spec):
    if spec.get('device')!='auto':
        return check_gpu(spec)
    if spec.get('mode')!='existing':
        raise ValueError('自动模式要求已有作业')
    spec['device']='cpu'
    if spec.get('try_gpu'):
        if spec['engine']=='onnx':
            import onnxruntime as ort
            if 'CUDAExecutionProvider' not in ort.get_available_providers():
                return 'CPU · ONNX 环境未提供 CUDA'
        elif spec['engine']=='torch':
            import torch
            if not torch.version.cuda:
                return 'CPU · PyTorch 未提供 CUDA'
        else:
            return 'CPU'
        spec['device']='cuda'
        # Do not borrow CPU time from a busy GPU workload if occupancy is uncertain.
        return check_gpu(spec)
    return 'CPU'


def open_input(source):
    from contextlib import closing
    if source.suffix.lower()=='.kfb':
        # Use the exact viewer reader packaged alongside the deployed worker.
        if __package__:
            from scp.kfb import KFB
        else:
            from scp_kfb import KFB
        return closing(TileRegions(KFB(source)))
    ext=source.suffix.lower()
    if ext in ('.ibl','.sdpc','.zyp'):
        if __package__:
            from scp.vendor import READERS
        else:
            from scp_vendor import READERS
        return closing(TileRegions(READERS[ext](source)))
    if ext not in ('.jpg','.jpeg','.bmp','.webp','.png'):
        try:
            import openslide
        except (ImportError,OSError) as exc:
            if ext not in ('.tiff','.tif','.qptiff'):
                raise ValueError('计算节点缺少 OpenSlide，请检查计算 Python 环境') from exc
        else:
            try:
                return openslide.OpenSlide(str(source))
            except openslide.OpenSlideUnsupportedFormatError as exc:
                if ext not in ('.tiff','.tif','.qptiff','.svs','.ndpi'):
                    raise ValueError(f'计算节点 OpenSlide 无法解码 {ext}，请检查版本及配套文件') from exc
    return closing(RasterRegions(source))


class RasterRegions:
    """Decode small images once. Keep large inputs lazy and crop before transfer."""
    def __init__(self,source):
        from PIL import Image
        self.image=self.vips=None
        self.level_downsamples=[1]
        try:
            with Image.open(source,formats=['JPEG','BMP','WEBP','PNG','TIFF']) as im:
                if im.width*im.height<=16000000 and im.mode in ('RGB','RGBA','L','P','LA'):
                    if im.format=='TIFF' and im.mode=='L' and getattr(im,'n_frames',1)>1:
                        raise ValueError('多通道 TIFF 需明确核染通道，不能直接当作 HE 输入')
                    self.dimensions=im.size
                    self.image=im.convert('RGBA')
                    return
        except (Image.DecompressionBombError,OSError):
            pass
        os.environ.setdefault('VIPS_CONCURRENCY','1')
        try:
            import pyvips
        except (ImportError,OSError) as exc:
            raise ValueError('大图或特殊 TIFF 需要计算环境提供 pyvips 与 libvips，请检查解码依赖') from exc
        pyvips.cache_set_max_mem(64<<20)
        try:
            im=pyvips.Image.new_from_file(str(source),access='random')
        except pyvips.Error as exc:
            raise ValueError('计算节点 libvips 无法打开图片，请检查格式和文件完整性') from exc
        if im.format!='uchar' or im.interpretation not in ('srgb','b-w') or im.bands not in (1,2,3,4):
            raise ValueError('当前模型输入需要 8 位 RGB 或灰度，不自动选择多光谱通道')
        if im.bands<=2 and im.get_typeof('n-pages') and im.get('n-pages')>1:
            raise ValueError('多通道图像请明确指定核染通道')
        self.dimensions=(im.width,im.height)
        self.vips=im

    def get_best_level_for_downsample(self,scale):
        return 0

    def read_region(self,location,level,size):
        from PIL import Image
        x,y=location
        w,h=size
        if w*h>16777216:
            raise ValueError('单层图单次读取过大，请减小降采样倍数或图块边长')
        if self.image is not None:
            return self.image.crop((x,y,x+w,y+h))
        part=self.vips.crop(x,y,w,h)
        return Image.frombytes({1:'L',2:'LA',3:'RGB',4:'RGBA'}[part.bands],size,part.write_to_memory()).convert('RGBA')

    def close(self):
        if self.image is not None:self.image.close()
        self.vips=None


class TileRegions:
    """Bounded per-job tile cache. Locations are always level-zero pixels."""
    def __init__(self, reader):
        from functools import lru_cache
        self.dimensions=(reader.w,reader.h)
        self.level_downsamples=[1<<d for d in range(reader.max_level+1)]
        self.db=getattr(reader,'db',None)
        fetch=reader.tile if hasattr(reader,'tile') else lambda z,x,y:reader.read(z,x,y,'rgb')
        self.get_tile=lru_cache(maxsize=16)(fetch)
        self.max_level=reader.max_level

    def close(self):
        self.get_tile.cache_clear()
        if self.db is not None:self.db.close()

    def get_best_level_for_downsample(self,scale):
        return min(self.max_level,int(math.log2(scale)))

    def read_region(self,location,level,size):
        from PIL import Image
        scale=self.level_downsamples[level]
        x,y=(v//scale for v in location)
        w,h=size
        result=Image.new('RGBA',size)
        for row in range(y//512,(y+h+511)//512):
            for col in range(x//512,(x+w+511)//512):
                tile=self.get_tile(self.max_level-level,col,row)
                result.paste(tile,(col*512-x,row*512-y))
        return result


def run(folder):
    spec=json.loads((folder/'request.json').read_text('utf8'))
    if (folder/'cancel').exists():
        save(folder/'cancelled.json',True)
        return
    if spec.get('mode')=='existing' and os.getenv('SLURM_JOB_ID')!=spec['parent']:
        raise ValueError('实际分配与所选作业不一致')
    if spec.get('mode')=='existing':
        os.nice(10)
    device=select_device(spec)
    if spec.get('device')=='cpu':
        os.environ['CUDA_VISIBLE_DEVICES']=''
    print(device,'step',os.getenv('SLURM_STEP_ID','-'),flush=True)
    import numpy as np
    from PIL import Image
    source=Path(spec['path'])
    try:
        stat=source.stat()
    except FileNotFoundError as exc:
        raise ValueError('计算节点看不到原片，请检查共享挂载和路径') from exc
    except PermissionError as exc:
        raise ValueError('计算节点没有读取原片的权限') from exc
    if [stat.st_size,stat.st_mtime_ns]!=spec['fingerprint']:
        raise ValueError('输入切片已变化')
    with open_input(source) as slide:
        if list(slide.dimensions)!=spec['size']:
            raise ValueError('计算节点原图尺寸与阅片界面不一致')
        x,y,w,h=spec['rect']
        tile,step,batch,scale=[spec[k] for k in ('tile','stride','batch','scale')]
        level=slide.get_best_level_for_downsample(scale)
        ratio=slide.level_downsamples[level]
        if math.ceil(min(w,tile*scale)/ratio)*math.ceil(min(h,tile*scale)/ratio)>16777216:
            raise ValueError('单次解码区域过大，请减小降采样倍数或图块边长')
        span=step*scale
        rows,cols=math.ceil(h/span),math.ceil(w/span)
        total=rows*cols
        if total>500000:
            raise ValueError('超过 50 万块，请调整步长、范围或倍率')
        pool=max(1,math.ceil(max(rows,cols)/512))
        scores=np.zeros((math.ceil(rows/pool),math.ceil(cols/pool)),dtype='f4')
        save(folder/'progress.json',dict(done=0,total=total,level=level))
        plugin=Path(spec['plugin'])
        import hashlib
        if hashlib.sha256(plugin.read_bytes()).hexdigest()!=spec['digest']:
            raise ValueError('插件已修改，请重新提交')
        sys.path.insert(0,str(plugin.parent))
        modspec=importlib.util.spec_from_file_location('scp_plugin',str(plugin))
        mod=importlib.util.module_from_spec(modspec)
        sys.modules['scp_plugin']=mod
        modspec.loader.exec_module(mod)
        predict=mod.load(plugin.parent,spec)
        for start in range(0,total,batch):
            if (folder/'cancel').exists():
                save(folder/'cancelled.json',True)
                return
            images=[]
            for i in range(start,min(start+batch,total)):
                r,c=divmod(i,cols)
                left,top=c*span,r*span
                tw=min(tile*scale,w-left)
                th=min(tile*scale,h-top)
                rgba=slide.read_region((x+left,y+top),level,(math.ceil(tw/ratio),math.ceil(th/ratio)))
                patch=Image.new('RGB',(tile,tile),'white')
                size=(math.ceil(tw/scale),math.ceil(th/scale))
                if rgba.size!=size:
                    rgba=rgba.resize(size,Image.Resampling.BILINEAR)
                patch.paste(rgba,mask=rgba.getchannel('A'))
                images.append(np.asarray(patch))
            values=np.asarray(predict(np.stack(images)),dtype=float)
            if values.shape!=(len(images),) or not np.isfinite(values).all() or (values<0).any() or (values>1).any():
                raise ValueError('插件必须为每个图块返回一个 0 到 1 的有限分数')
            for i,v in enumerate(values,start):
                r,c=divmod(i,cols)
                idx=(r//pool,c//pool)
                scores[idx]=max(scores[idx],v)
            done=start+len(images)
            if done==total or start//64!=done//64:
                save(folder/'progress.json',dict(done=done,total=total,level=level))
        stat=source.stat()
        if [stat.st_size,stat.st_mtime_ns]!=spec['fingerprint']:
            raise ValueError('处理过程中切片变化')
        props=dict(x=x,y=y,width=w,height=h,downsample=span*pool,model=spec['model'],tiles=total,
                   scale=scale,level=level,slide=spec['slide'],tile=tile,stride=step,pool=pool,
                   device=device,stepId=os.getenv('SLURM_STEP_ID',''))
        save(folder/'result.json',dict(properties={'heatmap_info':props},
             heatmap_info={spec['title']:np.round(scores.astype(float),5).tolist()}))


if __name__=='__main__':
    folder=Path(sys.argv[1])
    try:
        run(folder)
    except Exception as exc:
        traceback.print_exc()
        save(folder/'error.json',str(exc)[:500])
        raise SystemExit(1)
