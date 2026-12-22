"""Camera match — recover the camera of a reference image from a few known points, then measure with it.

Guide: `.claude/skills/references/reference-measure.md`. Numpy only, nothing to install.

Pixels are measured in the reference image with the origin at the TOP-LEFT corner, x right, y down.
World coordinates are Blender units; they define the scale of the result.

modes (args["mode"]):
  solve      camera position, rotation and lens from world <-> pixel pairs
      image         (str)    reference image; its size is used for `size`
      size          ([w, h]) image size in pixels, when `image` is not given
      points        (list)   [{"name", "world": [x, y, z], "px": [u, v], "weight": 1}], 4 or more.
                             A coordinate may be an unknown written as "?name" or "-?name" ("?wall_h"):
                             points sharing the name share the value, and it is solved with the camera
      lens          (float)  known focal length in mm; omit it to solve the lens too
      sensor_width  (float, 36.0)
      roll          (bool, False)  False keeps the horizon level (most references)
      lens_range    ([mm, mm], [10, 300])
      robust        (bool, True)   down-weight points that disagree with the rest
      warn_px, fail_px  (float)    RMS limits; default 0.4 % and 1.2 % of the larger image side
      apply         (str)    create or update this camera and make it the scene camera
      set_resolution (bool, True)  with `apply`: render size = image size
      background    (bool, True)   with `apply` and `image`: show the reference behind the camera view
  locate     pixels -> world positions through a scene camera
      camera        (str, scene camera), size or image (default: render size)
      items         (list)   {"name", "px": [u, v], "plane": {"z": 0}}   point on an axis plane (x, y or z)
                             {"name", "base": [u, v], "top": [u, v], "z": 0}   upright height above base
  check      reprojection error of known points through a scene camera
      camera, size or image, points (no unknowns), warn_px, fail_px
  project_dir (str, optional)  write reports/camera-match-<mode>.json

returns: ok, overall PASS / WARN / FAIL, residuals per point, notes, and per mode: camera + unknowns
(with 1-sigma uncertainty), items. Nothing in the scene changes without `apply`.
"""
from __future__ import annotations

import importlib.util
import math
import os
import re
import sys

import bpy
import numpy as np
from mathutils import Matrix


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

WARN_FRAC, FAIL_FRAC = 0.004, 0.012      # RMS limits as a fraction of the larger image side
UNKNOWN = re.compile(r"^(-?)\?([A-Za-z_]\w*)$")
FAR_RATIO = 15.0                         # camera distance / subject size: practically orthographic
STARTS = 10                              # best grid starts that are refined


# ------------------------------------------------------------------ input
def _pair(v, what):
    try:
        a, b = (float(x) for x in v)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be two numbers") from None
    if not (math.isfinite(a) and math.isfinite(b)):
        raise ValueError(f"{what} must be finite")
    return a, b


def _image_size(args, fallback=None):
    if args.get("size"):
        w, h = _pair(args["size"], "size")
    elif args.get("image"):
        path = bpy.path.abspath(args["image"])
        if not os.path.isfile(path):
            raise ValueError(f"image not found: {path}")
        im = bpy.data.images.load(path, check_existing=False)
        w, h = im.size[:]
        bpy.data.images.remove(im)
    elif fallback:
        w, h = fallback
    else:
        raise ValueError("give `image` or `size`")
    if w <= 0 or h <= 0:
        raise ValueError("the image size must be positive (unreadable image?)")
    return float(w), float(h)


