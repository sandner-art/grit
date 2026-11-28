# SPDX-License-Identifier: GPL-3.0-or-later
"""Make an image tileable: offset by half and crossfade a border band (numpy, per axis)."""

import bpy
import numpy as np


def looks_like_normal_map(a):
    """Tangent-space normal map: unit-length vectors when decoded, pointing mostly up (+Z)."""
    v = a[..., :3].astype(np.float32) * 2.0 - 1.0
    ln = np.linalg.norm(v, axis=-1)
    return bool(abs(float(ln.mean()) - 1.0) < 0.08 and float(ln.std()) < 0.1 and float(v[..., 2].mean()) > 0.5)


def renormalize(a):
    """Decode RGB to vectors, normalise, encode again. A crossfade of two normals is shorter than 1, which
    flattens the relief inside the blend band."""
    out = a.astype(np.float32, copy=True)
    v = out[..., :3] * 2.0 - 1.0
    ln = np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-6)
    out[..., :3] = (v / ln) * 0.5 + 0.5
    return out


def make_seamless_array(a, blend=0.15, normal_map=None):
    """normal_map: True / False, or None to detect it from the pixel data."""
    if normal_map is None:
        normal_map = a.shape[-1] >= 3 and looks_like_normal_map(a)
    out = _crossfade(a, blend)
    return renormalize(out) if normal_map else out


def _crossfade(a, blend):
    out = a.astype(np.float32, copy=True)
    for axis in (1, 0):
        n = out.shape[axis]
        rolled = np.roll(out, n // 2, axis=axis)
        idx = np.arange(n, dtype=np.float32)
        dist = np.minimum(idx, n - 1 - idx) / (n / 2.0)
        w = np.clip(dist / max(blend, 1e-4), 0.0, 1.0)
        w = w * w * (3.0 - 2.0 * w)
        shape = [1] * out.ndim
        shape[axis] = n
        out = out * w.reshape(shape) + rolled * (1.0 - w.reshape(shape))
    return out


def seam_ratio(a):
    inner = np.abs(a[:, 1:, :3] - a[:, :-1, :3]).mean()
    seam = np.abs(a[:, 0, :3] - a[:, -1, :3]).mean()
    return float(seam / max(inner, 1e-8))


def make_seamless_image(img, blend=0.15, new_image=True):
    w, h = img.size
    if w == 0 or h == 0:
        raise RuntimeError(f"Image '{img.name}' has no pixel data (missing file?)")
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    a = px.reshape(h, w, 4)
    before = (seam_ratio(a), seam_ratio(a.transpose(1, 0, 2)))
    o = make_seamless_array(a, blend)
    after = (seam_ratio(o), seam_ratio(o.transpose(1, 0, 2)))
    if new_image:
        res = bpy.data.images.new(img.name + "_seamless", w, h, alpha=True, float_buffer=img.is_float)
        res.colorspace_settings.name = img.colorspace_settings.name
    else:
        res = img
    res.pixels.foreach_set(o.ravel())
    res.update()
    if new_image:
        res.pack()
    return res, before, after
