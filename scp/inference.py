"""Bounded local inference on original-resolution slide regions."""
import hashlib
from functools import lru_cache
from pathlib import Path
import threading
import time
import numpy as np
from PIL import Image
from .local_engine import external_candidates
from .onnx_worker import create_session, candidates

ROOT=Path(__file__).resolve().parents[1]/'models'
# Original StarDist v0.1 grids, probability thresholds and overlap thresholds.
MODELS={
    'versatile_he':('StarDist · HE',2,0.6924782541382084,0.3,'c3b0da818e7ba529a6f9e4ff8b4a91a3c68c96a240dc85bea1a58eb532db0f36'),
}
slot=threading.Lock()
LIMIT=1024


@lru_cache(maxsize=1)
def session(name,device="cpu"):
    import onnxruntime as ort
    file=ROOT/(name+'.onnx')
    if not file.is_file():raise ValueError('当前版本缺少模型文件，请使用包含模型的客户端')
    raw=file.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=MODELS[name][-1]:
        raise ValueError('模型校验失败，请重新安装模型包')
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=2
    opts.inter_op_num_threads=1
    opts.add_session_config_entry('session.intra_op.allow_spinning','0')
    return create_session(ort,raw,device,opts)


def region(slide,rect,mode):
    x,y,w,h=map(int,rect)
    if min(x,y)<0 or min(w,h)<1 or x+w>slide.w or y+h>slide.h or max(w,h)>LIMIT:
        raise ValueError('请放大视野或选择不超过 1024 × 1024 原图像素的范围')
    out=Image.new('RGB',(w,h))
    z=slide.maxlevel if hasattr(slide,'maxlevel') else slide.max_level
    for row in range(y//512,(y+h+511)//512):
        for col in range(x//512,(x+w+511)//512):
            tile=slide.read(z,col,row,mode)
            out.paste(tile,(col*512-x,row*512-y))
    return np.asarray(out)



def suppress(centers,radii,scores,threshold):
    from scipy.spatial import cKDTree
    import shapely as sh
    if not len(scores):return []
    if len(scores)>100000:raise ValueError('候选核过密，请缩小范围或提高阈值')
    theta=np.arange(32)*(2*np.pi/32)
    rays=np.column_stack((np.cos(theta),np.sin(theta)))
    tree=cKDTree(centers)
    radii_max=radii.max(axis=1)
    radius=float(radii_max.max())
    removed=np.zeros(len(scores),bool)
    result=[]
    for i in np.argsort(-scores,kind='stable'):
        if removed[i]:continue
        pts=centers[i]+radii[i,:,None]*rays
        geom=sh.Polygon(pts)
        result.append((i,pts))
        removed[i]=True
        ids=np.asarray(tree.query_ball_point(centers[i],radii_max[i]+radius))
        ids=ids[~removed[ids]]
        if not len(ids):continue
        # StarDist's overlap metric divides by the smaller area, not the union.
        others=sh.polygons(centers[ids,None,:]+radii[ids,:,None]*rays)
        overlap=sh.area(sh.intersection(others,geom))
        removed[ids[overlap>threshold*np.minimum(sh.area(others),geom.area)]]=True
    return result


def predict(slide,params):
    if not slot.acquire(False):raise ValueError('已有模型正在运行，请稍后重试')
    try:
        return _predict(slide,params)
    finally:
        slot.release()


def _predict(slide,params):
    from shapely import Polygon,box,contains_xy
    start=time.monotonic()
    name=params['model']
    if name not in MODELS:raise ValueError('未知模型')
    title,grid,default,nms,_=MODELS[name]
    threshold=float(params.get('threshold',default))
    if not .2<=threshold<=.99:raise ValueError('阈值范围为 0.2 至 0.99')
    x,y,w,h=map(int,params['rect'])
    channels=int(getattr(slide,'channels',0) or getattr(getattr(slide,'fluorescence',None),'channels',0) or 0)
    if channels:raise ValueError('内置 HE 模型仅适用于明场 RGB 图像')
    rgb=region(slide,[x,y,w,h],'rgb')
    if min(h,w)<16:raise ValueError('区域过小，至少需要 16 × 16 像素')
    pixels=rgb
    if np.all(pixels==pixels[0,0]):raise ValueError('选区没有可识别的对比度')
    low,high=np.percentile(pixels,[1,99.8])
    if high<=low:
        low,high=float(pixels.min()),float(pixels.max())
    if high<=low:raise ValueError('选区没有可识别的对比度')
    pixels=(pixels.astype('f4')-np.float32(low))/np.float32(high-low)
    device=params.get('device','cpu')
    env=params.get('environment','builtin')
    if env=='builtin':
        centers,radii,scores=candidates(session(name,device),pixels,grid,threshold)
    else:
        centers,radii,scores=external_candidates(env,device,ROOT/(name+'.onnx'),MODELS[name][-1],pixels,grid,threshold)

    centers+=np.array([x,y])
    roi=params.get('roi')
    if roi:
        poly=Polygon(roi['location'],roi.get('holes'))
        if not poly.is_valid:raise ValueError('选中轮廓无效，请检查是否自交')
        keep=contains_xy(poly,centers[:,0],centers[:,1])
        centers,radii,scores=centers[keep],radii[keep],scores[keep]
    found=suppress(centers,radii,scores,nms)
    out=dict(center=[],type=[],contour=[],prob=[])
    bounds=box(0,0,slide.w,slide.h)
    for i,pts in found:
        if (pts<0).any() or (pts[:,0]>slide.w).any() or (pts[:,1]>slide.h).any():
            shape=Polygon(pts).intersection(bounds)
            if shape.geom_type!='Polygon' or shape.area<=0:continue
            pts=np.asarray(shape.exterior.coords)[:-1]
        out['center'].append(centers[i].tolist())
        out['type'].append(1)
        out['contour'].append(pts.round(3).tolist())
        out['prob'].append(round(float(scores[i]),5))
    count=len(out['type'])
    return dict(properties=dict(nucleus_info={'预测核':dict(type=1,color=[0,210,164],number=count)}),
                nucleus_info=out,status=f'{title} · {device.upper()} · {count} 个预测核 · 左上 ({x}, {y}) · {w} × {h} px · {time.monotonic()-start:.1f} 秒')
