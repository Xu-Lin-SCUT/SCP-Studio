"""Interchange of level-zero vector labels and patch instance masks."""
import csv
import io
import json
import math
import struct
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import PurePosixPath

import numpy as np
from PIL import Image
from defusedxml.ElementTree import fromstring

PAN=['Neoplastic','Inflammatory','Connective','Dead','Epithelial']
PALETTE=[[230,43,63],[26,125,245],[0,170,108],[245,149,19],[154,77,226],[64,190,197],[174,89,60]]
SUFFIX={'pan':'npy','mat':'mat','hover':'json','xml':'xml','csv':'csv','mask':'png','geo':'geojson','coco':'json','scp':'json','pkl':'pkl'}
MAX_PIXELS=16777216


def npy_info(header):
    # Only read the requested image from a potentially multi-GB fold.
    f=io.BytesIO(header)
    fmt=np.lib.format
    version=fmt.read_magic(f)
    shape,order,dtype=(fmt.read_array_header_1_0 if version==(1,0) else fmt.read_array_header_2_0)(f)
    if len(shape)==3:shape=(1,)+shape
    if (len(shape)!=4 or shape[-1] not in (3,6) or order or dtype.kind not in 'iuf' or
            min(shape)<1 or math.prod(shape[1:])>MAX_PIXELS*2):
        raise ValueError('请选择 PanNuke 三通道图像或六通道掩膜 NPY')
    return shape,dtype,f.tell()


def npy_spec(header):
    shape,dtype,offset=npy_info(header)
    return dict(count=shape[0],channels=shape[-1],offset=offset,length=math.prod(shape[1:])*dtype.itemsize)


def npy_slice(header,read,index,channels=6):
    shape,dtype,offset=npy_info(header)
    if shape[-1]!=channels or not 0<=index<shape[0]:
        raise ValueError(f'需要 N×H×W×{channels} 的数值型数组，请核对样本序号')
    n=math.prod(shape[1:])*dtype.itemsize
    return np.frombuffer(read(offset+n*index,n),dtype=dtype).reshape(shape[1:])


def mask_shapes(labels,types=None):
    from scipy.ndimage import find_objects
    from shapely import box,union_all
    if labels.ndim!=2 or labels.size>MAX_PIXELS or not np.isfinite(labels).all() or labels.min()<0:
        raise ValueError('实例图尺寸或数值无效')
    ids,indices=np.unique(labels,return_inverse=True)
    if len(ids)>100001:raise ValueError('实例过多，请分块导入')
    indices=indices.reshape(labels.shape).astype('i4')
    if ids[0]!=0:indices+=1
    for ident,(ys,xs) in zip(ids[ids!=0],find_objects(indices)):
        sel=labels[ys,xs]==ident
        rows,starts=np.where(np.diff(np.pad(sel.astype('i1'),((0,0),(1,1))),axis=1)==1)
        _,ends=np.where(np.diff(np.pad(sel.astype('i1'),((0,0),(1,1))),axis=1)==-1)
        if len(rows)>100000:raise ValueError('实例过于复杂')
        obj=union_all(box(starts+xs.start,rows+ys.start,ends+xs.start,rows+ys.start+1))
        if obj.geom_type!='Polygon':
            raise ValueError('存在不相连的实例，无法无损转为单个多边形')
        label=types(ident,ys,xs,sel) if types else ident
        obj=obj.simplify(0)
        yield label,list(obj.exterior.coords)[:-1],[list(r.coords) for r in obj.interiors]


