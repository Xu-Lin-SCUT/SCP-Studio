"""Tile-local color separation. Fit one normalization basis per slide to avoid seams."""
import numpy as np
from PIL import Image

HED = np.array([[.65, .70, .29], [.07, .99, .11], [.27, .57, .78]], dtype=np.float32)
INV = np.linalg.inv(HED)
BASIS = np.array([[.5626, .7201, .4062], [.2159, .8012, .5581]], dtype=np.float32)
LOG = -np.log(np.maximum(np.arange(256, dtype=np.float32)/255, 1e-6))


def profile(image):
    od = LOG[np.asarray(image.convert('RGB')).reshape(-1, 3)]
    od = od[(od > .15).all(axis=1)]
    if len(od) < 40:
        return np.linalg.pinv(BASIS)
    _, axes = np.linalg.eigh(np.cov(od.T))
    axes = axes[:, 1:]
    projected = od @ axes
    angles = np.percentile(np.arctan2(projected[:, 1], projected[:, 0]), [1, 99])
    stains = np.stack([np.cos(angles), np.sin(angles)], axis=1) @ axes.T
    stains = stains[np.argsort(-stains[:, 0])]
    if np.linalg.cond(stains) > 100:
        return np.linalg.pinv(BASIS)
    inverse = np.linalg.pinv(stains)
    high = np.percentile(od @ inverse, 99, axis=0)
    if np.min(high) < .001:
        return np.linalg.pinv(BASIS)
    return (inverse * ([1.9705, 1.0308]/high)).astype('float32')


def transform(image, mode, basis):
    if mode == 'rgb':
        return image
    od = LOG[np.asarray(image.convert('RGB'))]
    if mode == 'norm':
        out = (od @ basis) @ BASIS
    else:
        i = {'h': 0, 'e': 1, 'dab': 2}[mode]
        out = np.maximum(0, od @ INV[:, i:i+1])*HED[i]
    return Image.fromarray((255*np.exp(-np.maximum(0, out))).astype('uint8'))
