"""Compare the model's silhouette with a reference picture, in numbers instead of by eye.

Projects the evaluated meshes with the camera of the picture, fills the silhouette (no render, no scene settings
touched) and compares it with the object in the picture. It sees outline and proportions only: colours, materials, light
and details inside the outline still need eyes. Guide: .claude/skills/references/reference-image-match.md → Phase 6.

args:
    image         (str, required)   reference picture: object on a plain background, or a cut-out with transparency
    mask          (str, optional)   black/white picture of the object (white = object) when the background is not plain
    threshold     (float, 0.06)     difference from the background colour that counts as object (0-1)
    objects       (list[str])       mesh objects; default: the parts of <project_dir>/working/parts.json, else all visible
    camera        (dict | str)      result["camera"] of photo_measure.py, or the path of its working/camera.json
    view          (str)             or a flat view: front | back | left | right | top | bottom ("right" = seen from +X)
    px_per_m      (float, optional) flat views: scale of the picture; default: fitted to the height (top/bottom: width)
    align         (bool, True)      move the model silhouette so that the bounding boxes share their centre. Set false to
                                    judge the position too (photo camera only)
    iou_min       (float, optional) pass mark for the overlap; without it the result is recorded, not judged
    project_dir   (str, optional)   writes reports/compare-<name>.json and reports/img/compare-<name>.png
    name          (str)             default: the view, or "photo"

returns {"ok", "status", "iou", "size_px", "aspect_error_pct", "gaps", "notes"}
    iou      shared area / total area of the two silhouettes, 1.0 = identical
    gaps     up to 5 places where the outlines differ most: side, position (share of the object's height or width),
             "off_px" (+ = the model sticks out, - = the model is short), and "off_cm" for flat views
"""
import importlib.util
import json
import os
import sys

import bpy
import numpy as np


def _load(name):
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
    path = os.path.join(here, f"{name}.py")
    if os.path.exists(path):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    if name in sys.modules:
        return sys.modules[name]
    raise ImportError(f"{name}.py not found")


C = _load("u3d_common")
I = _load("image_tools")
# picture right and picture down in world axes
VIEWS = {"front": ((1, 0, 0), (0, 0, -1)), "back": ((-1, 0, 0), (0, 0, -1)), "right": ((0, 1, 0), (0, 0, -1)),
         "left": ((0, -1, 0), (0, 0, -1)), "top": ((1, 0, 0), (0, -1, 0)), "bottom": ((1, 0, 0), (0, 1, 0))}


def apply_camera(cam_object, camera, scene=None):
    """Give a Blender camera the view of the picture (metres); sets the render size when a scene is given."""
    from mathutils import Matrix
    R = np.array(camera["world_to_camera"])
    m = Matrix([[R[0][i], -R[1][i], -R[2][i], camera["location_m"][i]] for i in range(3)] + [[0, 0, 0, 1]])
    cam_object.matrix_world = m
    d, w, h, (px, py) = cam_object.data, camera["width"], camera["height"], camera["principal_px"]
    d.type, d.sensor_fit, d.sensor_width = "PERSP", "HORIZONTAL", 36.0
    d.lens = 36.0 * camera["focal_px"] / w
    d.shift_x, d.shift_y = (w / 2 - px) / w, (py - h / 2) / w
    if scene:
        scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = w, h, 100


def gather(names):
    dg = bpy.context.evaluated_depsgraph_get()
    co, tr, off = [], [], 0
    for n in names:
        ob = bpy.data.objects.get(n)
        if ob is None or ob.type != "MESH":
            raise ValueError(f"mesh object not found: {n}")
        in_layer = bpy.context.view_layer.objects.get(n) is ob
        ev = ob.evaluated_get(dg) if in_layer else None
        me = ev.to_mesh() if ev else ob.data
        me.calc_loop_triangles()
        v = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", v)
        t = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
        me.loop_triangles.foreach_get("vertices", t)
        if ev:
            ev.to_mesh_clear()
        mw = np.array(ob.matrix_world)
        co.append(v.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3])
        tr.append(t.reshape(-1, 3) + off)
        off += len(co[-1])
    return np.concatenate(co), np.concatenate(tr)


def bbox(m):
    y, x = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
    return np.array([x[0], y[0], x[-1] + 1, y[-1] + 1], float)


def outline_gaps(ref, mod, box, cm_per_px):
    """Largest differences between the outer outlines, one per region."""
    x0, y0, x1, y1 = box.astype(int)
    found = []
    for axis, sides in ((1, ("left", "right")), (0, ("top", "bottom"))):
        a, b = (ref, mod) if axis == 1 else (ref.T, mod.T)
        lo, hi = (y0, y1) if axis == 1 else (x0, x1)
        n = hi - lo
        for side in sides:
            first = side in ("left", "top")
            def edge(m):
                m = m[lo:hi] if first else m[lo:hi, ::-1]
                return np.where(m.any(1), m.argmax(1), -1).astype(float)
            ea, eb = edge(a), edge(b)
            d = np.where((ea >= 0) & (eb >= 0), ea - eb, np.nan)      # + = the model reaches further out
            bands = np.array_split(np.arange(n), 20)
            for k, i in enumerate(bands):
                if len(i) and np.isfinite(d[i]).any():
                    v = float(np.nanmedian(d[i]))
                    found.append({"side": side, "at": round((k + .5) / 20, 3), "off_px": round(v, 1)})
    found.sort(key=lambda g: -abs(g["off_px"]))
    out = []
    for g in found:
        if abs(g["off_px"]) < 1.5 or len(out) == 5:
            break
        if all(g["side"] != o["side"] or abs(g["at"] - o["at"]) > .12 for o in out):
            if cm_per_px:
                g["off_cm"] = round(float(g["off_px"] * cm_per_px), 2)
            out.append(g)
    return out


