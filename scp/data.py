"""Versioned drafts, registration and legacy result interchange."""
import io
from contextlib import closing
import json
import pickle
import sqlite3
import numpy as np
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT/'workspace.sqlite3'


def recent(path=None):
    with closing(sqlite3.connect(DB, timeout=8)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS recent (path TEXT UNIQUE)')
        if path is not None:
            con.execute('INSERT OR REPLACE INTO recent(path) VALUES(?)', (str(path),))
            con.execute(
                'DELETE FROM recent WHERE rowid NOT IN (SELECT rowid FROM recent ORDER BY rowid DESC LIMIT 12)')
        return [p for p, in con.execute('SELECT path FROM recent ORDER BY rowid DESC')]


def preferences(update=None):
    with closing(sqlite3.connect(DB, timeout=8)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, body TEXT)')
        if update:
            for k in ('fixed', 'tasks', 'cats', 'sshLast'):
                if k in update:
                    con.execute('INSERT OR REPLACE INTO preferences VALUES (?,?)',
                                (k, json.dumps(update[k], allow_nan=False)))
        return {k: json.loads(v) for k, v in con.execute('SELECT name,body FROM preferences')}


def draft(key, update=None):
    with closing(sqlite3.connect(DB, timeout=8)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, rev INTEGER, body TEXT)')
        if update is not None:
            con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT rev,body FROM drafts WHERE id=?', (key,)).fetchone()
        rev, body = row or (0, 'null')
        if update is not None:
            if rev != update['rev']:
                raise ValueError('另一窗口已更新标注，请先 Ctrl+S 导出当前版本，再刷新')
            body = json.dumps(update['doc'], ensure_ascii=False, allow_nan=False)
            rev += 1
            con.execute('INSERT OR REPLACE INTO drafts VALUES(?,?,?)', (key, rev, body))
        return dict(rev=rev, doc=json.loads(body) if update is None else None)


def register(data):
    if 'left' in data:
        a, b = (np.asarray(data[k], float) for k in ('left', 'right'))
        if a.shape != b.shape or a.ndim != 2 or a.shape[1] != 2 or len(a) < 4:
            raise ValueError('两侧需要至少 4 对匹配点')
        x = np.column_stack((a, np.ones(len(a))))
        c, _, rank, _ = np.linalg.lstsq(x, b, rcond=None)
        if rank < 3:
            raise ValueError('匹配点不能全部共线')
        matrix = np.vstack([c.T, [0, 0, 1]])
        error = float(np.sqrt(np.mean(np.sum((x@c-b)**2, axis=1))))
    else:
        matrix = np.array(data['matrix'], float)
        error = None
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or not np.allclose(matrix[2], [0, 0, 1]) or abs(np.linalg.det(matrix)) < 1e-10:
        raise ValueError('需要可逆的 3 × 3 仿射矩阵')
    return dict(matrix=matrix.tolist(), inverse=np.linalg.inv(matrix).tolist(), error=error)


def matrix_file(data):
    buffer = io.BytesIO()
    np.save(buffer, np.array(register(data)['matrix']), allow_pickle=False)
    return buffer.getvalue()


class LegacyResults(pickle.Unpickler):
    """Only use with explicitly selected, trusted local or SSH files."""

    def find_class(self, module, name):
        key = (module.replace('numpy.core.', 'numpy._core.'), name)
        allowed = {
            ('numpy', 'dtype'): np.dtype, ('numpy', 'ndarray'): np.ndarray,
            ('numpy._core.multiarray', '_reconstruct'): np._core.multiarray._reconstruct,
            ('numpy._core.multiarray', 'scalar'): np._core.multiarray.scalar,
            ('numpy._core.numeric', '_frombuffer'): np._core.numeric._frombuffer,
        }
        if key not in allowed:
            raise ValueError(f'不支持结果对象 {module}.{name}')
        return allowed[key]


def jsonable(value):
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    raise ValueError('不支持该结果类型')


def nuclei_file(data):
    props = data['properties']['nucleus_info']
    info = data['nucleus_info']
    result = {k: np.asarray(info[k]) for k in ['center', 'type']}
    if info.get('prob') is not None:
        scores=np.asarray(info['prob'],dtype=float)
        if len(scores)!=len(result['type']) or not np.isfinite(scores).all():
            raise ValueError('细胞核分数与类别不匹配')
        result['prob']=scores
    if info.get('contour') is not None:
        result['contour'] = np.array([np.asarray(c) for c in info['contour']], dtype=object)
    for item in props.values():
        item['number'] = int((np.abs(result['type']) == item['type']).sum())
    return pickle.dumps(dict(properties=dict(nucleus_info=props), nucleus_info=result), protocol=4)


def annotation_pkl(data):
    """Convert manual outlines into one SCP results layer in level-zero pixels."""
    key = data['kind']
    if key not in ('contour_info','nucleus_info'):
        raise ValueError('请选择区域或细胞核')
    nuclei = key=='nucleus_info'
    props = {name:dict(type=i,color=color[:3],number=0)
             for i,(name,color) in enumerate(data['color_and_type'].items(),1)}
    contours,types,centers = [],[],[]
    for mark in data['annotation'].values():
        if mark.get('holes'):raise ValueError('PKL 不能保留孔洞，请用 GeoJSON')
        tool = mark['tool']
        if tool=='测量工具' or (nuclei and tool!='多边形'):
            continue
        points = np.asarray(mark['location'],dtype=float)
        if points.ndim!=2 or points.shape[1]!=2 or not np.isfinite(points).all():
            raise ValueError('轮廓坐标无效')
        if tool in ('矩形','固定矩形'):
            (x,y),(u,v)=points
            points=np.array([[x,y],[u,y],[u,v],[x,v]])
        elif tool!='多边形' or len(points)<3:
            raise ValueError('请选择闭合区域')
        if nuclei:
            # Area centroid, using local coordinates for numerical stability.
            local=points-points[0]
            nxt=np.roll(local,-1,axis=0)
            cross=local[:,0]*nxt[:,1]-local[:,1]*nxt[:,0]
            if abs(cross.sum())<1e-8:
                raise ValueError('细胞核轮廓面积为零，请检查多边形')
            centers.append(points[0]+cross@(local+nxt)/(3*cross.sum()))
        prop=props[mark['type']]
        prop['number']+=1
        types.append(prop['type'])
        contours.append(points)
    if not types:
        raise ValueError('没有可以导出的标注')
    outlines=np.empty(len(contours),dtype=object)
    outlines[:]=contours
    result=dict(type=np.asarray(types),contour=outlines)
    if nuclei:
        result['center']=np.asarray(centers)
    return pickle.dumps({'properties':{key:props},key:result},protocol=4)


def locations(scope, host=None, directory=None, sftp=False):
    """Local-only picker history, independent of slide drafts and slide history."""
    with closing(sqlite3.connect(DB, timeout=8)) as con, con:
        con.execute('CREATE TABLE IF NOT EXISTS locations (scope TEXT, host TEXT, directory TEXT, sftp INTEGER, PRIMARY KEY(scope,host))')
        if directory is not None:
            con.execute('INSERT OR REPLACE INTO locations VALUES (?,?,?,?)',
                        (scope, host or '', str(directory), int(sftp)))
        return [dict(host=h,path=d,sftpOnly=bool(s)) for h,d,s in con.execute(
            'SELECT host,directory,sftp FROM locations WHERE scope=? ORDER BY rowid DESC',(scope,))]
