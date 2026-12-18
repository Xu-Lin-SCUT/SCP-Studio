"""Build a clean Windows archive without user data or development caches."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
target = root/'SCP-Studio-Windows-x64.zip'
patterns = [
    'README.md','docs/*.md','docs/*.jpg','desktop/Launcher.cs','runtime/**/*','web/*','scp/*.py',
    'desktop/Studio.cs','desktop/*.cmd','desktop/studio.ico','desktop/*.py',
    'desktop/LICENSE.txt','desktop/NOTICE.txt','desktop/SCP-Studio.exe',
    'desktop/Microsoft.Web.WebView2.Core.dll','desktop/Microsoft.Web.WebView2.WinForms.dll',
    'desktop/WebView2Loader.dll','Web.cmd','requirements.txt','server.py','picker.py',
    'slides/CMU-1-Small-Region.svs','tests/*.py','tests/format-results.jsonl','tests/*.cjs','tests/real.ps1',
    'tests/real-*.json','tests/real-*.png','tests/before/*.json','tests/ui-*.json',
    'tests/legacy*.json','tests/legacy.png','tests/roundtrip.json','tests/high.jpg',
    'tests/desktop[123].json','tests/web[123].json','tests/workspace.png','tests/pair.png',
    'tests/generate.log','icons.cjs','package*.json','.gitignore',
]
with ZipFile(target,'w',compression=ZIP_DEFLATED,compresslevel=3) as bundle:
    for pattern in patterns:
        for f in root.glob(pattern):
            rel=f.relative_to(root)
            if f.is_file() and '__pycache__' not in rel.parts and f.suffix!='.pyc':
                bundle.write(f,'SCP-Studio/'+rel.as_posix())
with ZipFile(target) as bundle:
    assert bundle.testzip() is None
    files=bundle.namelist()
    assert len(files)==len(set(files))
    for name in ('desktop/SCP-Studio.exe','runtime/python.exe','server.py','web/app.js','Web.cmd'):
        assert 'SCP-Studio/'+name in files
    print(target,len(files),target.stat().st_size)


