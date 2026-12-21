"""Local slide readers. Pixel coordinates are always full-resolution."""
from collections import OrderedDict
from contextlib import nullcontext
from functools import cached_property
from hashlib import sha256
from io import BytesIO
import math
import re
import struct
from pathlib import Path
from threading import RLock, BoundedSemaphore

import psutil
import numpy as np
from .stain_hint import metadata as stain_metadata
import imagecodecs
import openslide
from openslide.deepzoom import DeepZoomGenerator
from PIL import Image, UnidentifiedImageError, JpegImagePlugin
import tifffile

from .stains import profile, transform

EXT = {'.ibl', '.sdpc', '.zyp', '.kfb', '.svs', '.ndpi', '.tiff', '.tif', '.qptiff', '.mrxs', '.mrx', '.dmetrix', '.scn', '.bif', '.svslide',
       '.dcm', '.czi', '.vms', '.vmu', '.avs', '.png', '.jpg', '.jpeg', '.bmp', '.webp'}
TILE = 512
MAX_READ = 16_777_216
decode_slots = BoundedSemaphore(5)
native_cache = openslide.OpenSlideCache(128 << 20)


def number(value):
    try:
        v = float(value)
        return v if 0 < v < 10000 else None
    except (ValueError, TypeError):
        return None


def tiff_calibration(page):
    """Use scanner metadata, not ordinary print DPI, for physical measurements."""
    desc=(page.description or '')[:65536]
    def tag(name):
        match=re.search(r'\b'+name+r'\s*=\s*([0-9.]+)',desc,re.I)
        return number(match[1]) if match else None
    power=tag('AppMag')
    mpp=[tag('MPP')]*2
    pixels=re.search(r'<(?:\w+:)?Pixels\b[^>]*>',desc)
    if pixels:
        attrs=dict(re.findall(r"""(PhysicalSize[XY](?:Unit)?)\s*=\s*["']([^"']+)["']""",pixels[0]))
        for i,axis in enumerate('XY'):
            key='PhysicalSize'+axis
            value=number(attrs.get(key))
            unit={'µm':1,'μm':1,'um':1,'nm':.001,'mm':1000}.get(attrs.get(key+'Unit','µm'))
            if value and unit:
                mpp[i]=number(value*unit)
    unit={2:25400,3:10000}.get(page.tags.valueof(296))
    if unit:
        for i,key in enumerate((282,283)):
            pair=page.tags.valueof(key)
            if not mpp[i] and isinstance(pair,tuple) and len(pair)==2 and pair[0]:
                value=number(unit*pair[1]/pair[0])
                if value and value<=10:
                    mpp[i]=value
    return mpp,power


def pyramid(dimensions, downsamples=None):
    """Only include source levels, never Deep Zoom tiles or generated previews."""
    dims=list(dimensions)
    w,h=dims[0]
    return [dict(width=x,height=y,downsample=float(downsamples[i]) if downsamples is not None
                 else (w/x+h/y)/2) for i,(x,y) in enumerate(dims)]


def ndpi_layers(stream):
    """Read only NDPI directories, without decoding large JPEG restart tables."""
    stream.seek(0)
    header=stream.read(12)
    if header[:4]!=b'II*\0':
        return []
    offset=struct.unpack_from('<Q',header,4)[0]
    seen=set()
    layers=[]
    while offset:
        if offset in seen or len(seen)>=256:
            return []
        seen.add(offset)
        stream.seek(offset)
        count,=struct.unpack('<H',stream.read(2))
        if not 1<=count<=2048:
            return []
        entries=stream.read(count*12)
        offset,=struct.unpack('<Q',stream.read(8))
        tags={}
        for tag,kind,n,data in struct.iter_unpack('<HHI4s',entries):
            fmt={3:'<H',4:'<I',9:'<i',11:'<f'}.get(kind)
            if n==1 and fmt and tag in (256,257,65421,65424):
                tags[tag]=struct.unpack_from(fmt,data)[0]
        power=number(tags.get(65421))
        w,h=tags.get(256),tags.get(257)
        if power and tags.get(65424,0)==0 and w and h:
            layers.append((w,h,power))
    return layers