def decode(raw,ext,index=0,selected='',dims=None):
    def add(name,pts,color=None,holes=()):
        name=str(name or '未分类')
        if not name.strip() or name in ('__proto__','prototype','constructor'):raise ValueError('类别名无效')
        points=np.asarray(pts,dtype=float).reshape(-1,2)
        if len(points)>3 and np.array_equal(points[0],points[-1]):points=points[:-1]
        if len(points)<3 or not np.isfinite(points).all(): raise ValueError('轮廓无效')
        if len(items)>=100000: raise ValueError('单次最多导入十万条标注')
        if name not in cats:
            rgb=color if isinstance(color,list) and len(color)>=3 else PALETTE[len(cats)%len(PALETTE)]
            cats[name]=list(map(int,rgb[:3]))+[255]
        items.append(dict(tool='多边形',type=name,location=points.tolist()))
        if holes:items[-1]['holes']=holes
    def check(shape):
        if dims and list(shape[:2])!=[dims[1],dims[0]]:
            raise ValueError('掩膜与当前图像像素尺寸不一致，请先打开对应图像块')
    cats,items={},[]
    if ext=='.npy':
        a=raw if isinstance(raw,np.ndarray) else npy_slice(raw[:65536],lambda p,n:raw[p:p+n],index)
        check(a.shape)
        for i,name in enumerate(PAN):
            for _,pts,holes in mask_shapes(a[:,:,i]):add(name,pts,PALETTE[i],holes)
    elif ext=='.mat':
        from scipy.io import loadmat,whosmat
        keys=['inst_map','type_map','inst_type','inst_uid']
        for key,shape,kind in whosmat(io.BytesIO(raw)):
            if key in keys and (math.prod(shape)>MAX_PIXELS or kind not in ('single','double','int8','int16','int32','int64','uint8','uint16','uint32','uint64')):
                raise ValueError('MAT 尺寸过大或类型不支持')
        d=loadmat(io.BytesIO(raw),variable_names=keys)
        a=d['inst_map']
        check(a.shape)
        types=d.get('inst_type',np.empty(0)).ravel()
        ids=d.get('inst_uid',np.arange(1,len(types)+1)).ravel()
        labels=dict(zip(ids,types))
        def category(i,y,x,m):
            if 'type_map' in d:
                v,c=np.unique(d['type_map'][y,x][m],return_counts=True)
                return int(v[c.argmax()])
            return int(labels.get(i,1))
        for k,pts,holes in mask_shapes(a,category):add('Class '+str(k),pts,holes=holes)
    elif ext=='.png':
        im=Image.open(io.BytesIO(raw),formats=['PNG'])
        if im.width*im.height>MAX_PIXELS: raise ValueError('请使用小于 1600 万像素的实例掩膜')
        a=np.asarray(im)
        check(a.shape)
        if a.ndim==3:
            if a.shape[2]!=3:raise ValueError('NuCLS 需要 RGB 三通道掩膜')
            labels=a[:,:,1].astype('i4')*a[:,:,2]
            labels[(a[:,:,0]==253)|(a[:,:,0]==0)]=0
            def category(i,y,x,m):return int(a[y,x,0][m][0])
        else:
            labels=a
            def category(*args):return 1
        for k,pts,holes in mask_shapes(labels,category):add('Class '+str(k),pts,holes=holes)
    elif ext=='.xml':
        for region in fromstring(raw,forbid_dtd=True).iter('Region'):
            if region.get('NegativeROA')=='1': raise ValueError('不支持带孔区域')
            add(region.get('Text') or 'Nucleus',[(v.attrib['X'],v.attrib['Y']) for v in region.iter('Vertex')])
    elif ext=='.csv':
        for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
            name=row.get('main_classification') or row.get('raw_classification') or row.get('class')
            if row.get('coords_x') and row.get('coords_y') and 'rect' not in row.get('type','').lower():
                xy=[v.strip('[] ').strip(',').split(',') for v in (row['coords_x'],row['coords_y'])]
                add(name,list(zip(*xy,strict=True)))
            else:
                x,y,r,b=[row[k] for k in ('xmin','ymin','xmax','ymax')]
                add(name,[(x,y),(r,y),(r,b),(x,b)])
                items[-1].update(tool='矩形',location=[[float(x),float(y)],[float(r),float(b)]])
            items[-1]['nucls']={k:row.get(k) or name for k in ('raw_classification','main_classification','super_classification')}
    else:
        d=json.loads(raw)
        if isinstance(d,dict) and ('annotation' in d or 'properties' in d and 'type' not in d):
            return d
        if isinstance(d,dict) and 'nuc' in d:
            for obj in d['nuc'].values():
                add(obj.get('class_name') or 'Class '+str(obj.get('type',1)),obj['contour'])
        elif isinstance(d,dict) and 'annotations' in d:
            images=d.get('images',[])
            match=[v for v in images if PurePosixPath(v['file_name'].replace(chr(92),'/')).name==selected]
            if len(images)>1 and len(match)!=1:raise ValueError('COCO 有多个图像，未唯一匹配当前文件名')
            image=(match or images or [{}])[0]
            if image.get('file_name') and selected and not match:
                raise ValueError('COCO 记录的图像文件名与当前图像不匹配')
            if 'width' in image:check((image['height'],image['width']))
            names={k['id']:k['name'] for k in d.get('categories',[])}
            for row in d['annotations']:
                if image and row['image_id']!=image['id']:continue
                seg=row['segmentation']
                if not isinstance(seg,list) or len(seg)!=1:raise ValueError('COCO 仅支持单轮廓 polygon，不支持 RLE 或多片实例')
                add(names.get(row['category_id'],'Class '+str(row['category_id'])),seg[0])
        else:
            for feature in d if isinstance(d,list) else d.get('features',[d]):
                g=feature.get('geometry',feature)
                c=feature.get('properties',{}).get('classification') or {}
                if isinstance(c,str):c={'name':c}
                if g['type'] not in ('Polygon','MultiPolygon'):raise ValueError('GeoJSON 仅支持 Polygon 和 MultiPolygon')
                for rings in g['coordinates'] if g['type']=='MultiPolygon' else [g['coordinates']]:
                    add(c.get('name'),rings[0],c.get('color'),rings[1:])
    if not items: raise ValueError('未找到可导入的轮廓')
    return dict(image_path=selected,color_and_type=cats,annotation={str(i):a for i,a in enumerate(items)})

