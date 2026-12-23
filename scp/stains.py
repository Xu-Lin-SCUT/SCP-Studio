"""Tile-local color separation. Fit one normalization basis per slide to avoid seams."""
from functools import lru_cache
import numpy as np
from PIL import Image

HED = np.array([[.65, .70, .29], [.07, .99, .11], [.27, .57, .78]], dtype=np.float32)
INV = np.linalg.inv(HED)
BASIS = np.array([[.5626, .7201, .4062], [.2159, .8012, .5581]], dtype=np.float32)
LOG = -np.log(np.maximum(np.arange(256, dtype=np.float32)/255, 1e-6))


def profile(image):
    od = LOG[np.asarray(image.convert('RGB')).reshape(-1, 3)]
    od = od[(od > .15).all(axis=1)]
    if len(od) < 40:
        return np.linalg.pinv(BASIS)
    _, axes = np.linalg.eigh(np.cov(od.T))
    axes = axes[:, 1:]
    projected = od @ axes
    angles = np.percentile(np.arctan2(projected[:, 1], projected[:, 0]), [1, 99])
    stains = np.stack([np.cos(angles), np.sin(angles)], axis=1) @ axes.T
    stains = stains[np.argsort(-stains[:, 0])]
    if np.linalg.cond(stains) > 100:
        return np.linalg.pinv(BASIS)
    inverse = np.linalg.pinv(stains)
    high = np.percentile(od @ inverse, 99, axis=0)
    if np.min(high) < .001:
        return np.linalg.pinv(BASIS)
    return (inverse * ([1.9705, 1.0308]/high)).astype('float32')


def transform(image, mode, basis):
    if mode == 'rgb':
        return image
    if mode.startswith('od:'):
        return separate(image,mode)
    od = LOG[np.asarray(image.convert('RGB'))]
    if mode == 'norm':
        out = (od @ basis) @ BASIS
    else:
        i = {'h': 0, 'e': 1, 'dab': 2}[mode]
        out = np.maximum(0, od @ INV[:, i:i+1])*HED[i]
    return Image.fromarray((255*np.exp(-np.maximum(0, out))).astype('uint8'))


# HPX and BPX reference vectors from scikit-image colorconv (Landini).
# The neutral component of the Masson approximation is not a measured nuclear stain.
PRESETS={
    'he':HED[:2], 'ihc':HED[[0,2]], 'hed':HED,
    'pas':np.array([[.644211,.716556,.266844],[.175411,.972178,.154589]]),
    'masson':np.array([[.7995107,.5913521,.10528667],[.09997159,.73738605,.6680326],[1,1,1]]),
}


def checked(rows):
    m=np.asarray(rows,dtype=float)
    if m.shape not in ((2,3),(3,3)) or not np.isfinite(m).all() or m.min()<0 or m.max()>100 or np.min(np.linalg.norm(m,axis=1))<1e-5:
        raise ValueError('每行需三个非负光密度值，不能全为零')
    m=m/np.linalg.norm(m,axis=1,keepdims=True)
    if np.linalg.cond(m)>60:raise ValueError('染色向量过于接近，请重新选择矩阵')
    return m


def estimate(image,reference=None):
    """Estimate two optical-density directions, keeping a common slide-wide basis."""
    od=LOG[np.asarray(image.convert('RGB'))].reshape(-1,3)
    od=od[(od>.08).all(axis=1)&(od<5).all(axis=1)]
    if len(od)<80:raise ValueError('有效组织不足，无法自适应分离')
    values,axes=np.linalg.eigh(od.T@od)
    if values[1]<values[2]*.001:raise ValueError('色彩变化太小，无法估计两种染料')
    major,minor=axes[:,2],axes[:,1]
    if major.sum()<0:major=-major
    angles=np.percentile(np.arctan2(od@minor,od@major),[1,99])
    m=checked(np.maximum(0,np.outer(np.cos(angles),major)+np.outer(np.sin(angles),minor)))
    if reference is not None:
        ref=checked(reference)
        if (m*ref).sum()<(m[::-1]*ref).sum():m=m[::-1]
        if (m*ref).sum(axis=1).min()<.84:raise ValueError('估计方向与参考染色差异过大，请检查染色方案')
    return m


def matrix(slide,scheme,method,rows=None):
    if scheme not in PRESETS and scheme!='unknown':raise ValueError('未知染色方案')
    ref=PRESETS.get(scheme)
    if method=='custom':
        m=checked(rows)
    elif method=='fixed' and ref is not None:
        m=checked(ref)
    elif method=='adaptive' and (ref is None or len(ref)==2):
        if getattr(slide,'channels',0) or getattr(slide,'fluorescence',None):raise ValueError('请直接使用采集通道')
        z=min(9,slide.maxlevel if hasattr(slide,'maxlevel') else slide.max_level)
        m=estimate(slide.read(z,0,0,'rgb'),ref)
    else:raise ValueError('此方案不支持该矩阵方式')
    if ref is not None and len(ref)!=len(m):raise ValueError('矩阵行数与染料数不符')
    return m.round(7).tolist()


@lru_cache(maxsize=128)
def decode(mode):
    if len(mode)>360:raise ValueError('矩阵参数过长')
    _,index,gray,values=mode.split(':')
    m=checked(np.array([float(v) for v in values.split(',')]).reshape(-1,3))
    if not 0<=int(index)<len(m) or gray not in ('0','1'):raise ValueError('无效通道')
    return m[int(index)].astype('f4'),np.linalg.pinv(m)[:,int(index)].astype('f4'),gray=='1'


def separate(image,mode):
    vector,projection,gray=decode(mode)
    od=LOG[np.asarray(image.convert('RGB'))]
    amount=np.maximum(0,np.einsum('ijk,k->ij',od,projection))
    if gray:
        return Image.fromarray(np.rint(255*(-np.expm1(-amount))).astype('uint8')).convert('RGB')
    return Image.fromarray(np.rint(255*np.exp(-amount[...,None]*vector)).astype('uint8'))
