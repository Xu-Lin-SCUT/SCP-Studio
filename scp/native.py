"""OpenSlide RPC. The embedded worker uses only Python stdlib and existing native libraries."""
import math
import zlib
from PIL import Image
from openslide.deepzoom import DeepZoomGenerator
from .slides import MAX_READ, TILE, number

NATIVE_WORKER = r"""
import ctypes as C,glob,zlib
from collections import OrderedDict
native_handles=OrderedDict()
osl=None

def load_osl():
    global osl
    if osl is not None: return osl
    if os.name=='nt':
        candidates=[os.path.join(sys.prefix,'Lib','site-packages','openslide_bin','libopenslide-1.dll')]
    else:
        candidates=['libopenslide.so.1','libopenslide.so.0']
        for root in ('~/.conda/envs/*','~/miniconda3/envs/*','~/anaconda3/envs/*','~/miniconda3','~/anaconda3'):
            for name in sorted(glob.glob(os.path.expanduser(root+'/lib/libopenslide.so*'))):
                s=os.stat(name)
                if s.st_uid in (0,os.getuid()) and not s.st_mode & 2:
                    candidates.append(name)
    P,S,I,L,D=C.c_void_p,C.c_char_p,C.c_int32,C.c_int64,C.c_double
    for name in candidates:
        try:
            lib=C.CDLL(name)
            def bind(fn,ret,*args):
                f=getattr(lib,'openslide_'+fn)
                f.restype=ret
                f.argtypes=args
            bind('open',P,S)
            bind('close',None,P)
            bind('get_error',S,P)
            bind('get_level_count',I,P)
            bind('get_level_dimensions',None,P,I,C.POINTER(L),C.POINTER(L))
            bind('get_level_downsample',D,P,I)
            bind('get_property_value',S,P,S)
            bind('get_property_names',C.POINTER(S),P)
            bind('read_region',None,P,P,L,L,I,L,L)
            if hasattr(lib,'openslide_get_icc_profile_size'):
                bind('get_icc_profile_size',L,P)
                bind('read_icc_profile',None,P,P)
            osl=lib
            return lib
        except (OSError,AttributeError): pass
    raise ValueError('OPENSLIDE_MISSING')

def native(p,key,req):
    lib=load_osl()
    ident=(p,tuple(key))
    if ident not in native_handles:
        if len(native_handles)>=2: lib.openslide_close(native_handles.popitem(last=False)[1])
        h=lib.openslide_open(p.encode('utf8'))
        if not h: raise ValueError('OPENSLIDE_UNSUPPORTED')
        native_handles[ident]=h
    native_handles.move_to_end(ident)
    h=native_handles[ident]
    def check():
        err=lib.openslide_get_error(h)
        if err:
            lib.openslide_close(native_handles.pop(ident))
            raise ValueError('OpenSlide: '+err.decode('utf8','replace')[:500])
    check()
    count=lib.openslide_get_level_count(h)
    if req['op']=='osinfo':
        if not 0<count<=1024: raise ValueError('Invalid level count')
        levels=[]
        for i in range(count):
            w,y=C.c_int64(),C.c_int64()
            lib.openslide_get_level_dimensions(h,i,C.byref(w),C.byref(y))
            levels.append([w.value,y.value,lib.openslide_get_level_downsample(h,i)])
        props={}
        for k in ('vendor','mpp-x','mpp-y','objective-power','background-color'):
            v=lib.openslide_get_property_value(h,('openslide.'+k).encode())
            if v: props['openslide.'+k]=v.decode('utf8','replace')
        names=lib.openslide_get_property_names(h)
        if names:
            for i in range(16384):
                key=names[i]
                if not key:break
                name=key.decode('utf8','replace')
                if ('stain' in name.lower() or name.lower() in ('tiff.imagedescription','openslide.comment')) and len(props)<48:
                    value=lib.openslide_get_property_value(h,key)
                    if value:props[name]=value[:65536].decode('utf8','replace')
        size=lib.openslide_get_icc_profile_size(h) if hasattr(lib,'openslide_get_icc_profile_size') else 0
        check()
        return json.dumps([levels,props,size]).encode()
    if req['op']=='osicc':
        size=lib.openslide_get_icc_profile_size(h)
        if not 0<size<=4194304: raise ValueError('Invalid ICC size')
        buf=C.create_string_buffer(size)
        lib.openslide_read_icc_profile(h,buf)
        check()
        return buf.raw
    x,y,level,w,height=req['rect']
    if not 0<=level<count or min(x,y)<0 or min(w,height)<1 or w*height>1000000:
        raise ValueError('Invalid region')
    buf=C.create_string_buffer(w*height*4)
    lib.openslide_read_region(h,buf,x,y,level,w,height)
    check()
    return zlib.compress(buf.raw,1)
"""


class RemoteOpenSlide:
    """Expose the same region interface consumed by local DeepZoomGenerator."""
    def __init__(self, src):
        self.src = src
        levels, self.properties, icc_size = self.call('osinfo')
        if not levels or any(min(w,h)<1 or not math.isfinite(d) or d<=0 for w,h,d in levels):
            raise ValueError('远程切片的层级数据异常')
        self.level_dimensions = tuple((w,h) for w,h,_ in levels)
        self.level_downsamples = tuple(d for _,_,d in levels)
        self.level_count = len(levels)
        self.dimensions = self.level_dimensions[0]
        self.profile = self.call('osicc') if 0 < icc_size <= 4194304 else None
        self.dz = DeepZoomGenerator(self,tile_size=TILE,overlap=0)
        self.vendor = self.properties.get('openslide.vendor','OpenSlide')
        self.mpp = [number(self.properties.get('openslide.mpp-'+k)) for k in 'xy']
        self.power = number(self.properties.get('openslide.objective-power'))
        for z in range(self.dz.level_count):
            _,_,(w,h) = self.dz.get_tile_coordinates(z,(0,0))
            if w*h>MAX_READ:
                raise ValueError('切片缺少低倍率层，单次读取区域过大')

    def call(self,op,**kw):
        return self.src.conn.call(op,self.src.path,key=self.src.key,**kw)

    def get_best_level_for_downsample(self, step):
        return max((i for i,d in enumerate(self.level_downsamples) if d<=step),default=0)

    def read_region(self, location, level, size):
        w,h = size
        if min(w,h)<1 or w*h>MAX_READ:
            raise ValueError('读取区域越界')
        result = Image.new('RGBA',size)
        step = self.level_downsamples[level]
        for x in range(0,w,1000):
            width=min(1000,w-x)
            rows=1000000//width
            for y in range(0,h,rows):
                height=min(rows,h-y)
                rect=[location[0]+round(x*step),location[1]+round(y*step),level,width,height]
                packed=self.call('osregion',rect=rect)
                limit=width*height*4
                stream=zlib.decompressobj()
                data=stream.decompress(packed,limit+1)
                if len(data)!=limit or not stream.eof:
                    raise ValueError('远程图块数据不完整')
                image=Image.frombytes('RGBa',(width,height),data,'raw','BGRa')
                result.paste(image.convert('RGBA'),(x,y))
        if self.profile:
            result.info['icc_profile']=self.profile
        return result
