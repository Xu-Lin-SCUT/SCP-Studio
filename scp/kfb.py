"""Read single-plane KFB 1.6 JPEG pyramids from local or SSH byte ranges."""
from io import BytesIO
import math
import struct

import numpy as np
from PIL import Image

ENTRY = np.dtype(dict(names=['start','x','y','w','h','power','size','delta','end'],
                      formats=['<u4']*5+['<f4','<u4','<i8','<u4'],
                      offsets=[0,4,8,12,16,20,32,36,60],itemsize=64))
LIMIT = 4 << 20


class KFB:
    def __init__(self, path, src=None):
        self.path, self.src = path, src
        length = src.length if src else path.stat().st_size
        header = self.fetch([(0,96)])
        if (header[:7] != b'\xf1\x01\xee\xeeKFB' or header[32:36] != b'JPEG'
                or struct.unpack_from('<f',header,12)[0] != np.float32(1.6)):
            raise ValueError('仅支持 KFB 1.6 JPEG 分块切片')
        count,self.h,self.w,self.power = struct.unpack_from('<4I',header,16)
        end,base,mpp = struct.unpack_from('<QQf',header,60)
        block = struct.unpack_from('<I',header,88)[0]
        if not (0<count<=2_000_000 and 96<=base<end<=length and end-base==count*64
                and 0<min(self.w,self.h)<=max(self.w,self.h)<=2_000_000
                and 0<self.power<=200 and block==256):
            raise ValueError('KFB 索引大小、倍率或分块尺寸异常')
        self.mpp = [mpp if 0<mpp<100 else None]*2
        self.max_level = (max(self.w,self.h)-1).bit_length()
        self.layers = {}
        self.pyramid = []
        total = 0
        for depth in range(self.max_level+1):
            w,h = max(1,self.w>>depth),max(1,self.h>>depth)
            rows,cols = (h+255)//256,(w+255)//256
            total += rows*cols
            if total>2_000_000:
                raise ValueError('KFB 索引过大')
            self.layers[depth] = np.zeros((rows,cols),dtype=[('offset','<i8'),('size','<u4'),('w','<u2'),('h','<u2'),('seen','<u4')])
            self.pyramid.append(dict(width=w,height=h,downsample=2**depth,power=self.power/2**depth))
        for pos in range(base,end,LIMIT):
            data = self.fetch([(pos,min(LIMIT,end-pos))])
            entries = np.frombuffer(data,ENTRY)
            good = ((entries['start']==0xeeee04f1) & (entries['end']==0xeeee04ff)
                    & (entries['delta']>=96-base) & (entries['delta']<0)
                    & (entries['size']>0) & (entries['size']<=1<<20)
                    & (entries['delta']<=-entries['size'].astype('i8')))
            entries = entries[good]
            for depth,grid in self.layers.items():
                layer = self.pyramid[depth]
                t = entries[entries['power']==layer['power']]
                if not len(t):
                    continue
                x,y = t['x'],t['y']
                if not ((x%256==0) & (y%256==0) & (x<layer['width']) & (y<layer['height'])
                        & (t['w']>0) & (t['w']<=256)
                        & (t['h']>0) & (t['h']<=256)).all():
                    raise ValueError('KFB 图块坐标或边缘尺寸异常')
                idx = y//256,x//256
                np.add.at(grid['seen'],idx,1)
                grid['offset'][idx] = base+t['delta']
                grid['size'][idx] = t['size']
                grid['w'][idx],grid['h'][idx] = t['w'],t['h']
        # A repeated coordinate is ambiguous. Never silently choose one tissue tile.
        for grid in self.layers.values():
            grid['size'][grid['seen']!=1] = 0
        self.missing = total-sum(np.count_nonzero(g['size']) for g in self.layers.values())
        if not self.layers[0]['size'].any() or not self.layers[self.max_level-8 if self.max_level>8 else 0]['size'].any():
            raise ValueError('KFB 原图或概览索引损坏，无法可靠显示')
        if self.missing:
            # Detect a displaced index before the viewer displays a blank overview.
            self.tile(min(self.max_level,8),0,0)
        self.vendor = 'KFB 1.6' + (' · 索引缺失 %d 块'%self.missing if self.missing else '')

    def fetch(self, spans):
        if self.src:
            buf = self.src.conn.call('ranges',self.src.path,key=self.src.key,spans=spans)
        else:
            with self.path.open('rb') as f:
                chunks = []
                for pos,n in spans:
                    f.seek(pos)
                    chunks.append(f.read(n))
                buf = b''.join(chunks)
        if len(buf)!=sum(n for _,n in spans):
            raise ValueError('KFB 文件读取不完整')
        return buf

    def tile(self,z,x,y):
        if not 0<=z<=self.max_level or min(x,y)<0:
            raise ValueError('无效坐标')
        depth = self.max_level-z
        step = 1<<depth
        left,top = x*512,y*512
        size = min(512,math.ceil(self.w/step)-left),min(512,math.ceil(self.h/step)-top)
        if min(size)<=0:
            raise ValueError('视野越界')
        layer = self.pyramid[depth]
        w,h = layer['width'],layer['height']
        # Deep Zoom rounds up, KFB rounds down. Repeat only the final edge pixel.
        sx,sy = min(left,w-1),min(top,h-1)
        grid = self.layers[depth]
        jobs = []
        for row in range(sy//256,min(2*y+2,grid.shape[0])):
            for col in range(sx//256,min(2*x+2,grid.shape[1])):
                pos,n,tw,th,_ = map(int,grid[row,col])
                if not n:
                    raise ValueError('KFB 当前区域缺少图块索引')
                jobs.append((col*256,row*256,pos,n,tw,th))
        buf = self.fetch([(pos,n) for _,_,pos,n,_,_ in jobs])
        image = Image.new('RGB',(min(512,w-sx),min(512,h-sy)),'white')
        start = 0
        for a,b,_,n,tw,th in jobs:
            if buf[start:start+2]!=b'\xff\xd8':
                raise ValueError('KFB 图块与索引不匹配，请核对原文件')
            with Image.open(BytesIO(buf[start:start+n]),formats=['JPEG']) as tile:
                if tile.size!=(tw,th):
                    raise ValueError('KFB JPEG 尺寸异常')
                image.paste(tile.convert('RGB'),(a-sx,b-sy))
            start += n
        if image.width<size[0]:
            image = Image.fromarray(np.pad(np.asarray(image),((0,0),(0,1),(0,0)),mode='edge'))
        if image.height<size[1]:
            image = Image.fromarray(np.pad(np.asarray(image),((0,1),(0,0),(0,0)),mode='edge'))
        return image