def source_pyramid(reader, path, stream=None):
    levels=pyramid(reader.level_dimensions,reader.level_downsamples)
    if path.suffix.lower()!='.ndpi':
        return levels
    try:
        with (nullcontext(stream) if stream is not None else path.open('rb')) as f:
            records=ndpi_layers(f)
        if records and records[0][:2]==reader.dimensions:
            return [dict(width=w,height=h,downsample=records[0][0]/w,power=power)
                    for w,h,power in records]
    except (OSError,ValueError,struct.error,OverflowError):
        pass
    return levels


def identity(path):
    s = path.stat()
    return sha256(f'{path}:{s.st_size}:{s.st_mtime_ns}'.encode()).hexdigest()[:24]


# Ordinary images have no random-access pyramid. Decode once, then serve
# exact 2x reductions. Serialize opens so memory estimates do not race.
raster_lock = RLock()
RASTER_EXT = ('.jpg', '.jpeg', '.png', '.bmp', '.webp')


JPEG_LARGE = 64_000_000


class Raster:
    # Only one large detail buffer per process. Keep each slide's compressed
    # JPEG and 1/8 overview so moving between slides does not redownload it.
    _detail_owner = None
    _detail = None
    _encoded = None

    def _large_jpeg(self, source, length):
        # Parse markers only. Never disable Pillow limits for other images.
        try:
            with JpegImagePlugin.JpegImageFile(source) as header:
                w,h = header.size
                if w*h <= JPEG_LARGE:
                    return False
                if header.mode not in ('L','RGB') or header.bits != 8:
                    raise ValueError('超大 JPEG 目前只支持 8 位灰度或 RGB')
                self.progressive = bool(header.info.get('progressive'))
                self.icc = header.info.get('icc_profile')
        except (SyntaxError,UnidentifiedImageError):
            return False
        finally:
            if hasattr(source,'seek'):
                source.seek(0)
        if length > 512 << 20:
            raise ValueError('JPEG 压缩文件过大，请转换为分块金字塔 TIFF')
        self.check_memory(length*3 + math.ceil(w/8)*math.ceil(h/8)*8)
        self.w,self.h,self.format = w,h,'JPEG'
        self.max_level = (max(w,h)-1).bit_length()
        self._encoded = source.read(length) if hasattr(source,'read') else Path(source).read_bytes()
        if len(self._encoded)!=length:
            raise ValueError('JPEG 数据不完整，请重新打开')
        # Verify the actual bytes again before allocating an output buffer.
        with JpegImagePlugin.JpegImageFile(BytesIO(self._encoded)) as header:
            if header.size != (w,h) or header.bits!=8 or header.mode not in ('L','RGB'):
                raise ValueError('JPEG 文件已变化，请重新打开')
            self.progressive = bool(header.info.get('progressive'))
        preview = Image.fromarray(self._decode(8))
        if self.icc:
            preview.info['icc_profile'] = self.icc
        self.images = [None,None,None,preview]
        while max(self.images[-1].size)>TILE:
            self.images.append(self.images[-1].reduce(2))
        return True

    def _decode(self, scale):
        shape = (math.ceil(self.h/scale),math.ceil(self.w/scale),3)
        required = math.prod(shape) + (32<<20)
        if self.progressive:
            required += self.w*self.h*7
        self.check_memory(required)
        try:
            return imagecodecs.jpeg8_decode(self._encoded,scale=scale,
                outcolorspace='RGB',out=np.empty(shape,dtype=np.uint8))
        except (ValueError,imagecodecs.JpegError,MemoryError) as exc:
            raise ValueError('大图 JPEG 解码失败，请检查文件完整性和可用内存') from exc

    def release_detail(self):
        with raster_lock:
            if Raster._detail_owner is not None and Raster._detail_owner() is self:
                Raster._detail = Raster._detail_owner = None

    def _detail_tile(self, depth, left, top):
        import weakref
        with raster_lock:
            owner = Raster._detail_owner
            if owner is None or owner() is not self or self._depth > depth:
                Raster._detail_owner = Raster._detail = None
                self._depth = depth
                Raster._detail = self._decode(1 << depth)
                def release(ref):
                    with raster_lock:
                        if Raster._detail_owner is ref:
                            Raster._detail = Raster._detail_owner = None
                Raster._detail_owner = weakref.ref(self,release)
            factor = 1 << (depth-self._depth)
            pixels = Raster._detail[top*factor:(top+TILE)*factor,left*factor:(left+TILE)*factor]
            tile = Image.fromarray(pixels)
            if factor>1:
                tile = tile.reduce(factor)
            if self.icc:
                tile.info['icc_profile'] = self.icc
            return tile

    def __init__(self, source, length):
        with raster_lock:
            if str(getattr(source,'path',source)).lower().endswith(('.jpeg','.jpg')):
                if self._large_jpeg(source,length):
                    return
            try:
                # WebP needs the compressed stream in memory before Image.open returns.
                if str(getattr(source, 'path', source)).lower().endswith('.webp'):
                    self.check_memory(length * 3)
                image = Image.open(source, formats=['JPEG','PNG','BMP','WEBP','TIFF'])
            except UnidentifiedImageError:
                raise ValueError('无法识别图片编码，请确认文件完整') from None
            except Image.DecompressionBombError:
                raise ValueError('图片超出解码器安全范围，请转换为分块金字塔 TIFF') from None
            try:
                pixels = image.width * image.height
                self.check_memory(pixels * (6 if image.mode == 'RGB' and 'transparency' not in image.info and image.format != 'WEBP' else 12))
                image.load()
                self.stain_hint=stain_metadata(image.info)
                self.format = image.format
                self.w, self.h = image.size
                self.max_level = (max(image.size)-1).bit_length()
                if 'A' in image.getbands() or 'transparency' in image.info:
                    rgb = Image.new('RGB',image.size,'white')
                    # Composite in strips to avoid allocating another full RGBA buffer.
                    for y in range(0,image.height,256):
                        strip = image.crop((0,y,image.width,min(image.height,y+256))).convert('RGBA')
                        rgb.paste(strip,(0,y),strip.getchannel('A'))
                    self.images = [rgb]
                else:
                    self.images = [image if image.mode == 'RGB' else image.convert('RGB')]
                # Keep the original geometry, including odd-sized right/bottom edges.
                while max(self.images[-1].size) > TILE:
                    self.images.append(self.images[-1].reduce(2))
            except Exception:
                image.close()
                raise
            if self.images[0] is not image:
                image.close()

    @staticmethod
    def check_memory(needed):
        if needed > psutil.virtual_memory().available * 0.7:
            raise ValueError('当前可用内存不足，请关闭其他大图或转换为分块金字塔 TIFF')

    def tile(self, z, x, y):
        if not 0 <= z <= self.max_level or min(x, y) < 0:
            raise ValueError('无效坐标')
        depth = self.max_level - z
        index = min(depth, len(self.images)-1)
        im = self.images[index]
        left, top = x*TILE, y*TILE
        if im is None:
            if left*(1<<depth)>=self.w or top*(1<<depth)>=self.h:
                raise ValueError('视野越界')
            return self._detail_tile(depth,left,top)
        if left >= im.width or top >= im.height:
            raise ValueError('视野越界')
        if depth > index:
            return im.reduce(1 << (depth-index))
        return im.crop((left, top, min(left+TILE,im.width), min(top+TILE,im.height)))


