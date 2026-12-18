import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
import io
import json
import pickle
import numpy as np
from PIL import Image
import tifffile
from scp.slides import Store
from scp import data


class Core(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        db = data.DB
        self.addCleanup(setattr, data, 'DB', db)
        data.DB = self.temp/'tmp.db'
        self.store = Store()

    def test_optimistic_save(self):
        self.assertEqual(data.draft('s')['rev'], 0)
        update = {'rev': 0, 'doc': {'type': '基质区域'}}
        self.assertEqual(data.draft('s', update)['rev'], 1)
        with self.assertRaises(ValueError):
            data.draft('s', update)
        self.assertEqual(data.draft('s')['doc'], update['doc'])

    def test_register(self):
        left = np.array([[0, 0], [100, 0], [0, 100], [120, 200], [6000, 7000]])
        right = left*2+[20, 50]
        out = data.register({'left': left, 'right': right})
        self.assertLess(out['error'], 1e-8)
        m = np.load(io.BytesIO(data.matrix_file(out)), allow_pickle=False)
        np.testing.assert_allclose(m, [[2, 0, 20], [0, 2, 50], [0, 0, 1]], atol=1e-8)
        np.testing.assert_allclose(m@out['inverse'], np.eye(3), atol=1e-8)
        for points in [left[:3], np.ones((6, 2))]:
            with self.assertRaises(ValueError):
                data.register({'left': points, 'right': points})

    def test_svs_colors_cache(self):
        key = self.store.add(data.ROOT/'slides'/'CMU-1-Small-Region.svs')
        s = self.store.get(key)
        self.assertEqual(s.info()['width'], 2220)
        self.assertEqual(s.mpp, [.499, .499])
        for mode in ('rgb', 'h', 'dab', 'norm'):
            buf = self.store.tile(key, 10, 0, 0, mode)
            self.assertEqual(Image.open(io.BytesIO(buf)).size, (512, 512))
            self.assertEqual(self.store.tile(key, 10, 0, 0, mode), buf)
        self.assertEqual(self.store.hits, 4)
        with self.assertRaises(ValueError):
            self.store.tile(key, 10, 999, 0, 'rgb')

    def test_fluorescence(self):
        path = self.temp/'test.qptiff'
        with tifffile.TiffWriter(path) as t:
            for n in [1024, 512]:
                for v in [200, 40]:
                    t.write(np.full((n, n), v, np.uint8), tile=(
                        256, 256), compression='deflate', metadata=None)
        s = self.store.get(self.store.add(path))
        self.assertEqual(s.channels, 2)
        self.assertEqual(s.levels, 2)
        self.assertEqual(s.read(10, 1, 1, '1,0').getpixel((2, 2)), (30, 70, 200))
        self.assertEqual(s.read(9, 0, 0, '0,1').getpixel((2, 2)), (2, 40, 8))

    def test_results_roundtrip(self):
        raw = {'properties': {'nucleus_info': {'细胞': {'type': 1, 'color': [0, 10, 255]}}},
               'nucleus_info': {'center': [[1, 2]], 'type': [1], 'contour': [[[0, 0], [1, 0], [1, 1]]]}}
        result = data.LegacyResults(io.BytesIO(data.nuclei_file(raw))).load()
        self.assertEqual(json.loads(json.dumps(result, default=data.jsonable)), raw)
        with self.assertRaises(ValueError):
            data.LegacyResults(io.BytesIO(pickle.dumps(Path))).load()

    def test_big(self):
        path = data.ROOT/'slides'/'Benchmark-38k.tif'
        if not path.exists():
            self.skipTest('Run tests/make_large.py first')
        self.assertGreater(path.stat().st_size, 5*1024**3)
        s = self.store.get(self.store.add(path))
        self.assertEqual(s.levels, 7)
        for z in range(10, 17):
            n = (38912//(2**(16-z))-1)//512
            self.assertEqual(s.read(z, n, n, 'rgb').getpixel((12, 20)), ((16-z)*20, n, n))
        for j, i in [(0, 0), (0, 75), (75, 0), (37, 37), (75, 75)]:
            self.assertEqual(s.read(16, i, j, 'rgb').getpixel((12, 20)), (0, j, i))