def polygons(doc,strict=True):
    from shapely import Polygon,box
    for item in doc['annotation'].values():
        if item['tool']=='测量工具':continue
        pts=item['location']
        poly=Polygon(pts,item.get("holes")) if item['tool']=='多边形' else box(*pts[0],*pts[1])
        if strict and (not poly.is_valid or not poly.area):
            raise ValueError('轮廓自交或面积为零，请先修正标注，或关闭切块并导出原始 XML / GeoJSON')
        yield item['type'],poly


@lru_cache
def products():
    table={}
    for x in range(1,256):
        for y in range(x,256):table.setdefault(x*y,(x,y))
    return list(table.values())


def raster(objs,w,h):
    from shapely import contains_xy
    if w*h>MAX_PIXELS: raise ValueError('整片掩膜过大，请选数据集分块导出')
    inst=np.zeros((h,w),'i4')
    cls=np.zeros((h,w),'i4')
    for i,(_,poly,k) in enumerate(objs,1):
        l,t,r,b=poly.bounds
        l,t,r,b=max(0,math.floor(l)),max(0,math.floor(t)),min(w,math.ceil(r)),min(h,math.ceil(b))
        ys,xs=np.ogrid[t:b,l:r]
        sel=contains_xy(poly,xs+0.5,ys+0.5)
        if not sel.any():raise ValueError('存在小于一个像素的区域，请提高导出分辨率')
        if inst[t:b,l:r][sel].any():raise ValueError('实例重叠，无法无损生成掩膜，请修正或使用矢量格式')
        inst[t:b,l:r][sel]=i
        cls[t:b,l:r][sel]=k
    return inst,cls