def run(args: dict) -> dict:
    bpy.context.view_layer.update()
    proj, notes = args.get("project_dir"), []
    cam, view = args.get("camera"), args.get("view")
    if (cam is None) == (view is None):
        return C.result_error("give either camera (from photo_measure.py) or view")
    if view is not None and view not in VIEWS:
        return C.result_error(f"view must be one of {', '.join(VIEWS)}")
    if isinstance(cam, str):
        if not os.path.exists(cam):
            return C.result_error(f"camera file not found: {cam}")
        cam = json.load(open(cam, encoding="utf-8"))
    names, unit_m = args.get("objects"), 1.0
    parts = C.read_json(os.path.join(proj, "working", "parts.json"), {}) if proj else {}
    if isinstance(parts.get("blender_unit_m"), (int, float)):
        unit_m = parts["blender_unit_m"]
    if not names:
        names = [p.get("object") or p["id"] for p in parts.get("parts", [])] or \
            [o.name for o in bpy.context.scene.objects if o.type == "MESH" and o.visible_get()]
    try:
        pic = I.load(args["image"])
        h, w = pic.shape[:2]
        if cam and (cam["width"], cam["height"]) != (w, h):
            return C.result_error(f"camera is for a {cam['width']} x {cam['height']} px picture, this one is {w} x {h}")
        if args.get("mask"):
            ref = I.load(args["mask"])[..., :3].mean(2) > .5
            if ref.shape != pic.shape[:2]:
                return C.result_error(f"mask is {ref.shape[1]} x {ref.shape[0]} px, picture {pic.shape[1]} x {pic.shape[0]}")
        else:
            ref, problem = I.object_mask(pic, float(args.get("threshold", .06)))
            if problem:
                return C.result_error(problem)
        co, tris = gather(names)
    except (ValueError, RuntimeError, KeyError) as exc:
        return C.result_error(f"{type(exc).__name__}: {exc}")
    if not ref.any() or ref.all():
        return C.result_error("no object found in the picture: check threshold, or give a mask")
    co = co * unit_m
    rb = bbox(ref)
    if rb[0] == 0 or rb[1] == 0 or rb[2] == w or rb[3] == h:
        notes.append("the object touches the border of the picture: a cropped object cannot be compared fully")

    cm = None
    if cam:
        q = (co - np.array(cam["location_m"])) @ np.array(cam["world_to_camera"]).T
        if (q[:, 2] <= 0).any():
            return C.result_error("part of the model is behind the camera: wrong camera, or the model is not at the origin")
        px = q[:, :2] / q[:, 2:] * cam["focal_px"] + np.array(cam["principal_px"])
    else:
        r, d = VIEWS[view]
        px = np.column_stack([co @ np.array(r, float), co @ np.array(d, float)])
        lo, hi = px.min(0), px.max(0)
        i = 0 if view in ("top", "bottom") else 1
        scale = args.get("px_per_m") or (rb[2 + i] - rb[i]) / (hi[i] - lo[i])
        px = (px - (lo + hi) / 2) * scale + (rb[:2] + rb[2:]) / 2
        cm = 100 / scale
    mb = np.concatenate([px.min(0), px.max(0)])
    shift = (rb[:2] + rb[2:]) / 2 - (mb[:2] + mb[2:]) / 2
    if args.get("align", True):
        px = px + shift
    mod = I.fill_triangles(px, tris, ref.shape)
    if not mod.any():
        return C.result_error("the model is outside the picture: wrong camera or scale")
    iou = float((ref & mod).sum() / (ref | mod).sum())
    rs, ms = rb[2:] - rb[:2], mb[2:] - mb[:2]
    limit = args.get("iou_min")
    if limit is None:
        notes.append("iou_min not set: recorded, not judged")
    out = {"status": "needs_review" if limit is None else "pass" if iou >= limit else "fail",
           "iou": round(iou, 4), "size_px": {"reference": [round(float(v), 1) for v in rs], "model": [round(float(v), 1) for v in ms]},
           "aspect_error_pct": round(float((ms[0] / ms[1]) / (rs[0] / rs[1]) - 1) * 100, 2),
           "gaps": outline_gaps(ref, mod, rb, cm), "notes": notes}
    if cam:
        out["moved_px"] = [round(float(v), 1) for v in shift]
    name = args.get("name") or view or "photo"
    if proj:
        sheet = pic[..., :3] * .55 + .45
        sheet[mod & ~ref] = (1, .45, .1)                       # model sticks out
        sheet[ref & ~mod] = (.1, .45, 1)                       # model is short
        sheet[I.outline(mod)] = (.9, .2, 0)
        out["written"] = [I.save(os.path.join(proj, "reports", "img", f"compare-{name}.png"), sheet),
                          C.write_json(os.path.join(proj, "reports", f"compare-{name}.json"), {**out, "image": args["image"]})]
    return C.result_ok(**out)
