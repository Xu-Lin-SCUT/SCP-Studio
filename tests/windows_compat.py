"""Windows-only integration check. Only the final system browser handoff is stubbed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
http = build_opener(ProxyHandler({}))


def check():
    (ROOT/'.local').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="中文 路径 ", dir=ROOT/'.local') as temp:
        base = Path(temp)
        app = base/'SCP-Web'
        desktop = app/'desktop'
        desktop.mkdir(parents=True)
        for name in ['runtime', 'scp', 'web']:
            shutil.copytree(ROOT/name, app/name, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copy2(ROOT/'server.py', app)
        sample = base/'测试 文件.svs'
        shutil.copy2(ROOT/'slides'/'CMU-1-Small-Region.svs', sample)
        source = base/'src'
        source.mkdir()
        for pattern in ['*.cs', '*.cmd', '*.ico', '*.dll']:
            for file in (ROOT/'desktop').glob(pattern):
                shutil.copy2(file, source)
        studio = source/'Studio.cs'
        code = studio.read_text(encoding='utf8')
        handoff = 'Process.Start(new ProcessStartInfo(url) { UseShellExecute=true });'
        assert handoff in code
        studio.write_text(code.replace(handoff, '''
            File.WriteAllText(Path.Combine(root,"url.txt"),url);
            var timer=new Timer { Interval=100 };
            timer.Tick+=(s,e)=>{ if(File.Exists(Path.Combine(root,"done"))) {
                timer.Stop(); external=false; Close();
            }};
            timer.Start();
        '''), encoding='utf8')
        subprocess.run(['cmd','/d','/c','build.cmd', desktop], cwd=source, check=True)
        launcher = base/'SCP Studio.exe'
        shutil.move(desktop/launcher.name, launcher)
        env = dict(os.environ, PYTHONHOME='X:/missing', PYTHONPATH='X:/incorrect',
                   WEBVIEW2_BROWSER_EXECUTABLE_FOLDER=str(base/'missing'))
        for mode in ['missing DLLs', 'invalid WebView2 runtime path']:
            if mode.startswith('invalid'):
                for file in source.glob('*.dll'):
                    shutil.copy2(file, desktop)
            subprocess.run([launcher, sample.name], cwd=base, env=env, check=True, timeout=10)
            try:
                for _ in range(300):
                    if (app/'url.txt').exists() and (app/'url.txt').stat().st_size:
                        break
                    time.sleep(.1)
                url = (app/'url.txt').read_text().strip()
                def get(route):
                    with http.open(url+route, timeout=8) as response:
                        return json.load(response)
                assert get('api/health')['service']=='SCP Studio'
                key = get('api/library')['startup']
                assert Path(get('api/slide/'+key)['path']) == sample
                print('PASS', mode, flush=True)
            finally:
                (app/'done').touch()
            for _ in range(100):
                time.sleep(.1)
                try:
                    get('api/health')
                except OSError:
                    break
            else:
                raise AssertionError("service still running")
            (app/'done').unlink()
            (app/'url.txt').unlink()


if __name__ == '__main__':
    check()
