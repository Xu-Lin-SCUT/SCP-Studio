"""Portable macOS/Linux launcher. Keep the Tk event loop on the main thread."""
import os
import sys
import subprocess
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path
from concurrent.futures import Future

import server
import scp.data
from scp.remote import Remote, external_environment
from scp.slides import EXT


def main():
    os.umask(0o077)
    mac = sys.platform == 'darwin'
    home = Path.home()
    data = (home/'Library/Application Support' if mac else home/'.local/share')/'SCP Studio'
    cache = (home/'Library/Caches' if mac else home/'.cache')/'SCP Studio'
    data.mkdir(parents=True, exist_ok=True)
    # macOS bundles link data directories from Frameworks into Resources.
    server.WEB = server.WEB.resolve(strict=True)
    server.folder = server.folder.resolve(strict=True)
    server.ROOT = server.folder.parent
    scp.data.DB = data/'workspace.sqlite3'
    Remote.cache_dir = cache/'overviews'
    window = tk.Tk()
    window.title('SCP Studio')
    window.resizable(False, False)
    work = queue.Queue()
    http = server.Server(('127.0.0.1', 0), server.Handler)
    url = f'http://127.0.0.1:{http.server_port}/'

    def browse(kind,name=None):
        result = Future()
        work.put((kind, result, name))
        return result.result(timeout=600)

    def pump():
        try:
            kind, result, name = work.get_nowait()
        except queue.Empty:
            window.after(100, pump)
            return
        try:
            window.lift()
            window.attributes("-topmost",True)
            scope='localExport' if name else 'localHeat' if kind=='heat' else 'localResults' if kind in ('results','resultFolder') else 'localSlides'
            initial=server.picker_dir(scope)
            opts={'initialdir':initial} if initial and os.path.isdir(initial) else {}
            if kind=='save':
                choice=filedialog.asksaveasfilename(parent=window,initialfile=name,
                    defaultextension=Path(name).suffix,title='导出到本机',**opts)
            elif kind=='python':
                choice=filedialog.askopenfilename(parent=window,title='选择可信环境中的 Python 解释器')
                if choice and not messagebox.askyesno('运行本机环境','将运行所选解释器及其依赖。仅选择可信环境。继续吗？',parent=window):choice=''
            elif kind in ('folder','resultFolder'):
                choice = filedialog.askdirectory(parent=window, title='选择目录',**opts)
            else:
                exts=server.heat.EXT if kind=='heat' else server.BROWSE_EXT
                types = [('PKL', ('*.pkl','*.pickle','*.PKL','*.PICKLE')),('All','*')] if kind=='results' else [
                    ('Heatmaps' if kind=='heat' else 'Slides and heatmaps',tuple('*'+case for ext in sorted(exts) for case in (ext,ext.upper()))), ('All', '*')]
                choice = filedialog.askopenfilename(parent=window, title='选择文件', filetypes=types,**opts)
            if kind in ('heat','file') and choice and Path(choice).suffix.lower() in ('.pkl','.pickle','.pt','.pth'):
                if not messagebox.askyesno('确认文件来源','仅打开可信来源的数值数据。继续读取？',parent=window):choice=''
            result.set_result(choice or '')
        except Exception as e:
            result.set_exception(e)
        window.attributes("-topmost",False)
        window.after(100, pump)

    def launch():
        try:
            subprocess.Popen(['/usr/bin/open' if mac else 'xdg-open',url],
                             env=external_environment(),start_new_session=True)
        except OSError:
            messagebox.showinfo('SCP Studio', '请用浏览器打开下方本机地址。')

    def stop():
        if messagebox.askokcancel('退出 SCP Studio', '请先保存标注并导出细胞核结果。确定停止本机阅片服务？'):
            window.destroy()

    server.browse = browse
    server.save_dialog = lambda name: browse('save',name)
    tk.Label(window,text='SCP Studio',font=('Helvetica',20,'bold'),fg='#007e72').pack(pady=(20,8))
    tk.Label(window,text='阅片时请保留此窗口。关闭网页后可在这里重新打开。').pack(padx=28)
    entry = tk.Entry(window,width=34,justify='center')
    entry.insert(0,url)
    entry.configure(state='readonly')
    entry.pack(pady=12)
    tk.Button(window,text='打开阅片窗口',command=launch).pack(pady=(0,18))
    window.protocol('WM_DELETE_WINDOW',stop)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    window.after(100,pump)
    if '--integration-test' in sys.argv:
        from scp.compute import bundle
        assert len(bundle())>4000000
        Path(os.environ['SCP_TEST_URL_FILE']).write_text(url)
    else:
        window.after(200,launch)
    try:
        window.mainloop()
    finally:
        http.shutdown()
        http.server_close()
        for host in list(server.login.sessions):server.login.logout(host)
        for conn in list(server.connections.values()):
            conn.close()


if __name__=='__main__':
    main()
