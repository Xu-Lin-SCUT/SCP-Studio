"""Build a portable candidate using a runtime-only allowlist."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import os

root = Path(__file__).resolve().parents[1]
target = root/'SCP-Studio-Windows-x64-0.3.1-rc18.zip'
patterns = ['accelerators/directml/onnxruntime/__init__.py','accelerators/directml/onnxruntime/capi/*','accelerators/directml/onnxruntime/LICENSE','accelerators/directml/onnxruntime/ThirdPartyNotices.txt','accelerators/directml/onnxruntime/Privacy.md','runtime/**/*','models/versatile_he.onnx','models/*.txt','web/*.js','web/*.html','web/*.css','web/*.svg','web/*.ico',
            'web/*LICENSE.txt','scp/*.py','desktop/LICENSE.txt','desktop/NOTICE.txt',
            'desktop/SCP-Studio.exe','desktop/Microsoft.Web.WebView2.Core.dll',
            'desktop/Microsoft.Web.WebView2.WinForms.dll','desktop/WebView2Loader.dll',
            'compute/*.py','server.py','picker.py','Web.cmd','slides/CMU-1-Small-Region.svs']
for model in ('versatile_he',):
    if not (root/'models'/(model+'.onnx')).is_file():
        raise RuntimeError('Run desktop/build_models.py first')
temp = target.with_suffix('.partial')
with ZipFile(temp,'w',compression=ZIP_DEFLATED,compresslevel=3) as bundle:
    bundle.write(root/'desktop/SCP Studio.exe','SCP Studio/SCP Studio.exe')
    bundle.write(root/'docs/快速开始.html','SCP Studio/快速开始.html')
    bundle.write(root/'docs/服务器推理.md','SCP Studio/服务器推理.md')
    for pattern in patterns:
        for f in root.glob(pattern):
            rel=f.relative_to(root)
            if f.suffix=='.onnx' and rel.parts[0]!='models':continue
            if f.is_file() and '__pycache__' not in rel.parts and f.suffix!='.pyc' and f.name!='direct_url.json':
                bundle.write(f,'SCP Studio/SCP-Web/'+rel.as_posix())
with ZipFile(temp) as bundle:
    assert bundle.testzip() is None
    files=bundle.namelist()
    assert len(files)==len(set(files))
    assert [f for f in files if f.endswith('.onnx')]==['SCP Studio/SCP-Web/models/versatile_he.onnx']
    for name in ('desktop/SCP-Studio.exe','runtime/python.exe','scp/sftp.py','scp/native.py','scp/staging.py','server.py','web/app.js','Web.cmd'):
        assert 'SCP Studio/SCP-Web/'+name in files
    for name in files:
        assert not name.endswith(('.pem','.key','.sqlite3','.pfx','.env'))
        if name.endswith(('.js','.md','.html','.py','.json','.txt','.cmd')):
            data=bundle.read(name).lower()
            if name.endswith('/site-packages/cryptography/hazmat/primitives/serialization/ssh.py'):
                # Library delimiter declaration, not a stored key.
                data=data.replace(b'_sk_start = b"-----begin openssh private key-----"',b'',1)
            if any(v in data for v in (str(Path.home()).lower().encode(),Path.home().as_posix().lower().encode(),b'-----begin openssh private key')):
                raise ValueError(name)
os.replace(temp,target)
print(target,len(files),target.stat().st_size)
