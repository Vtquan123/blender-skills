"""Colour match — measure how far a render is from its reference image, patch by patch.

Splits the difference into one part shared by the whole picture (exposure and tint: fix the lights) and
what is left per material (fix the base colours). Guide: `.claude/skills/references/reference-measure.md`.
Numpy only, nothing to install.

Render through a camera that matches the reference first (camera_match.py): patches are compared at the
same place in both pictures. Pixels are measured in the REFERENCE, origin top-left, x right, y down.

args:
    reference   (str, required)  PNG / JPEG / ... reference image
    render      (str, required)  render of the same view, any resolution
    patches     (list)           [{"name", "ref": [x, y], "render": [x, y], "r": 6, "material": "MAT_X"}]
                                 `render` (also in reference pixels) only when the spot sits elsewhere;
                                 `r` half size of the square; `material` is needed for suggestions
    grid        ([nx, ny])       automatic patches instead of, or on top of, `patches`; busy ones are skipped
    max_std     (float, 0.06)    grid patches with a larger spread (display values 0-1) are skipped
    warn_de, fail_de (float, 5, 10)  CIEDE2000 limits per patch
    materials   (dict)           where a base colour lives when it is not a plain Principled value:
                                 {"MAT_X": {"node": "Mix", "input": "B"}}  (input: name or index)
    basis       (str, "residual")  suggest from what is left after the shared part, or "absolute"
    strength    (float, 1.0)     0-1, how much of the correction to take
    apply       (bool, False)    write the suggested colours into the materials
    board       (str)            write a picture: reference, render, swatches of every patch
    project_dir (str)            write reports/color-match.json

returns: overall PASS / WARN / FAIL (median patch and share of failing patches), summary,
global {exposure_stops, tint}, patches (worst first), materials {current, suggested, factor, applied}, notes.
The factors assume the Standard view transform; with AgX or Filmic they only point in the right direction.
"""
from __future__ import annotations

import importlib.util
import math
import os
import sys

import bpy
import numpy as np


