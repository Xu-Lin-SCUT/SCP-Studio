"""Suggest companions from one slide directory. Names alone never authorize an import."""
from pathlib import PurePosixPath

GENERIC = {
    'hover.json','nuclei.json','instances.json','annotations.json','annotation.json',
    'marks.json','nuclei.geojson','annotations.geojson','masks.npy','mask.png',
    'instances.png','nuclei.pkl','regions.pkl','nuclei.csv','labels.mat','labels.xml',
}
SUFFIXES = ('_annotation','_annotations','_marks','.marks','_nucleus','_nuclei',
            '_regions','_hover','_coco','_geo','_mat','_xml','_csv','_scp','_pkl',
            '_pan','_mask','_masks','_labels','.labels','-mask','-labels')


def is_mask(name):
    return name.casefold().endswith(('_mask.png','_masks.png','.labels.png','-mask.png')) or name.casefold() in ('instances.png','mask.png','masks.png')


def match(image, name, extensions):
    if not name or '/' in name or '\\' in name or ':' in name or name.startswith('.'):
        return None
    path=PurePosixPath(name)
    ext=path.suffix.lower()
    if ext not in extensions or name.casefold()==image.casefold():
        return None
    title=PurePosixPath(image).stem.casefold()
    base=path.stem.casefold()
    if base in (title,image.casefold()):
        # A slide and its ordinary PNG preview can share a stem.
        return 2 if ext=='.png' else 0
    if base.startswith(title) and base[len(title):] in SUFFIXES:
        return 1
    if name.casefold() in GENERIC:
        return 2
    return None


def candidates(image, names, extensions):
    results=[]
    for name in names:
        rank=match(image,name,extensions)
        if rank is not None:
            results.append(dict(name=name,rank=rank))
    return sorted(results,key=lambda item:(item['rank'],item['name'].casefold()))