def encode(fmt,objs,w,h,name,colors,mapping,source=None):
    from shapely.geometry import mapping as geometry
    f=io.BytesIO()
    if fmt not in ('geo','pan','mask','mat') and any(poly.interiors for _,poly,_ in objs):
        raise ValueError('此格式无法保留孔洞，请选择 GeoJSON 或掩膜')
    if fmt=='pan' and w*h>MAX_PIXELS//3:raise ValueError('PanNuke 掩膜过大，请使用分块导出')
    if fmt in ('pan','mask','mat'):
        inst,cls=raster(objs,w,h)
        if fmt=='pan':
            if cls.max()>5:raise ValueError('PanNuke 的类别编号必须为 1 至 5')
            arr=np.zeros((1,h,w,6),np.int32)
            for i in range(5):arr[0,:,:,i]=np.where(cls==i+1,inst,0)
            arr[0,:,:,5]=inst==0
            np.save(f,arr,allow_pickle=False)
        elif fmt=='mask':
            if len(objs)>len(products()) or cls.max()>255 or (cls==253).any():raise ValueError('NuCLS 掩膜实例或类别过多，253 为保留的视野编号')
            lookup=np.array([(0,0)]+products()[:len(objs)],'u1')
            Image.fromarray(np.dstack((cls.astype('u1'),lookup[inst]))).save(f,'PNG')
        else:
            from scipy.io import savemat
            savemat(f,dict(inst_map=inst,type_map=cls,inst_type=np.array([[k] for _,_,k in objs],dtype='i4'),
                           inst_uid=np.arange(1,len(objs)+1,dtype='i4')[:,None],
                           inst_centroid=np.array([p.centroid.coords[0] for _,p,_ in objs])))
        return f.getvalue()
    records=[]
    for i,(label,poly,k) in enumerate(objs,1):
        l,t,r,b=poly.bounds
        points=list(poly.exterior.coords)[:-1]
        records.append((i,label,poly,k,l,t,r,b,points))
    if fmt=='csv':
        s=io.StringIO(newline='')
        writer=csv.writer(s)
        writer.writerow('raw_classification main_classification super_classification type xmin ymin xmax ymax coords_x coords_y'.split())
        for i,label,poly,k,l,t,r,b,pts in records:
            if label.lstrip().startswith(('=','+','-','@')):raise ValueError('CSV 类别名不能以公式字符开头')
            original=source[i-1] if source else {}
            meta=original.get('nucls',{})
            names=[label]*3
            if meta.get('main_classification')==label:
                names=[meta[key] for key in ('raw_classification','main_classification','super_classification')]
            if any(str(v).lstrip().startswith(('=','+','-','@')) for v in names):raise ValueError('CSV 类别名不能以公式字符开头')
            kind='rectangle' if original.get('tool') in ('矩形','固定矩形') else 'polyline'
            writer.writerow(names+[kind,l,t,r,b]+[','.join(map(str,axis)) for axis in zip(*pts)])
        return s.getvalue().encode()
    if fmt=='xml':
        root=ET.Element('Annotations')
        regions=ET.SubElement(ET.SubElement(root,'Annotation',Id='1',Type='4'),'Regions')
        for i,label,poly,k,l,t,r,b,pts in records:
            vs=ET.SubElement(ET.SubElement(regions,'Region',Id=str(i),Text=label,Type='0',NegativeROA='0'),'Vertices')
            for x,y in pts:ET.SubElement(vs,'Vertex',X=str(x),Y=str(y),Z='0')
        return ET.tostring(root,encoding='utf-8',xml_declaration=True)
    if fmt=='geo':
        result=dict(type='FeatureCollection',features=[dict(type='Feature',geometry=geometry(p),
            properties=dict(objectType='annotation',classification=dict(name=n,color=colors[n][:3]))) for n,p,_ in objs])
    elif fmt=='hover':
        result=dict(mag=None,nuc={str(i):dict(bbox=[[t,l],[b,r]],centroid=poly.centroid.coords[0],
                    contour=pts,type=k,type_prob=None,class_name=label) for i,label,poly,k,l,t,r,b,pts in records})
    elif fmt=='coco':
        ids={k:n for n,k in mapping.items()}
        result=dict(images=[dict(id=1,file_name=name,width=w,height=h)],
            categories=[dict(id=k,name=n) for k,n in ids.items()],
            annotations=[dict(id=i,image_id=1,category_id=k,segmentation=[np.asarray(pts).ravel().tolist()],
                bbox=[l,t,r-l,b-t],area=poly.area,iscrowd=0) for i,label,poly,k,l,t,r,b,pts in records])
    elif fmt in ('scp','pkl'):
        from .data import annotation_pkl
        result=dict(image_path=name,color_and_type=colors,annotation={str(i):dict(tool='多边形',type=n,
                    location=list(p.exterior.coords)[:-1]) for i,(n,p,_) in enumerate(objs)})
        if fmt=='pkl':return annotation_pkl(dict(result,kind='contour_info'))
    else:raise ValueError('不支持的标注类型')
    return json.dumps(result,ensure_ascii=False,allow_nan=False).encode()


