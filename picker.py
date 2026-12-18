"""Isolate the native file dialog from HTTP threads."""
import sys
import tkinter as tk
from tkinter import filedialog
from scp.slides import EXT

root = tk.Tk()
root.withdraw()
root.attributes('-topmost', True)
kind = sys.argv[1]
if kind == 'folder':
    path = filedialog.askdirectory(parent=root, title='选择切片目录')
else:
    filetypes = [('可信的实验室结果', '*.pkl')] if kind == 'results' else [('切片与图片',
                                                                    ' '.join('*'+e for e in sorted(EXT)))]
    path = filedialog.askopenfilename(parent=root, title='打开文件', filetypes=filetypes)
root.destroy()
sys.stdout.buffer.write(path.encode('utf8'))