def _parse_points(raw, allow_unknown=True):
    """-> names, base (n,3), coefficients (n,3,k), pixels (n,2), weights, unknown names"""
    if not raw:
        raise ValueError("`points` is empty")
    unknowns, rows = [], []
    for i, p in enumerate(raw):
        name = str(p.get("name", f"p{i + 1}"))
        if len(p.get("world", ())) != 3:
            raise ValueError(f"point {name}: `world` needs three coordinates")
        base, refs = [0.0] * 3, []
        for axis, c in enumerate(p["world"]):
            m = UNKNOWN.match(c.strip()) if isinstance(c, str) else None
            if m:
                if not allow_unknown:
                    raise ValueError(f"point {name}: unknowns are only allowed in mode solve")
                if m.group(2) not in unknowns:
                    unknowns.append(m.group(2))
                refs.append((axis, m.group(2), -1.0 if m.group(1) else 1.0))
            else:
                try:
                    base[axis] = float(c)
                except (TypeError, ValueError):
                    raise ValueError(f"point {name}: bad coordinate {c!r}") from None
        w = float(p.get("weight", 1.0))
        if w <= 0:
            raise ValueError(f"point {name}: weight must be positive")
        rows.append((name, base, refs, _pair(p.get("px"), f"point {name}: `px`"), w))
    coef = np.zeros((len(rows), 3, len(unknowns)))
    for i, r in enumerate(rows):
        for axis, n, s in r[2]:
            coef[i, axis, unknowns.index(n)] = s
    return ([r[0] for r in rows], np.array([r[1] for r in rows], float), coef,
            np.array([r[3] for r in rows], float), np.array([r[4] for r in rows], float), unknowns)


# ------------------------------------------------------------------ camera model
def _rotation(yaw, pitch, roll):
    """Rows: camera right, up, forward. yaw 0 looks along +Y, positive to the right; pitch up."""
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    fw = np.array([sy * cp, cy * cp, sp])
    r = np.array([cy, -sy, 0.0])
    up = np.cross(r, fw)
    cr, sr = math.cos(roll), math.sin(roll)
    return np.array([r * cr + up * sr, up * cr - r * sr, fw])


def _project(R, t, f, X, centre):
    q = X @ R.T + t
    z = np.where(np.abs(q[:, 2]) < 1e-9, 1e-9, q[:, 2])
    return np.stack([centre[0] + f * q[:, 0] / z, centre[1] - f * q[:, 1] / z], 1), q[:, 2]


def _linear_start(R, f, base, coef, px, w, centre):
    """For a fixed rotation and lens the translation and the unknowns are a linear problem."""
    k = coef.shape[2]
    b = base @ R.T
    c = np.einsum("ij,njk->nik", R, coef)
    a = (px[:, 0] - centre[0]) / f
    d = -(px[:, 1] - centre[1]) / f
    n = len(px)
    A, y = np.zeros((2 * n, 3 + k)), np.zeros(2 * n)
    A[:n, 0] = 1
    A[:n, 2] = -a
    A[n:, 1] = 1
    A[n:, 2] = -d
    A[:n, 3:] = c[:, 0] - a[:, None] * c[:, 2]
    A[n:, 3:] = c[:, 1] - d[:, None] * c[:, 2]
    y[:n] = a * b[:, 2] - b[:, 0]
    y[n:] = d * b[:, 2] - b[:, 1]
    ww = np.r_[w, w]
    s, *_ = np.linalg.lstsq(A * ww[:, None], y * ww, rcond=None)
    return s


def _lm(fun, p, scale, iters=120):
    """Levenberg-Marquardt with a numeric Jacobian."""
    r = fun(p)
    cost, lam = float(r @ r), 1e-3
    for _ in range(iters):
        J = np.empty((len(r), len(p)))
        for j in range(len(p)):
            q = p.copy()
            h = scale[j] * 1e-6
            q[j] += h
            J[:, j] = (fun(q) - r) / h
        A, g = J.T @ J, J.T @ r
        moved = False
        for _try in range(12):
            try:
                step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-12), -g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            r2 = fun(p + step)
            c2 = float(r2 @ r2)
            if math.isfinite(c2) and c2 < cost:
                gain = cost - c2
                p, r, cost, lam, moved = p + step, r2, c2, max(lam * 0.3, 1e-12), True
                break
            lam *= 10
        if not moved or gain <= 1e-12 * (cost + 1e-12):
            break
    return p, cost