def crop(slide,x,y,size,ratio):
    # Only fetch RGB tiles that intersect this output patch.
    z=slide.maxlevel if hasattr(slide,'maxlevel') else slide.max_level
    depth=max(0,min(z,math.floor(math.log2(ratio))))
    step=2**depth
    a,b=x/step,y/step
    side=size*ratio/step
    l,t=math.floor(a),math.floor(b)
    out=Image.new('RGB',(math.ceil(a+side)-l,math.ceil(b+side)-t),'white')
    for row in range(t//512,math.ceil(min(b+side,slide.h/step)/512)):
        for col in range(l//512,math.ceil(min(a+side,slide.w/step)/512)):
            out.paste(slide.read(z-depth,col,row,'rgb'),(col*512-l,row*512-t))
    return out.resize((size,size),Image.Resampling.LANCZOS,box=(a-l,b-t,a+side-l,b+side-t))


def export(slide,options,progress=None):
    from shapely import box,affinity,STRtree
    from zipfile import ZipFile,ZIP_DEFLATED
    import hashlib
    fmt=options['format']
    doc=options['doc']
    info=slide.info()
    colors=doc['color_and_type']
    mapping={n:int(k) for n,k in options['mapping'].items() if int(k)>0}
    if any(k>65535 for k in mapping.values()):raise ValueError('类别编号超出范围')
    if fmt=='coco' and len(set(mapping.values()))!=len(mapping):raise ValueError('COCO 类别编号不能重复')
    objs=[(n,p,mapping[n]) for n,p in polygons(doc,options.get("dataset") or fmt not in ("xml","geo","csv","scp")) if n in mapping]
    if not objs:raise ValueError('没有可导出的区域，请检查标注和类别映射')
    if not options.get('dataset'):
        if fmt=='scp':
            result=dict(doc,image_path=info['name'],annotation={k:a for k,a in doc['annotation'].items()
                       if a['type'] in mapping and a['tool']!='测量工具'})
            return json.dumps(result,ensure_ascii=False).encode()
        source=[a for a in doc['annotation'].values() if a['tool']!='测量工具' and a['type'] in mapping]
        return encode(fmt,objs,slide.w,slide.h,info['name'],colors,mapping,source)
    size=int(options['size'])
    limit=int(options['limit'])
    if size not in (256,512,1024) or not 1<=limit<=1024:raise ValueError('图块大小或数量超出限制')
    ratio=1
    if options.get('mpp'):
        mpp=options.get('calibration') or info['mpp']
        if not all(mpp) or abs(mpp[0]/mpp[1]-1)>.01:raise ValueError('需要校准且近似等距的像素尺寸')
        ratio=float(options['mpp'])/mpp[0]
    elif options.get('power'):
        if not info.get('power'):raise ValueError('无物镜倍率，请按 MPP 导出')
        ratio=info['power']/float(options['power'])
    if not 1<=ratio<=256:raise ValueError('目标分辨率不能高于原图，最大下采样 256 倍')
    side=size*ratio
    cells=set()
    for _,p,_ in objs:
        a,b,c,d=p.bounds
        for j in range(max(0,int(b//side)),math.ceil(min(d,slide.h)/side)):
            for i in range(max(0,int(a//side)),math.ceil(min(c,slide.w)/side)):
                cells.add((i,j))
                if len(cells)>100000:raise ValueError('范围过大，请缩小区域或降低倍率')
    tree=STRtree([p for _,p,_ in objs])
    split=options['split']
    if split=='auto':
        bucket=int(hashlib.sha256(info['name'].encode()).hexdigest()[:8],16)%100
        split='train' if bucket<80 else 'val' if bucket<90 else 'test'
    if split not in ('train','val','test'):raise ValueError('划分无效')
    manifest=dict(source=info['name'],size=size,downsample=ratio,classes=mapping,split=split,
                  mpp=[v*ratio if v else None for v in options.get('calibration',info['mpp'])],patches=[])
    buf=io.BytesIO()
    with ZipFile(buf,'w',ZIP_DEFLATED,compresslevel=2) as archive:
        for i,j in sorted(cells,key=lambda c:c[::-1]):
            if progress:progress(len(manifest['patches']),min(len(cells),limit))
            x,y=i*side,j*side
            bounds=box(x,y,min(slide.w,x+side),min(slide.h,y+side))
            parts=[]
            for idx in sorted(tree.query(bounds)):
                label,p,k=objs[idx]
                region=p.intersection(bounds)
                for bit in getattr(region,'geoms',[region]):
                    if bit.area>0:
                        local=affinity.scale(affinity.translate(bit,-x,-y),1/ratio,1/ratio,origin=(0,0))
                        parts.append((label,local,k))
            if not parts:continue
            if len(manifest['patches'])>=limit:
                manifest['truncated']=True
                break
            image=crop(slide,x,y,size,ratio)
            stem=f'{split}/r{j}_c{i}'
            img=io.BytesIO()
            if fmt=='pan':
                np.save(img,np.asarray(image)[None],allow_pickle=False)
                types=io.BytesIO()
                np.save(types,np.array([options.get('tissue') or 'Unknown']),allow_pickle=False)
                archive.writestr(stem+'/types.npy',types.getvalue())
                imgname=stem+'/images.npy'
                maskname=stem+'/masks.npy'
            else:
                image.save(img,'PNG')
                imgname=stem+'.png'
                maskname=stem+'.labels.'+SUFFIX[fmt]
            annotation=encode(fmt,parts,size,size,imgname.split('/')[-1],colors,mapping)
            archive.writestr(imgname,img.getvalue())
            archive.writestr(maskname,annotation)
            manifest['patches'].append(dict(image=imgname,labels=maskname,x=x,y=y,count=len(parts)))
            if buf.tell()>125<<20: raise ValueError('导出包超过 125 MiB，请减少图块数量')
        if not manifest['patches']:raise ValueError('标注位于切片范围外')
        if progress:progress(len(manifest['patches']),len(manifest['patches']))
        archive.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False))
    return buf.getvalue()
