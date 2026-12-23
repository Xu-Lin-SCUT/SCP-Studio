"""Isolate the native file dialog from HTTP threads."""
import sys
import os
import tkinter as tk
from tkinter import filedialog
from scp.remote import BROWSE_EXT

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
elif kind == 'python':
    from tkinter import messagebox
    path=filedialog.askopenfilename(parent=root,title='选择可信 Python 环境',filetypes=[('Python','python*.exe'),('所有文件','*')])
    if path and not messagebox.askyesno('运行本机环境','将运行所选解释器并加载 NumPy 和 ONNX Runtime。仅选择可信环境。继续？',parent=root):path=''
elif kind == 'heat':
    from scp.heatfiles import EXT as HEAT_EXT
    path=filedialog.askopenfilename(parent=root,**opts,title='打开数值热图',filetypes=[('热图',' '.join('*'+e for e in HEAT_EXT))])
elif kind in ('folder','resultFolder'):
    path = filedialog.askdirectory(parent=root, **opts, title='选择切片目录' if kind=='folder' else '选择结果目录')
else:
    filetypes = [('可信的实验室结果', '*.pkl *.pickle')] if kind == 'results' else [('切片、图片和数值热图',
                                                                    ' '.join('*'+e for e in sorted(BROWSE_EXT)))]
    path = filedialog.askopenfilename(parent=root, **opts, title='打开文件', filetypes=filetypes)
if path and kind in ('heat','file') and path.lower().endswith(('.pkl','.pickle','.pt','.pth')):
    from tkinter import messagebox
    if not messagebox.askyesno('确认文件来源','仅打开可信来源的数值数据。继续读取？',parent=root):path=''
root.destroy()
sys.stdout.buffer.write(path.encode('utf8'))