def _solve(base, coef, px, w, size, lens_px, use_roll, robust, f_range, tol_px):
    k = coef.shape[2]
    centre = (size[0] / 2, size[1] / 2)
    ext = max(float(np.ptp(base, axis=0).max()), 1e-6)

    def unpack(p):
        i = 3 if use_roll else 2
        R = _rotation(p[0], p[1], p[2] if use_roll else 0.0)
        t = p[i:i + 3]
        i += 3
        f = lens_px if lens_px else math.exp(p[i])
        return R, t, f, p[len(p) - k:] if k else np.zeros(0)

    def residual(p, weights):
        R, t, f, u = unpack(p)
        X = base + (coef @ u if k else 0.0)
        uv, z = _project(R, t, f, X, centre)
        r = np.clip((uv - px) * weights[:, None], -1e6, 1e6)
        behind = np.maximum(0.0, 1e-3 * ext - z) / ext * 1e4       # keep points in front of the camera
        return np.r_[r.ravel(), behind]

    focals = [lens_px] if lens_px else list(np.geomspace(f_range[0], f_range[1], 6))
    rolls = [0.0] if not use_roll else [math.radians(a) for a in (-20, 0, 20)]
    starts = []
    for f in focals:
        for yaw in np.radians(np.arange(0, 360, 20)):
            for pitch in np.radians(np.arange(-85, 61, 12)):
                for roll in rolls:
                    s = _linear_start(_rotation(yaw, pitch, roll), f, base, coef, px, w, centre)
                    p = np.r_[[yaw, pitch] + ([roll] if use_roll else []), s[:3],
                              [] if lens_px else [math.log(f)], s[3:]]
                    r = residual(p, w)
                    starts.append((float(np.minimum(np.abs(r), 1e4).sum()), len(starts), p))
    starts.sort(key=lambda s: s[:2])
    scale = np.r_[[1.0] * (3 if use_roll else 2), [ext] * 3, [] if lens_px else [1.0], [ext] * k]
    found = []
    for _, _, p0 in starts[:STARTS]:
        p, c = _lm(lambda q: residual(q, w), p0, scale)
        found.append((c, len(found), p))
    found.sort(key=lambda s: s[:2])
    cost, _, best = found[0]

    ww = w.copy()
    if robust and len(px) * 2 > len(best) + 2:                     # iteratively re-weighted (Huber)
        for _ in range(12):
            err = np.linalg.norm(residual(best, np.ones(len(px)))[:2 * len(px)].reshape(-1, 2), axis=1)
            d = max(1.5 * float(np.median(err)), tol_px)
            new = w * np.sqrt(np.minimum(1.0, d / np.maximum(err, 1e-9)))
            best, _ = _lm(lambda q: residual(q, new), best, scale, 60)
            if np.abs(new - ww).max() < 1e-3:
                break
            ww = new

    # a clearly different solution that fits as well means the points do not decide the camera
    rival = False
    R0, t0 = unpack(best)[:2]
    for c, _, p in found[1:]:
        R1, t1 = unpack(p)[:2]
        far = np.linalg.norm(R1.T @ t1 - R0.T @ t0) > 0.1 * max(np.linalg.norm(t0), ext)
        if math.sqrt(c / len(px)) <= math.sqrt(cost / len(px)) + 0.25 * tol_px and far:
            rival = True

    r = residual(best, ww)
    J = np.empty((len(r), len(best)))
    for j in range(len(best)):
        q = best.copy()
        q[j] += scale[j] * 1e-6
        J[:, j] = (residual(q, ww) - r) / (scale[j] * 1e-6)
    dof = 2 * len(px) - len(best)
    s2 = max(float(r @ r) / max(dof, 1), 0.5 ** 2)                 # clicking is never better than ~0.5 px
    sv = np.linalg.svd(J * scale, compute_uv=False)
    singular = bool(sv[-1] < 1e-9 * sv[0])
    cov = np.linalg.pinv(J.T @ J) * s2
    sigma = np.sqrt(np.maximum(np.diag(cov), 0))
    R, t, f, u = unpack(best)
    i = 3 if use_roll else 2
    return {"R": R, "t": t, "f": f, "u": u, "angles": best[:i], "dof": dof, "rival": rival, "singular": singular,
            "sigma_t": sigma[i:i + 3], "sigma_f": 0.0 if lens_px else sigma[i + 3] * f,
            "sigma_u": sigma[len(best) - k:] if k else np.zeros(0)}