class Slide:
    kfb = None
    raster = None
    channels = 0

    def __init__(self, path):
        self.path = path
        if path.suffix.lower()=='.kfb':
            from .kfb import KFB
            k = self.kfb = KFB(path)
            self.w,self.h,self.max_level = k.w,k.h,k.max_level
            self.vendor,self.power,self.mpp = k.vendor,k.power,k.mpp
            self.pyramid,self.levels = k.pyramid,len(k.pyramid)
            return
        try:
            self.reader = openslide.OpenSlide(path)
            self.reader.set_cache(native_cache)
        except openslide.OpenSlideUnsupportedFormatError:
            self._ordinary(path)
            return
        self.w, self.h = self.reader.dimensions
        self.dz = DeepZoomGenerator(self.reader, tile_size=TILE, overlap=0)
        self.levels = self.reader.level_count
        p = self.reader.properties
        self.vendor = p.get('openslide.vendor', 'Image')
        self.mpp = [number(p.get('openslide.mpp-'+k)) for k in 'xy']
        self.power = number(p.get('openslide.objective-power'))
        self.pyramid = source_pyramid(self.reader,path)
        if not all(self.mpp) or not self.power:
            self._read_calibration()
        self.max_level = self.dz.level_count-1
        self._overview_lock = RLock()
        self._overview = None
        for z in range(self.max_level+1):
            _, _, (w, h) = self.dz.get_tile_coordinates(z, (0, 0))
            if w*h > MAX_READ:
                if path.suffix.lower() in ('.tif', '.tiff') and self.levels == 1:
                    self.reader.close()
                    self._ordinary(path)
                    return
                raise ValueError('此切片的金字塔缺层，单块解码过大，请先补齐金字塔')

    def _read_calibration(self):
        if self.path.suffix.lower() not in ('.svs','.tif','.tiff','.qptiff','.ndpi'):
            return
        try:
            with tifffile.TiffFile(self.path) as tif:
                self.stain_hint=stain_metadata(descriptions=[tif.pages[0].description])
                mpp,power=tiff_calibration(tif.pages[0])
            self.mpp=[a or b for a,b in zip(self.mpp,mpp)]
            self.power=self.power or power
        except (ValueError,OSError,IndexError,TypeError):
            pass

    def _ordinary(self, path):
        self.raster = Raster(path, path.stat().st_size)
        self.w, self.h = self.raster.w, self.raster.h
        self.levels = len(self.raster.images)
        self.max_level = self.raster.max_level
        self.vendor, self.mpp, self.power = 'Image', [None,None], None
        self.pyramid=pyramid([(self.w,self.h)])
        self._read_calibration()

    def info(self):
        return dict(id=identity(self.path), name=self.path.name, path=str(self.path),
                    width=self.w, height=self.h, levels=len(self.pyramid), pyramid=self.pyramid, channels=self.channels,
                    mpp=self.mpp, power=self.power, vendor=self.vendor, size=self.path.stat().st_size,
                    missingBlocks=self.kfb.missing if self.kfb else 0,
                    tile=TILE, maxLevel=self.max_level)

    @cached_property
    def basis(self):
        return profile(self._base_tile(min(self.max_level, 9), 0, 0))

    def _ndpi_preview(self, size):
        """Fast path for an ordinary 8-bit JPEG overview stored as a single strip.
        Verify TIFF and JPEG dimensions independently before decoding. Unsupported
        layouts, including focal stacks, keep the OpenSlide rendering path.
        """
        if self.path.suffix.lower() != '.ndpi':
            return None
        try:
            with tifffile.TiffFile(self.path) as tf:
                if not tf.is_ndpi:
                    return None
                for page in tf.pages:
                    w,h = page.imagewidth, page.imagelength
                    if w > size[0]*8 or h > size[1]*8 or w*h>36_000_000:
                        continue
                    ratio = w//size[0]
                    if ratio not in (1,2,4,8) or (w,h)!=(size[0]*ratio,size[1]*ratio):
                        continue
                    if (page.compression != 7 or page.photometric != 6 or
                        page.samplesperpixel!=3 or page.bitspersample!=8 or
                        page.tags.valueof(65424,0)!=0 or page.tags.valueof(65421,0)<=0):
                        continue
                    offsets=page.tags[273].value
                    lengths=page.tags[279].value
                    if len(offsets)!=1 or len(lengths)!=1 or not 0<lengths[0]<=24<<20:
                        continue
                    tf.filehandle.seek(offsets[0])
                    encoded=tf.filehandle.read(lengths[0])
                    with Image.open(BytesIO(encoded)) as jpeg:
                        if jpeg.format!='JPEG' or jpeg.size!=(w,h) or jpeg.mode!='RGB':
                            continue
                    preview=Image.fromarray(imagecodecs.jpeg8_decode(encoded,scale=ratio))
                    if preview.size==size:
                        return preview
        except (OSError, KeyError, TypeError, ValueError, RuntimeError, IndexError):
            return None

    def _base_tile(self,z,x,y):
        if self.kfb: return self.kfb.tile(z,x,y)
        if self.raster is not None:
            return self.raster.tile(z,x,y)
        # NDPI stores long JPEG strips. Decode the shared low-resolution view once,
        # instead of repeating full-width strip reads for each overview tile.
        if self.vendor != 'hamamatsu' or self.max_level < 14 or z > 11:
            return self.dz.get_tile(z,(x,y))
        self.dz.get_tile_coordinates(z,(x,y))
        downsample=2**(self.max_level-11)
        if downsample not in self.reader.level_downsamples:
            return self.dz.get_tile(z,(x,y))
        with self._overview_lock:
            if self._overview is None:
                level=self.reader.level_downsamples.index(downsample)
                size=self.reader.level_dimensions[level]
                rgb=self._ndpi_preview(size) if self.reader.color_profile is None else None
                if rgb is None:
                    rgba=self.reader.read_region((0,0),level,size)
                    rgb=Image.new('RGB',size,'white')
                    rgb.paste(rgba,mask=rgba.getchannel('A'))
                    rgb.info.update(rgba.info)
                self._overview=rgb
        step=TILE*(2**(11-z))
        im=self._overview
        tile=im.crop((x*step,y*step,min((x+1)*step,im.width),min((y+1)*step,im.height)))
        return tile.resize(self.dz.get_tile_dimensions(z,(x,y)),Image.Resampling.LANCZOS)

    def read(self, z, x, y, mode):
        im = self._base_tile(z, x, y)
        if mode != 'rgb':
            return transform(im, mode, self.basis if mode=='norm' else None)
        return im


