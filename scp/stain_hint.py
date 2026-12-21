"""Conservative stain hints for display only; never use paths or labels as evidence."""
import html
import re
import numpy as np

KEY = re.compile(r'(?:^|[. /:_-])(?:stain(?:ing)?(?:[ _-]?(?:method|name|type|protocol))?|染色(?:类型|方法|名称)?)$',re.I)
FIELD = re.compile(r'''(?:^|[|;,\n\r><{\s])["']?(?:stain(?:ing)?(?:[ _-]?(?:method|name|type|protocol))?|染色(?:类型|方法|名称)?)["']?\s*(?:[:=：]|>)\s*["']?([^"'<>|;,\n\r}]{1,90})''',re.I)
NAMES = {
    'HE':r'h\s*(?:&|\+|/|-|and)?\s*e|h[ae]+matoxylin\s*(?:&|\+|/|-|and)?\s*eosin|苏木(?:精|素)[、+\s-]*伊红',
    'IHC':r'ihc(?:[\s-]*\(?dab\)?)?|immunohistochemistry|immunohistochemical|免疫组化|免疫组织化学',
    'PAS':r'pas|periodic acid.schiff',
    'Masson':r"masson(?:'s)?(?: trichrome)?",
    'IF':r'if|immunofluorescence|免疫荧光',
    'H-DAB':r'h[\s-]*dab|hematoxylin[\s-]*dab',
    'DAB':r'dab',
}


def metadata(props=None, descriptions=()):
    values=[]
    for key in props or {}:
        if KEY.search(str(key).strip()): values.append(str(props[key])[:100])
        elif str(key).lower().endswith(('description','comment','imagedescription')):
            descriptions=(*descriptions,props[key])
    for desc in descriptions:
        text=html.unescape(str(desc or '')[:65536]).strip()
        values.extend(FIELD.findall(text))
        if len(text)<64:values.append(text)
    found=set()
    for value in values:
        clean=html.unescape(value).strip(' .\t\r\n')
        for name,pattern in NAMES.items():
            if re.fullmatch(pattern,clean,re.I):
                found.add(name)
    if len(found)>1:
        return dict(label='无法确定',source='元数据冲突')
    if found:return dict(label=found.pop(),source='元数据')


def infer(image):
    thumb=image.convert('RGB')
    thumb.thumbnail((384,384))
    rgb=np.asarray(thumb,dtype=np.int16).reshape(-1,3)
    r,g,b=rgb.T
    tissue=(rgb.max(1)-rgb.min(1)>12)&(g<225)&(rgb.max(1)>45)
    n=int(tissue.sum())
    if n>=max(160,len(rgb)*.008):
        pink=np.count_nonzero(tissue&(r-g>15)&(b-g>6))/n
        brown=np.count_nonzero(tissue&(r-b>16)&(g-b>4)&(r>g))/n
        blue=np.count_nonzero(tissue&(b-r>8)&(b-g>4))/n
        if pink>.42 and brown<.055 and blue>.012:
            return dict(label='HE',source='图像推测')
        if brown>.035 and blue>.025 and pink<.16:
            return dict(label='IHC',source='图像推测')
    return dict(label='无法确定',source='图像证据不足')


def detect(slide):
    if getattr(slide,'staged',None):
        return detect(slide.staged.reader)
    raster=getattr(slide,'raster',None)
    # A single-level TIFF may have switched to Raster and closed its OpenSlide handle.
    reader=None if raster is not None else getattr(slide,'native',None) or getattr(slide,'reader',None)
    hint=metadata(getattr(reader,'properties',{}),[getattr(slide,'desc','')])
    if not hint:
        hint=getattr(slide,'stain_hint',None) or getattr(raster,'stain_hint',None) or getattr(getattr(slide,'fluorescence',None),'stain_hint',None)
    if hint:return hint
    if getattr(slide,'channels',0) or getattr(slide,'fluorescence',None):
        return dict(label='无法确定',source='多通道图像')
    if getattr(slide,'flat',False) and getattr(slide,'overview_revision',0)<5:
        return dict(label='无法确定',source='仅有抽样预览')
    z=min(8,slide.maxlevel if hasattr(slide,'maxlevel') else slide.max_level)
    return infer(slide.read(z,0,0,'rgb'))
