"""Pictures as numpy arrays inside Blender (no OpenCV or Pillow): load, save, object mask, drawing, triangle fill.

Rows run top-down and pixel values are 0-1 as stored in the file (no colour management)."""
import os

import bpy
import numpy as np


def load(path):
    """RGBA float array, shape (height, width, 4)."""
    img = bpy.data.images.load(os.path.abspath(os.path.expanduser(path)), check_existing=False)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.alpha_mode = "CHANNEL_PACKED"
        w, h = img.size
        if not w:
            raise ValueError(f"cannot read picture: {path}")
        px = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        return px.reshape(h, w, 4)[::-1].copy()
    finally:
        bpy.data.images.remove(img)


def save(path, arr):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    h, w = arr.shape[:2]
    out = np.ones((h, w, 4), dtype=np.float32)
    out[..., :arr.shape[2]] = np.clip(arr, 0, 1)
    img = bpy.data.images.new("U3D_tmp", w, h, alpha=True)
    try:
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(out[::-1].ravel())
        img.filepath_raw, img.file_format = path, "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    return path


def object_mask(arr, threshold=0.06):
    """(mask, problem). Uses transparency when there is any, otherwise the difference from the border colour."""
    if arr.shape[2] == 4 and (arr[..., 3] < 0.5).mean() > 0.01:
        return arr[..., 3] >= 0.5, None
    rgb = arr[..., :3]
    border = np.concatenate([rgb[:3].reshape(-1, 3), rgb[-3:].reshape(-1, 3), rgb[:, :3].reshape(-1, 3), rgb[:, -3:].reshape(-1, 3)])
    bg = np.median(border, 0)
    uneven = float((np.abs(border - bg).max(1) > threshold).mean())
    mask = np.abs(rgb - bg).max(2) > threshold
    if uneven > 0.05:
        return mask, f"background is not uniform ({uneven:.0%} of the border differs): give a mask picture or a cut-out"
    return mask, None


def fill_triangles(px, tris, shape):
    """Boolean picture of the triangles' silhouette. px: (n, 2) pixel positions; a pixel counts when its centre is
    covered."""
    h, w = shape
    out = np.zeros((h, w), dtype=bool)
    t = px[tris]
    lo = np.maximum(np.ceil(t.min(1) - .5).astype(int), 0)
    hi = np.minimum(np.floor(t.max(1) - .5).astype(int), (w - 1, h - 1))
    e1, e2 = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    area = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    for i in np.nonzero((hi >= lo).all(1) & (np.abs(area) > 1e-12))[0]:
        x, y = np.arange(lo[i, 0], hi[i, 0] + 1) + .5 - t[i, 0, 0], (np.arange(lo[i, 1], hi[i, 1] + 1) + .5 - t[i, 0, 1])[:, None]
        u = (x * e2[i, 1] - y * e2[i, 0]) / area[i]
        v = (y * e1[i, 0] - x * e1[i, 1]) / area[i]
        out[lo[i, 1]:hi[i, 1] + 1, lo[i, 0]:hi[i, 0] + 1] |= (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9)
    return out


def draw_line(arr, p, q, color, width=1):
    n = int(max(abs(q[0] - p[0]), abs(q[1] - p[1]), 1) * 2)
    t = np.linspace(0, 1, n)
    x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
    for dx in range(width):
        for dy in range(width):
            xi, yi = (x + dx - (width - 1) / 2).astype(int), (y + dy - (width - 1) / 2).astype(int)
            k = (xi >= 0) & (yi >= 0) & (xi < arr.shape[1]) & (yi < arr.shape[0])
            arr[yi[k], xi[k], :3] = color


def outline(mask):
    """Pixels of the mask next to a pixel outside it."""
    m = np.pad(mask, 1)
    inner = m[1:-1, 1:-1] & m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:]
    return mask & ~inner
