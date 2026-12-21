"""Isolate the native file dialog from HTTP threads."""
import sys
import os
import tkinter as tk
from tkinter import filedialog
from scp.slides import EXT

root = tk.Tk()
root.withdraw()
root.attributes('-topmost', True)
kind = sys.argv[1]
position = 3 if kind=='save' else 2
initial = sys.argv[position] if len(sys.argv)>position else ''
opts = {'initialdir': initial} if initial and os.path.isdir(initial) else {}
if kind == 'save':
    from pathlib import Path
    name=sys.argv[2]
    suffix=Path(name).suffix
    path=filedialog.asksaveasfilename(parent=root,**opts,title='导出到本机',initialfile=name,
                                      defaultextension=suffix,filetypes=[(suffix,'*'+suffix)])
elif kind in ('folder','resultFolder'):
    path = filedialog.askdirectory(parent=root, **opts, title='选择切片目录' if kind=='folder' else '选择结果目录')
else:
    filetypes = [('可信的实验室结果', '*.pkl *.pickle')] if kind == 'results' else [('切片与图片',
                                                                    ' '.join('*'+e for e in sorted(EXT)))]
    path = filedialog.askopenfilename(parent=root, **opts, title='打开文件', filetypes=filetypes)
root.destroy()
sys.stdout.buffer.write(path.encode('utf8'))