# ------------------------------------------------------------------ scene cameras
def _scene_camera(name):
    ob = bpy.data.objects.get(name) if name else bpy.context.scene.camera
    if ob is None or ob.type != "CAMERA":
        raise ValueError(f"camera not found: {name or '(scene camera)'}")
    if ob.data.type != "PERSP":
        raise ValueError(f"{ob.name} is {ob.data.type}; only perspective cameras are supported")
    return ob


def _camera_model(ob, size):
    """Rotation rows, position, focal length and principal point in pixels of a Blender camera."""
    bpy.context.view_layer.update()
    d, (w, h) = ob.data, size
    fit = d.sensor_fit if d.sensor_fit != "AUTO" else ("HORIZONTAL" if w >= h else "VERTICAL")
    side = w if fit == "HORIZONTAL" else h
    sensor = d.sensor_height if d.sensor_fit == "VERTICAL" else d.sensor_width
    m = np.array(ob.matrix_world.normalized())
    R = np.array([m[:3, 0], m[:3, 1], -m[:3, 2]])
    return R, m[:3, 3], d.lens / sensor * side, (w / 2 - d.shift_x * side, h / 2 + d.shift_y * side)


def _render_size():
    r = bpy.context.scene.render
    return r.resolution_x * r.resolution_percentage / 100, r.resolution_y * r.resolution_percentage / 100


def _limits(args, size):
    lo = float(args.get("warn_px") or WARN_FRAC * max(size))
    hi = float(args.get("fail_px") or max(FAIL_FRAC * max(size), lo))
    if not 0 < lo <= hi:
        raise ValueError("need 0 < warn_px <= fail_px")
    return lo, hi


def _grade(v, lo, hi):
    return "PASS" if v <= lo else "WARN" if v <= hi else "FAIL"


def _residuals(names, uv, px, hi):
    d = uv - px
    e = np.linalg.norm(d, axis=1)
    rows = [{"name": n, "error_px": round(float(x), 2), "dx": round(float(a), 2), "dy": round(float(b), 2)}
            for n, x, (a, b) in zip(names, e, d)]
    med = float(np.median(e))
    out = [n for n, x in zip(names, e) if x > max(3 * med, hi)]
    return float(np.sqrt((e ** 2).mean())), sorted(rows, key=lambda r: -r["error_px"]), out