def _load_common():
    f = globals().get("__file__")
    here = os.path.dirname(os.path.abspath(f)) if f else os.getcwd()
    path = os.path.join(here, "u3d_common.py")
    if os.path.exists(path):
        spec = importlib.util.spec_from_file_location("u3d_common", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["u3d_common"] = mod
        spec.loader.exec_module(mod)
        return mod
    if "u3d_common" in sys.modules:
        return sys.modules["u3d_common"]
    raise ImportError("u3d_common.py not found")


C = _load_common()

FLOOR = 0.002                 # linear values below this carry no usable colour ratio
CLIP = 0.985                  # display values above this are blown out
FACTOR_RANGE = (0.25, 4.0)    # one step never changes a base colour more than this
BASE_RANGE = (0.003, 0.95)    # physically sensible base colours


# ------------------------------------------------------------------ colour maths
def to_linear(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.04045, c / 12.92, ((np.maximum(c, 0) + 0.055) / 1.055) ** 2.4)


def to_display(c):
    c = np.clip(np.asarray(c, float), 0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def to_hex(display):
    return "#" + "".join(f"{int(round(float(v) * 255)):02x}" for v in np.clip(display, 0, 1))


def lab(linear):
    m = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    t = (m @ np.asarray(linear, float)) / np.array([0.95047, 1.0, 1.08883])
    f = np.where(t > (6 / 29) ** 3, np.cbrt(t), t / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def ciede2000(p, q):
    l1, a1, b1 = (float(v) for v in p)
    l2, a2, b2 = (float(v) for v in q)
    cm = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(cm ** 7 / (cm ** 7 + 25.0 ** 7)))
    a1, a2 = a1 * (1 + g), a2 * (1 + g)
    c1, c2 = math.hypot(a1, b1), math.hypot(a2, b2)
    h1 = math.degrees(math.atan2(b1, a1)) % 360 if c1 else 0.0
    h2 = math.degrees(math.atan2(b2, a2)) % 360 if c2 else 0.0
    dh = 0.0 if c1 * c2 == 0 else (h2 - h1 + 180) % 360 - 180
    if c1 * c2 and h2 - h1 == 180:
        dh = 180.0
    dl, dc = l2 - l1, c2 - c1
    dH = 2 * math.sqrt(c1 * c2) * math.sin(math.radians(dh / 2))
    lm, cm = (l1 + l2) / 2, (c1 + c2) / 2
    if c1 * c2 == 0:
        hm = h1 + h2
    elif abs(h1 - h2) <= 180:
        hm = (h1 + h2) / 2
    else:
        hm = (h1 + h2 + (360 if h1 + h2 < 360 else -360)) / 2
    r = math.radians
    t = (1 - 0.17 * math.cos(r(hm - 30)) + 0.24 * math.cos(r(2 * hm)) + 0.32 * math.cos(r(3 * hm + 6))
         - 0.20 * math.cos(r(4 * hm - 63)))
    sl = 1 + 0.015 * (lm - 50) ** 2 / math.sqrt(20 + (lm - 50) ** 2)
    sc, sh = 1 + 0.045 * cm, 1 + 0.015 * cm * t
    rt = (-2 * math.sqrt(cm ** 7 / (cm ** 7 + 25.0 ** 7))
          * math.sin(r(60 * math.exp(-(((hm - 275) / 25) ** 2)))))
    return math.sqrt(max(0.0, (dl / sl) ** 2 + (dc / sc) ** 2 + (dH / sh) ** 2 + rt * (dc / sc) * (dH / sh)))


# ------------------------------------------------------------------ images
def load_image(path, what):
    """Display values 0-1 as (h, w, 3), first row on top, exactly as stored in the file."""
    full = bpy.path.abspath(str(path or ""))
    if not os.path.isfile(full):
        raise ValueError(f"{what} not found: {path}")
    if os.path.splitext(full)[1].lower() in (".exr", ".hdr"):
        raise ValueError(f"{what}: use a display image (PNG, JPEG); {os.path.basename(full)} is scene-linear")
    im = bpy.data.images.load(full, check_existing=False)
    try:
        im.colorspace_settings.name = "Non-Color"
        im.alpha_mode = "CHANNEL_PACKED"
        w, h = im.size[:]
        if not w or not h:
            raise ValueError(f"{what} could not be read: {path}")
        buf = np.empty(w * h * im.channels, np.float32)
        im.pixels.foreach_get(buf)
        a = buf.reshape(h, w, im.channels)[::-1]
        return np.repeat(a[:, :, :1], 3, 2) if im.channels < 3 else a[:, :, :3].copy()
    finally:
        bpy.data.images.remove(im)


def _window(img, x, y, rx, ry):
    h, w = img.shape[:2]
    x0, x1 = int(round(x - rx)), int(round(x + rx)) + 1
    y0, y1 = int(round(y - ry)), int(round(y + ry)) + 1
    x0, y0 = max(0, min(x0, w - 1)), max(0, min(y0, h - 1))
    return img[y0:max(y1, y0 + 1), x0:max(x1, x0 + 1)].reshape(-1, 3)


def _save_board(path, ref, ren, rows, scale):
    """Reference | render with numbered squares, and a strip of swatch pairs (reference above render)."""
    h, w = ref.shape[:2]
    k = max(1, int(math.ceil(max(w, h) / 1200)))
    a = ref[::k, ::k].copy()
    bh, bw = a.shape[:2]
    yi = np.clip(((np.arange(bh) * k + 0.5) * scale[1]).astype(int), 0, ren.shape[0] - 1)
    xi = np.clip(((np.arange(bw) * k + 0.5) * scale[0]).astype(int), 0, ren.shape[1] - 1)
    b = ren[yi][:, xi].copy()
    colour = {"PASS": (0.1, 0.8, 0.2), "WARN": (1.0, 0.75, 0.0), "FAIL": (1.0, 0.1, 0.1), "N/A": (0.5, 0.5, 0.5)}
    for r in rows:
        for img, (x, y) in ((a, r["ref"]), (b, r["render"])):
            q = max(3, int(r["r"] / k))
            x, y = int(x / k), int(y / k)
            x0, x1, y0, y1 = max(0, x - q), min(bw - 1, x + q), max(0, y - q), min(bh - 1, y + q)
            if x0 < x1 and y0 < y1:
                img[y0, x0:x1 + 1] = img[y1, x0:x1 + 1] = img[y0:y1 + 1, x0] = img[y0:y1 + 1, x1] = colour[r["grade"]]
    W = bw * 2 + 8
    per = max(1, W // 44)
    lines = math.ceil(len(rows) / per)
    out = np.ones((bh + 8 + lines * 60, W, 3), np.float32)
    out[:bh, :bw], out[:bh, bw + 8:] = a, b
    for i, r in enumerate(rows):
        x, y = (i % per) * 44, bh + 8 + (i // per) * 60
        out[y:y + 24, x:x + 40], out[y + 24:y + 48, x:x + 40] = r["_ref"], r["_ren"]
        out[y + 49:y + 54, x:x + 40] = colour[r["grade"]]
    full = bpy.path.abspath(path)
    C.ensure_dir(os.path.dirname(full) or ".")
    im = bpy.data.images.new("_color_match_board", W, out.shape[0], alpha=False)
    try:
        im.colorspace_settings.name = "Non-Color"
        px = np.ones((out.shape[0], W, 4), np.float32)
        px[:, :, :3] = np.clip(out[::-1], 0, 1)
        im.pixels.foreach_set(px.ravel())
        im.filepath_raw, im.file_format = full, "PNG"
        im.save()
    finally:
        bpy.data.images.remove(im)
    return full


# ------------------------------------------------------------------ materials
def _base_socket(mat, where):
    """-> (socket, reason it cannot be used)"""
    if not mat.node_tree:
        return None, "material has no nodes"
    if where:
        node = mat.node_tree.nodes.get(str(where.get("node", "")))
        if node is None:
            return None, f"node not found: {where.get('node')}"
        key = where.get("input", "Base Color")
        if isinstance(key, int):
            sock = node.inputs[key] if 0 <= key < len(node.inputs) else None
        else:                                                      # Mix nodes repeat a name once per data type
            same = [s for s in node.inputs if s.name == key]
            sock = next((s for s in same if s.type == "RGBA"), None) or (same[0] if same else None)
        if sock is None or sock.type != "RGBA":
            return None, f"no colour input {key!r} on node {node.name}"
    else:
        node = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if node is None:
            return None, "no Principled BSDF: name the colour input in `materials`"
        sock = node.inputs["Base Color"]
    if sock.is_linked:
        return None, "the base colour is driven by other nodes: name the colour input in `materials`"
    return sock, ""


def _suggest(rows, gain, args, notes):
    basis = args.get("basis", "residual")
    strength = float(args.get("strength", 1.0))
    where = args.get("materials") or {}
    groups = {}
    for r in rows:
        if r.get("material"):
            groups.setdefault(r["material"], []).append(r)
    out = {}
    for name, rs in groups.items():
        use = [r for r in rs if r["usable"]]
        if not use:
            out[name] = {"error": "no usable patch (too dark or blown out)"}
            continue
        ratio = np.exp(np.median([np.log(r["_ratio"]) for r in use], 0))
        if basis == "residual":
            ratio = ratio / gain
        factor = np.clip(ratio ** strength, *FACTOR_RANGE)
        row = {"patches": len(use), "factor": [round(float(v), 3) for v in factor]}
        spread = float(np.ptp([np.log2(r["_ratio"]).mean() for r in use])) if len(use) > 1 else 0.0
        if spread > 0.6:
            row["warning"] = f"its patches disagree by {spread:.1f} stops: this is light or shadow, not base colour"
        mat = bpy.data.materials.get(name)
        if mat is None:
            row["error"] = "material not found"
        else:
            sock, why = _base_socket(mat, where.get(name))
            if sock is None:
                row["error"] = why
            else:
                old = np.array(sock.default_value[:3])
                new = np.clip(old * factor, *BASE_RANGE)
                row.update(current=to_hex(to_display(old)), suggested=to_hex(to_display(new)),
                           suggested_linear=[round(float(v), 5) for v in new], users=mat.users)
                if np.any(np.abs(new - old * factor) > 1e-6):
                    row["warning"] = "limited to a sensible base colour: change the light instead"
                if args.get("apply") and "warning" not in row:
                    sock.default_value = (*[float(v) for v in new], sock.default_value[3])
                    row["applied"] = True
        out[name] = row
    if args.get("apply"):
        held = [n for n, r in out.items() if not r.get("applied")]
        if held:
            notes.append("not applied (see `materials`): " + ", ".join(held))
    return out


# ------------------------------------------------------------------ run
def measure(args):
    ref, ren = load_image(args.get("reference"), "reference"), load_image(args.get("render"), "render")
    h, w = ref.shape[:2]
    scale = (ren.shape[1] / w, ren.shape[0] / h)
    notes = []
    if abs(scale[0] / scale[1] - 1) > 0.01:
        notes.append(f"aspect ratios differ (reference {w}x{h}, render {ren.shape[1]}x{ren.shape[0]}): "
                     "patches do not line up")
    lo, hi = float(args.get("warn_de", 5.0)), float(args.get("fail_de", 10.0))
    if not 0 < lo <= hi:
        raise ValueError("need 0 < warn_de <= fail_de")
    if args.get("basis", "residual") not in ("residual", "absolute"):
        raise ValueError('basis is "residual" or "absolute"')
    if not 0 < float(args.get("strength", 1.0)) <= 1:
        raise ValueError("strength must be in (0, 1]")

    if args.get("board"):
        same = [os.path.abspath(bpy.path.abspath(str(p))) for p in (args["reference"], args["render"], args["board"])]
        if same[2] in same[:2]:
            raise ValueError("`board` would overwrite an input picture")

    todo = []
    for i, p in enumerate(args.get("patches") or []):
        name = str(p.get("name", f"patch{i + 1}"))
        try:
            at = tuple(float(v) for v in p["ref"])
            to = tuple(float(v) for v in (p.get("render") or p["ref"]))
            r = float(p.get("r", 6))
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"patch {name}: needs `ref`: [x, y]") from None
        if len(at) != 2 or len(to) != 2 or r <= 0:
            raise ValueError(f"patch {name}: `ref` and `render` are [x, y], `r` is positive")
        for x, y in (at, to):
            if not (0 <= x < w and 0 <= y < h):
                raise ValueError(f"patch {name}: ({x:g}, {y:g}) is outside the {w}x{h} reference")
        todo.append((name, at, to, r, p.get("material"), False))
    if args.get("grid"):
        nx, ny = (int(v) for v in args["grid"])
        if nx < 1 or ny < 1:
            raise ValueError("grid must be [nx, ny]")
        r = max(3.0, min(w / nx, h / ny) * 0.15)
        todo += [(f"grid_{i + 1}_{j + 1}", (w * (i + 0.5) / nx, h * (j + 0.5) / ny),
                  (w * (i + 0.5) / nx, h * (j + 0.5) / ny), r, None, True) for j in range(ny) for i in range(nx)]
    if not todo:
        raise ValueError("give `patches` or `grid`")

    rows, busy = [], 0
    for name, at, to, r, mat, auto in todo:
        a = _window(ref, *at, r, r)
        b = _window(ren, to[0] * scale[0], to[1] * scale[1], r * scale[0], r * scale[1])
        if auto and max(a.std(0).max(), b.std(0).max()) > float(args.get("max_std", 0.06)):
            busy += 1
            continue
        da, db = np.median(a, 0), np.median(b, 0)
        la, lb = to_linear(da), to_linear(db)
        rows.append({"name": name, "ref": [round(v, 1) for v in at], "render": [round(v, 1) for v in to], "r": r,
                     "material": mat, "ref_hex": to_hex(da), "render_hex": to_hex(db),
                     "delta_e": round(ciede2000(lab(la), lab(lb)), 2),
                     "usable": bool(min(la.max(), lb.max()) > FLOOR * 5 and max(da.max(), db.max()) < CLIP),
                     "_ratio": np.maximum(la, FLOOR) / np.maximum(lb, FLOOR), "_ref": da, "_ren": db, "_lin": (la, lb)})
    if busy:
        notes.append(f"{busy} busy grid patches skipped")
    if not rows:
        raise ValueError("no patch left to compare")
    usable = [r for r in rows if r["usable"]]
    if len(usable) < len(rows):
        notes.append(f"{len(rows) - len(usable)} patches are nearly black or blown out: graded, not used for factors")

    gain = np.exp(np.median([np.log(r["_ratio"]) for r in usable], 0)) if usable else np.ones(3)
    luma = float(gain @ np.array([0.2126729, 0.7151522, 0.0721750]))
    for r in rows:
        r["grade"] = "PASS" if r["delta_e"] <= lo else "WARN" if r["delta_e"] <= hi else "FAIL"
        r["ratio"] = [round(float(v), 3) for v in r["_ratio"]]
        r["delta_e_after_global"] = round(ciede2000(lab(r["_lin"][0]), lab(np.clip(r["_lin"][1] * gain, 0, 1))), 2)
    de = np.array([r["delta_e"] for r in rows])
    left = np.array([r["delta_e_after_global"] for r in rows])
    failing = float((de > hi).mean())
    med = float(np.median(de))
    overall = "FAIL" if med > hi or failing > 0.25 else "WARN" if med > lo or failing > 0 else "PASS"

    vt = bpy.context.scene.view_settings.view_transform
    if vt not in ("Standard", "Raw"):
        notes.append(f"view transform is {vt}: ratios are not base colour factors, use small `strength` and repeat")
    stops = math.log2(max(luma, 1e-6))
    tint = gain / luma
    if len(usable) >= 4 and (abs(stops) > 0.25 or np.ptp(tint) > 0.15):
        notes.append("a large part of the difference is shared by the whole picture: "
                     "fix exposure and light colour before the materials")

    rep = {"overall": overall,
           "summary": {"patches": len(rows), "median_delta_e": round(med, 2), "worst_delta_e": round(float(de.max()), 2),
                       "within_warn": int((de <= lo).sum()), "over_fail": int((de > hi).sum()),
                       "median_delta_e_after_global": round(float(np.median(left)), 2)},
           "limits": [lo, hi], "view_transform": vt,
           "global": {"exposure_stops": round(stops, 3), "tint": [round(float(v), 3) for v in tint],
                      "patches_used": len(usable)},
           "materials": _suggest(rows, gain, args, notes), "notes": notes}
    rows.sort(key=lambda r: -r["delta_e"])
    if args.get("board"):
        rep["board"] = _save_board(args["board"], ref, ren, rows, scale)
    rep["patches"] = [{k: v for k, v in r.items() if not k.startswith("_") and v is not None} for r in rows]
    return rep


def run(args: dict) -> dict:
    try:
        rep = measure(args)
    except (ValueError, TypeError) as exc:
        return C.result_error(str(exc))
    if args.get("project_dir"):
        rep["written"] = C.write_json(os.path.join(args["project_dir"], "reports", "color-match.json"), rep)
    return C.result_ok(**rep)
