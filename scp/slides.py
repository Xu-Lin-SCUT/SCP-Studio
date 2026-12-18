"""Local slide readers. Pixel coordinates are always full-resolution."""
from collections import OrderedDict
from functools import cached_property
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
from threading import RLock, BoundedSemaphore

import numpy as np
import imagecodecs
import openslide
from openslide.deepzoom import DeepZoomGenerator
from PIL import Image, UnidentifiedImageError
import tifffile

from .stains import profile, transform

EXT = {'.svs', '.ndpi', '.tiff', '.tif', '.qptiff', '.mrxs', '.mrx', '.dmetrix', '.scn', '.bif', '.svslide',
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


def identity(path):
    s = path.stat()
    return sha256(f'{path}:{s.st_size}:{s.st_mtime_ns}'.encode()).hexdigest()[:24]


class Slide:
    channels = 0

    def __init__(self, path):
        self.path = path
        try:
            self.reader = openslide.OpenSlide(path)
            self.reader.set_cache(native_cache)
        except openslide.OpenSlideUnsupportedFormatError:
            try:
                image = Image.open(path)
            except UnidentifiedImageError:
                raise ValueError(f'无法识别 {path.suffix} 的编码，请确认配套文件完整或转换为金字塔 TIFF') from None
            with image:
                if image.width*image.height > MAX_READ:
                    raise ValueError('该文件没有可用金字塔，请先转换为分块金字塔 BigTIFF')
                self.reader = openslide.ImageSlide(image.convert('RGB'))
        self.w, self.h = self.reader.dimensions
        self.dz = DeepZoomGenerator(self.reader, tile_size=TILE, overlap=0)
        self.levels = self.reader.level_count
        p = self.reader.properties
        self.vendor = p.get('openslide.vendor', 'Image')
        self.mpp = [number(p.get('openslide.mpp-'+k)) for k in 'xy']
        self.power = number(p.get('openslide.objective-power'))
        self.max_level = self.dz.level_count-1
        self._overview_lock = RLock()
        self._overview = None
        for z in range(self.max_level+1):
            _, _, (w, h) = self.dz.get_tile_coordinates(z, (0, 0))
            if w*h > MAX_READ:
                raise ValueError('此切片的金字塔缺层，单块解码过大，请先补齐金字塔')

    def info(self):
        return dict(id=identity(self.path), name=self.path.name, path=str(self.path),
                    width=self.w, height=self.h, levels=self.levels, channels=self.channels,
                    mpp=self.mpp, power=self.power, vendor=self.vendor, size=self.path.stat().st_size,
                    tile=TILE, maxLevel=self.max_level)

    @cached_property
    def basis(self):
        return profile(self.dz.get_tile(min(self.max_level, 9), (0, 0)))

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
            return transform(im, mode, self.basis)
        return im


class Fluorescence(Slide):
    """Planar grayscale TIFF pages grouped by resolution, random tile access only."""
    colors = np.array([[.15, .35, 1], [.05, 1, .22], [1, .1, .04],
                      [1, .8, 0], [0, 1, 1], [1, 0, 1], [1, 1, 1]])

    def __init__(self, path):
        self.path = path
        self.pages = {}
        with tifffile.TiffFile(path) as tif:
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
        self.vendor, self.power, self.mpp = 'Fluorescence', None, [None, None]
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
        with self.path.open('rb') as file:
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
                reader = Slide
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
        token = key, z, x, y, mode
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