# ------------------------------------------------------------------ modes
def solve(args):
    size = _image_size(args)
    names, base, coef, px, w, unknowns = _parse_points(args.get("points"))
    lo, hi = _limits(args, size)
    sensor = float(args.get("sensor_width", 36.0))
    if sensor <= 0:
        raise ValueError("sensor_width must be positive")
    to_px = max(size) / sensor
    use_roll = bool(args.get("roll", False))
    lens = args.get("lens")
    if lens is not None and float(lens) <= 0:
        raise ValueError("lens must be positive")
    lens_px = float(lens) * to_px if lens else None
    n_par = 5 + use_roll + (lens_px is None) + len(unknowns)
    if len(names) < 4 or 2 * len(names) < n_par:
        need = max(4, math.ceil(n_par / 2))
        raise ValueError(f"{len(names)} points cannot fix {n_par} parameters; give at least {need}, better {need + 3}")
    r_lo, r_hi = _pair(args.get("lens_range") or (10, 300), "lens_range")
    if not 0 < r_lo < r_hi:
        raise ValueError("lens_range must be [low, high] in mm")

    s = _solve(base, coef, px, w, size, lens_px, use_roll, bool(args.get("robust", True)),
               (r_lo * to_px, r_hi * to_px), lo)
    X = base + (coef @ s["u"] if unknowns else 0.0)
    centre = (size[0] / 2, size[1] / 2)
    uv, z = _project(s["R"], s["t"], s["f"], X, centre)
    rms, rows, outliers = _residuals(names, uv, px, hi)
    loc = -s["R"].T @ s["t"]
    lens_mm = s["f"] / to_px
    overall, notes = _grade(rms, lo, hi), []

    def warn(msg, grade="WARN"):
        nonlocal overall
        notes.append(msg)
        if grade == "FAIL" or overall == "PASS":
            overall = grade

    if (z <= 0).any():
        warn("some points end up behind the camera: check the world coordinates", "FAIL")
    if s["singular"]:
        warn("the points do not determine every unknown: add points off the common plane, or give `lens`", "FAIL")
    elif s["rival"]:
        warn("another, clearly different camera fits these points as well: add points or give `lens`")
    if s["dof"] < 4:
        warn(f"only {s['dof']} spare measurements: a small error proves little, add points")
    if lens_px is None and s["sigma_f"] > 0.1 * s["f"]:
        warn("the lens is poorly determined: add points at other depths, or give `lens`")
    if lens_px is None and not r_lo * 0.98 <= lens_mm <= r_hi * 1.02:
        warn(f"solved lens {lens_mm:.0f} mm is outside lens_range")
    ext = float(np.ptp(X, axis=0).max())
    if np.linalg.norm(loc - X.mean(0)) > FAR_RATIO * ext:
        warn("nearly parallel projection: the reference may be orthographic / isometric")
    if outliers:
        warn("points that disagree with the rest: " + ", ".join(outliers)
             + " (wrong pixel, wrong size, or a reference whose perspective is not consistent)")

    a = s["angles"]
    rot = Matrix([list(s["R"][0]), list(s["R"][1]), list(-s["R"][2])]).transposed()
    rep = {
        "overall": overall, "rms_px": round(rms, 2), "rms_pct": round(100 * rms / max(size), 3),
        "limits_px": [round(lo, 2), round(hi, 2)], "size": [int(size[0]), int(size[1])],
        "camera": {"location": [round(float(v), 4) for v in loc],
                   "rotation_euler_deg": [round(math.degrees(v), 3) for v in rot.to_euler("XYZ")],
                   "lens": round(lens_mm, 3), "sensor_width": sensor,
                   "yaw_deg": round((math.degrees(a[0]) + 180) % 360 - 180, 2),
                   "pitch_deg": round(math.degrees(a[1]), 2),
                   "roll_deg": round(math.degrees(a[2]), 2) if use_roll else 0.0,
                   "lens_sigma": round(s["sigma_f"] / to_px, 2)},
        "unknowns": {n: {"value": round(float(v), 4), "sigma": round(float(e), 4)}
                     for n, v, e in zip(unknowns, s["u"], s["sigma_u"])},
        "residuals": rows, "outliers": outliers, "spare_measurements": s["dof"], "notes": notes,
    }
    if args.get("apply"):
        _apply(str(args["apply"]), loc, rot, lens_mm, sensor, size, args)
        rep["applied"] = str(args["apply"])
    return rep


def _apply(name, loc, rot, lens, sensor, size, args):
    ob = bpy.data.objects.get(name)
    if ob is not None and ob.type != "CAMERA":
        raise ValueError(f"{name} exists and is not a camera")
    sc = bpy.context.scene
    if ob is None:
        ob = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    if name not in sc.collection.all_objects:
        (bpy.data.collections.get("COL_Cameras") or sc.collection).objects.link(ob)
        if name not in sc.collection.all_objects:                  # COL_Cameras belongs to another scene
            sc.collection.objects.link(ob)
    d = ob.data
    d.type, d.sensor_fit, d.sensor_width, d.lens = "PERSP", "AUTO", sensor, lens
    d.shift_x = d.shift_y = 0.0
    m = rot.to_4x4()
    m.translation = [float(v) for v in loc]
    bpy.context.view_layer.update()
    ob.matrix_world = m
    sc.camera = ob
    if args.get("set_resolution", True):
        sc.render.resolution_x, sc.render.resolution_y = int(size[0]), int(size[1])
        sc.render.resolution_percentage = 100
        sc.render.pixel_aspect_x = sc.render.pixel_aspect_y = 1.0
    if args.get("image") and args.get("background", True):
        im = bpy.data.images.load(bpy.path.abspath(args["image"]), check_existing=True)
        bg = next((b for b in d.background_images if b.image == im), None) or d.background_images.new()
        bg.image, bg.alpha = im, 0.5
        d.show_background_images = True
    bpy.context.view_layer.update()


