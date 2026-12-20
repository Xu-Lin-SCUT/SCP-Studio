"""Explicit, bounded fallback for codecs that require local filesystem paths."""
import shutil
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from .slides import Store


class NeedsCopy(ValueError):
    def __init__(self, size, count):
        super().__init__('此格式需要本机解码，临时读取 %d 个文件（%.1f MiB）？可能包含同目录配套文件，请仅在可信且允许复制的专用切片目录使用。'
                         % (count,size/1048576))
        self.size=size


def plan(src):
    path = PurePosixPath(src.path)
    suffix = path.suffix.lower()
    files = [(path,src.key)]

    def add(directory, allowed, recursive=False, depth=0):
        if depth>4:
            raise ValueError('配套目录层级过深')
        for name,folder in src.conn.call('companions',str(directory)):
            item=directory/name
            if not safe(name):
                continue
            if folder:
                if recursive: add(item,allowed,True,depth+1)
            elif item!=path and item.suffix.lower() in allowed:
                if len(files)>=512: raise ValueError('配套文件过多，请使用服务器 OpenSlide')
                files.append((item,src.conn.call('stat',str(item))))

    if suffix=='.mrxs':
        add(path.with_suffix(''),{'.ini','.dat','.bin','.idx','.jpg','.jpeg','.png'},True)
    elif suffix in ('.vms','.vmu'):
        add(path.parent,{'.jpg','.jpeg','.optimisation','.opt','.ngr','.vmu','.map'})
    elif suffix=='.dcm':
        add(path.parent,{'.dcm'})
    return files


def safe(name):
    return (name not in ('','.','..') and not any(ch in name for ch in '/\\:')
            and not PureWindowsPath(name).is_reserved() and name==name.rstrip(' .'))


class Staged:
    def __init__(self,src,allowed):
        files=plan(src)
        size=sum(key[0] for _,key in files)
        if allowed!=size:
            raise NeedsCopy(size,len(files))
        if size+(1<<30)>shutil.disk_usage(tempfile.gettempdir()).free:
            raise ValueError('临时目录空间不足，请使用服务器解码')
        self.temp=tempfile.TemporaryDirectory(prefix='scp-read-',ignore_cleanup_errors=True)
        root=Path(self.temp.name)
        path=PurePosixPath(src.path)
        try:
            for item,key in files:
                relative=item.relative_to(path.parent)
                if not all(safe(part) for part in relative.parts):
                    raise ValueError('配套文件名不兼容')
                dest=root.joinpath(*relative.parts)
                dest.parent.mkdir(parents=True,exist_ok=True)
                with dest.open('xb') as file:
                    for offset in range(0,key[0],4<<20):
                        n=min(4<<20,key[0]-offset)
                        buf=src.conn.call('read',str(item),key=key,offset=offset,size=n)
                        if len(buf)!=n: raise ValueError('远程数据不完整')
                        file.write(buf)
            store=Store()
            self.reader=store.get(store.add(root/path.name))
        except Exception:
            self.temp.cleanup()
            raise

    def __del__(self):
        reader=getattr(getattr(self,'reader',None),'reader',None)
        if reader is not None: reader.close()
        if hasattr(self,'temp'): self.temp.cleanup()
