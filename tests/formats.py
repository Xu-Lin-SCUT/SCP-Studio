import json,sys,hashlib,tempfile,subprocess,zipfile,os
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from scp.slides import Store,EXT
from PIL import Image
from io import BytesIO
def probe(f):
    s=Store()
    key=s.add(f)
    im=s.get(key)
    for z in {min(9,im.max_level),im.max_level}:
        for x,y in {(0,0),(im.w//1024,im.h//1024),((im.w-1)//512,(im.h-1)//512)} if z==im.max_level else {(0,0)}:
            Image.open(BytesIO(s.tile(key,z,x,y,'rgb'))).load()
    return [im.vendor,im.w,im.h,im.levels]
if __name__=='__main__':
    d=json.loads((root/'.local/index.json').read_bytes())
    for k in sys.argv[1:]:
        try:
            with tempfile.TemporaryDirectory(dir=root/'.local',ignore_cleanup_errors=True) as tmp:
                p=Path(tmp)/Path(k).name
                subprocess.run(['curl.exe','-fsSL','--max-time','90','-o',str(p),'https://openslide.cs.cmu.edu/download/openslide-testdata/'+k],check=True)
                with p.open('rb') as f:
                    if hashlib.file_digest(f,'sha256').hexdigest()!=d[k]['sha256']: raise ValueError('checksum')
                if p.suffix=='.zip':
                    with zipfile.ZipFile(p) as z:
                        if sum(i.file_size for i in z.infolist())>800000000: raise ValueError('too large')
                        z.extractall(tmp)
                    files=[i for i in Path(tmp).rglob('*') if i.suffix.lower() in EXT]
                    p=max(files,key=lambda i:i.stat().st_size)
                result=[p.suffix,probe(p)]
        except Exception as e:
            result=str(e)
        line=json.dumps([k,result],ensure_ascii=True)
        print(line,flush=True)
        with (root/'tests/format-results.jsonl').open('a') as f: print(line,file=f)