class Fluorescence(Slide):
    """Planar grayscale TIFF pages grouped by resolution, random tile access only."""
    colors = np.array([[.15, .35, 1], [.05, 1, .22], [1, .1, .04],
                      [1, .8, 0], [0, 1, 1], [1, 0, 1], [1, 1, 1]])

    def __init__(self, path, source=None, opened=None):
        self.path = path
        self.source = source
        self.pages = {}
        with (nullcontext(opened) if opened is not None else tifffile.TiffFile(path)) as tif:
            for p in tif.pages:
                if p.samplesperpixel == 1 and p.is_tiled and p.dtype.kind == 'u':
                    # Resolve lazy TIFF decoder metadata while its handle is still open.
                    _ = p.decode, p.jpegtables, p.dataoffsets, p.databytecounts
                    self.pages.setdefault((p.imagewidth, p.imagelength), []).append(p)
        if not self.pages:
            raise ValueError('未找到平铺的单通道荧光图层')
        self.w, self.h = max(self.pages)
        self.channels = len(self.pages[self.w, self.h])
        self.pages = {k: v for k, v in self.pages.items() if len(
            v) == self.channels and abs(k[1]-self.h*k[0]/self.w) < 3}
        self.levels = len(self.pages)
        self.max_level = math.ceil(math.log2(max(self.w, self.h)))
        self.vendor='Fluorescence'
        self.pyramid=pyramid(sorted(self.pages,reverse=True))
        self.stain_hint=stain_metadata(descriptions=[self.pages[self.w,self.h][0].description])
        self.mpp,self.power=tiff_calibration(self.pages[self.w,self.h][0])
        for z in range(self.max_level+1):
            self.choose(z)

    def choose(self, z):
        step = 2**(self.max_level-z)
        dims = min(self.pages, key=lambda d: abs(math.log2(self.w/d[0]/step)))
        if min(TILE*step*self.pages_scale(dims), max(dims))**2 > MAX_READ:
            raise ValueError('荧光金字塔缺层，无法安全解码')
        return dims, step

    def pages_scale(self, dims):
        return dims[0]/self.w

    def read(self, z, x, y, mode):
        if not (0 <= z <= self.max_level and x >= 0 and y >= 0):
            raise ValueError('坐标越界')
        dims, step = self.choose(z)
        size = tuple(min(TILE, math.ceil(v/step)-a*TILE) for v, a in zip((self.w, self.h), (x, y)))
        if min(size) <= 0:
            raise ValueError('坐标越界')
        gains = [float(i) for i in mode.split(',')] if mode != 'rgb' else [1]*self.channels
        if len(gains) != self.channels or not all(0 <= g <= 20 for g in gains):
            raise ValueError('通道参数无效')
        out = np.zeros((size[1], size[0], 3), np.float32)
        sx, sy = dims[0]*step/self.w, dims[1]*step/self.h
        l, t = round(x*TILE*sx), round(y*TILE*sy)
        r, b = min(dims[0], round((x*TILE+size[0])*sx)), min(dims[1], round((y*TILE+size[1])*sy))
        with (nullcontext(self.source) if self.source is not None else self.path.open('rb')) as file:
            for k, p in enumerate(self.pages[dims]):
                if gains[k] == 0:
                    continue
                tw, th = p.tilewidth, p.tilelength
                if tw*th > MAX_READ:
                    raise ValueError('荧光瓦片过大')
                plane = np.zeros((b-t, r-l), dtype=p.dtype)
                for j in range(t//th, math.ceil(b/th)):
                    for i in range(l//tw, math.ceil(r/tw)):
                        idx = j*math.ceil(dims[0]/tw)+i
                        file.seek(p.dataoffsets[idx])
                        tile = p.decode(
                            file.read(p.databytecounts[idx]), idx, jpegtables=p.jpegtables)[0]
                        if tile is None:
                            continue
                        a, c = max(l, i*tw), max(t, j*th)
                        d, e = min(r, (i+1)*tw), min(b, (j+1)*th)
                        plane[c-t:e-t, a-l:d-l] = tile[0, c-j*th:e-j*th, a-i*tw:d-i*tw, 0]
                image = Image.fromarray(plane.astype('float32') *
                                        (255/np.iinfo(p.dtype).max)).resize(size)
                out += np.asarray(image)[:, :, None]*self.colors[k % len(self.colors)]*gains[k]
        return Image.fromarray(np.clip(out, 0, 255).astype('uint8'))


class Store:
    def __init__(self):
        self.paths = {}
        self.slides = OrderedDict()
        self.tiles = OrderedDict()
        self.lock = RLock()
        self.bytes = self.hits = self.misses = 0

    def add(self, path):
        path = Path(path).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() not in EXT:
            raise ValueError('不支持的切片格式')
        key = identity(path)
        with self.lock:
            self.paths[key] = path
        return key

    def get(self, key):
        with self.lock:
            if key not in self.slides:
                path = self.paths[key]
                if identity(path) != key:
                    raise ValueError('文件已变化，请重新打开')
                from .vendor import READERS
                reader = READERS.get(path.suffix.lower(),Slide)
                if path.suffix.lower() in ('.tif', '.tiff', '.qptiff'):
                    with tifffile.TiffFile(path) as f:
                        p = f.pages[0]
                        if p.is_tiled and p.samplesperpixel == 1:
                            reader = Fluorescence
                self.slides[key] = reader(path)
                if len(self.slides) > 4:
                    self.slides.popitem(last=False)
            self.slides.move_to_end(key)
            return self.slides[key]

    def tile(self, key, z, x, y, mode, source=None):
        token = key, z, x, y, mode, getattr(source,'overview_revision',0)
        with self.lock:
            if token in self.tiles:
                self.hits += 1
                self.tiles.move_to_end(token)
                return self.tiles[token]
            self.misses += 1
        with decode_slots:
            im = (source or self.get(key)).read(z, x, y, mode)
            buf = BytesIO()
            im.save(buf, 'JPEG', quality=92, subsampling=0, icc_profile=im.info.get(
                'icc_profile') if mode == 'rgb' else None)
            data = buf.getvalue()
        with self.lock:
            if token not in self.tiles:
                self.bytes += len(data)
                self.tiles[token] = data
            while self.bytes > 96 << 20 or len(self.tiles) > 4096:
                self.bytes -= len(self.tiles.popitem(last=False)[1])
        return data