def locate(args):
    cam = _scene_camera(args.get("camera"))
    size = _image_size(args, _render_size())
    R, o, f, c = _camera_model(cam, size)
    items, bad = [], []

    def ray(px):
        v = R[2] + R[0] * (px[0] - c[0]) / f - R[1] * (px[1] - c[1]) / f
        return v / np.linalg.norm(v)

    def on_plane(px, axis, value):
        d = ray(px)
        if abs(d[axis]) < 1e-6:
            return None
        t = (value - o[axis]) / d[axis]
        return o + d * t if t > 0 else None

    if not args.get("items"):
        raise ValueError("`items` is empty")
    for i, it in enumerate(args["items"]):
        name = str(it.get("name", f"item{i + 1}"))
        if "base" in it or "top" in it:
            base, top = _pair(it.get("base"), f"{name}: `base`"), _pair(it.get("top"), f"{name}: `top`")
            p = on_plane(base, 2, float(it.get("z", 0.0)))
            row = {"name": name}
            if p is not None:
                d = ray(top)                                       # closest point of the ray to the upright line
                n = np.cross(d, (0, 0, 1.0))
                if n @ n > 1e-8:
                    t = float(np.cross(p - o, (0, 0, 1.0)) @ n) / float(n @ n)
                    q = o + d * t
                    row.update(world=[round(float(v), 4) for v in p], height=round(float(q[2] - p[2]), 4),
                               lean=round(float(np.linalg.norm((q - p)[:2])), 4))
        else:
            plane = it.get("plane") or {"z": 0.0}
            if len(plane) != 1 or next(iter(plane)) not in ("x", "y", "z"):
                raise ValueError(f'{name}: `plane` is one of {{"x": v}}, {{"y": v}}, {{"z": v}}')
            axis, value = next(iter(plane.items()))
            p = on_plane(_pair(it.get("px"), f"{name}: `px`"), "xyz".index(axis), float(value))
            row = {"name": name}
            if p is not None:
                row.update(world=[round(float(v), 4) for v in p],
                           m_per_px=round(float((p - o) @ R[2]) / f, 5))
        if "world" not in row:
            row["error"] = "the view ray does not meet that plane in front of the camera"
            bad.append(name)
        items.append(row)
    return {"overall": "FAIL" if bad else "PASS", "camera": cam.name, "size": [int(size[0]), int(size[1])],
            "items": items, "notes": ["not located: " + ", ".join(bad)] if bad else []}


def check(args):
    cam = _scene_camera(args.get("camera"))
    size = _image_size(args, _render_size())
    names, X, _, px, _, _ = _parse_points(args.get("points"), allow_unknown=False)
    lo, hi = _limits(args, size)
    R, o, f, c = _camera_model(cam, size)
    uv, z = _project(R, -R @ o, f, X, c)
    rms, rows, outliers = _residuals(names, uv, px, hi)
    behind = [n for n, v in zip(names, z) if v <= 0]
    return {"overall": "FAIL" if behind else _grade(rms, lo, hi), "camera": cam.name, "rms_px": round(rms, 2),
            "limits_px": [round(lo, 2), round(hi, 2)], "size": [int(size[0]), int(size[1])], "residuals": rows,
            "outliers": outliers, "notes": ["behind the camera: " + ", ".join(behind)] if behind else []}


def run(args: dict) -> dict:
    mode = args.get("mode", "solve")
    fn = {"solve": solve, "locate": locate, "check": check}.get(mode)
    if fn is None:
        return C.result_error(f"unknown mode: {mode} (solve | locate | check)")
    try:
        rep = {"mode": mode, **fn(args)}
    except (ValueError, TypeError, AttributeError) as exc:
        return C.result_error(str(exc))
    if args.get("project_dir"):
        rep["written"] = C.write_json(os.path.join(args["project_dir"], "reports", f"camera-match-{mode}.json"), rep)
    return C.result_ok(**rep)
