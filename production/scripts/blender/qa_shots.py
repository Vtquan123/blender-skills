"""Evidence for a QA agent, taken from the delivered file itself and not from the scene it was built in.

Imports the file into a temporary scene, renders six oblique views (3 around from above, 3 from below) on one sheet,
close-ups of named spots, the frames of a clip, and the same six views of the source next to it. It also measures the
file again. The open scene is not touched. Guide: .claude/skills/qa-review/references/adversarial-review.md

args:
    file        (str, required)   delivered model (GLB, FBX, OBJ, USD, STL, PLY)
    out_dir     (str, required)   where the pictures go, e.g. <project>/reports/qa-work/qa-adversary
    source      (str, optional)   the original model: the same six views, scaled to the same size, for comparison
    closeups    (list, optional)  [{"name", "at": [x, y, z], "size": metres, "azimuth": 35, "elevation": 20}]
                                  positions in Blender axes (Z up), in the frame given by "frame"
    clip        (str, optional)   name of an action in the file; "all" = every clip
    frames      (int, 8)          how many frames of each clip, evenly spaced, side view
    clip_azimuth (float, 90)      direction of the clip pictures: 0 = from -Y (front), 90 = from +X
    frame       (int, optional)   pose for the views and close-ups: this frame of `clip`; default: rest pose
    size        (int, 480)        pixels of one picture
    samples     (int, 16)
    keep_scene  (bool, False)     leave the imported scene open for more measuring (assembly_check.py, scene_contacts.py)

returns {"ok", "file_sha256", "sheets": {...}, "facts": {...}, "scene"}
"""
import importlib.util
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

VIEWS = [(35, 25), (155, 25), (275, 25), (95, -20), (215, -20), (335, -20)]     # azimuth, elevation in degrees


def _load(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


C = _load("u3d_common")
I = _load("image_tools")


def _setup(sc, size, samples):
    sc.render.engine = "CYCLES"
    sc.cycles.samples = samples
    sc.cycles.use_denoising = False
    sc.render.resolution_x = sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("QA_World")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs[0].default_value, bg.inputs[1].default_value = (.75, .77, .8, 1), .7
    sc.world = world
    sun = bpy.data.objects.new("QA_Sun", bpy.data.lights.new("QA_Sun", "SUN"))
    sun.data.energy, sun.data.angle = 2.5, .1
    cam = bpy.data.objects.new("QA_Cam", bpy.data.cameras.new("QA_Cam"))
    sc.collection.objects.link(sun)
    sc.collection.objects.link(cam)
    sc.camera = cam
    return cam, sun


def _shot(sc, rig, center, radius, azimuth, elevation, path):
    """Orthographic, so that sizes compare between pictures. Azimuth 0 looks from -Y, 90 from +X."""
    cam, sun = rig
    a, e = math.radians(azimuth), math.radians(elevation)
    d = Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
    cam.data.type, cam.data.ortho_scale = "ORTHO", radius * 2.1
    cam.data.clip_start, cam.data.clip_end = radius * .01, radius * 20
    cam.location = Vector(center) + d * radius * 6
    cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    key = Vector((math.sin(a - .7) * .8, -math.cos(a - .7) * .8, .9 if elevation > 0 else .1))
    sun.rotation_euler = (-key).to_track_quat("-Z", "Y").to_euler()
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=sc.name)
    img = I.load(path)[..., :3]
    os.remove(path)
    return img


def _sheet(images, columns, path):
    h, w = images[0].shape[:2]
    rows = math.ceil(len(images) / columns)
    out = np.ones((rows * (h + 4), columns * (w + 4), 3), dtype=np.float32)
    for i, im in enumerate(images):
        y, x = (i // columns) * (h + 4), (i % columns) * (w + 4)
        out[y:y + h, x:x + w] = im
    return I.save(path, out)


def _bounds(objs):
    pts = np.concatenate([C.evaluated_vertex_positions(o) for o in objs])
    mn, mx = pts.min(0), pts.max(0)
    c = (mn + mx) / 2
    return mn, mx, c, float(np.linalg.norm(pts - c, axis=1).max()) or 1.0


def _pose(sc, armatures, action, frame):
    for arm in armatures:
        ad = arm.animation_data_create()
        ad.use_nla = False
        ad.action = action
        if action and hasattr(ad, "action_slot") and ad.action_slot is None and ad.action_suitable_slots:
            ad.action_slot = ad.action_suitable_slots[0]
        if action is None:
            for b in arm.pose.bones:
                b.matrix_basis.identity()
    sc.frame_set(int(frame))


def _facts(objs, actions):
    mn, mx, _c, _r = _bounds(objs)
    parts = {}
    for o in objs:
        w = C.welded_copy_stats(o)
        parts[o.name] = {**C.mesh_stats(o), "welded": w, "materials": [m.name for m in o.data.materials if m]}
    return {"size_m": [round(float(v), 5) for v in mx - mn], "lowest_z_m": round(float(mn[2]), 5), "objects": parts,
            "clips": {a.name: [round(float(v), 2) for v in a.frame_range] for a in actions}}


def run(args: dict) -> dict:
    path, out = args.get("file"), args.get("out_dir")
    if not path or not out:
        return C.result_error("file and out_dir are required")
    path, out = os.path.abspath(os.path.expanduser(path)), os.path.abspath(os.path.expanduser(out))
    if not os.path.exists(path):
        return C.result_error(f"file not found: {path}")
    os.makedirs(out, exist_ok=True)
    size, tmp = int(args.get("size", 480)), os.path.join(out, "_shot.png")
    before_actions, sheets = set(bpy.data.actions), {}
    with C.temp_scene("QA_Shots", keep=bool(args.get("keep_scene"))) as sc:
        objs = C.import_any(path)
        meshes = [o for o in C.mesh_objects(objs) if not o.hide_render and o.name in sc.objects and len(o.data.polygons)]
        # the glTF importer adds an icosphere that only draws the bones
        shapes = {b.custom_shape for a in objs if a.type == "ARMATURE" for b in a.pose.bones if b.custom_shape}
        meshes = [o for o in meshes if o not in shapes]
        if not meshes:
            return C.result_error("the file holds no visible mesh")
        arms = [o for o in objs if o.type == "ARMATURE"] or [o for o in objs if o.animation_data]
        actions = [a for a in bpy.data.actions if a not in before_actions]
        rig = _setup(sc, size, int(args.get("samples", 16)))
        clip = args.get("clip")
        chosen = actions if clip == "all" else [a for a in actions if a.name == clip] if clip else []
        if clip and clip != "all" and not chosen:
            return C.result_error(f"clip {clip!r} not found", clips=[a.name for a in actions])
        if args.get("frame") is not None and chosen:
            _pose(sc, arms, chosen[0], args["frame"])
        else:
            _pose(sc, [a for a in arms if a.type == "ARMATURE"], None, 1)
        bpy.context.view_layer.update()
        facts = _facts(meshes, actions)
        _mn, _mx, center, radius = _bounds(meshes)
        views = [_shot(sc, rig, center, radius, a, e, tmp) for a, e in VIEWS]
        sheets["views"] = _sheet(views, 3, os.path.join(out, "views.png"))
        for c in args.get("closeups") or []:
            im = _shot(sc, rig, c["at"], float(c["size"]) / 2, c.get("azimuth", 35), c.get("elevation", 20), tmp)
            sheets[f"closeup:{c['name']}"] = I.save(os.path.join(out, f"closeup-{c['name']}.png"), im)
        for act in chosen:
            f0, f1 = act.frame_range
            n = max(2, int(args.get("frames", 8)))
            steps = [f0 + (f1 - f0) * i / (n - 1) for i in range(n)]
            boxes = []
            for f in steps:
                _pose(sc, arms, act, round(f))
                boxes.append(_bounds(meshes))
            lo, hi = np.min([b[0] for b in boxes], 0), np.max([b[1] for b in boxes], 0)
            ims = []
            for f in steps:
                _pose(sc, arms, act, round(f))
                ims.append(_shot(sc, rig, (lo + hi) / 2, float(np.linalg.norm(hi - lo)) / 2,
                                 float(args.get("clip_azimuth", 90)), 8, tmp))
            sheets[f"clip:{act.name}"] = _sheet(ims, 4, os.path.join(out, f"clip-{bpy.path.clean_name(act.name)}.png"))
        if args.get("source"):
            for o in meshes:
                o.hide_render = True
            src = [o for o in C.mesh_objects(C.import_any(os.path.abspath(os.path.expanduser(args["source"]))))
                   if o.name in sc.objects and len(o.data.polygons)]
            smn, smx, sc_center, sradius = _bounds(src)
            facts["source_size_m"] = [round(float(v), 5) for v in smx - smn]
            pair = [_shot(sc, rig, sc_center, sradius, a, e, tmp) for a, e in VIEWS]
            for o in src:                       # a kept scene holds the delivered file only
                bpy.data.objects.remove(o, do_unlink=True)
            both = [im for i in (0, 3) for im in pair[i:i + 3] + views[i:i + 3]]
            sheets["source_vs_file"] = _sheet(both, 3, os.path.join(out, "source_vs_file.png"))
        for o in meshes:
            o.hide_render = False
        name = sc.name if args.get("keep_scene") else None
    for a in [a for a in bpy.data.actions if a not in before_actions and not args.get("keep_scene")]:
        bpy.data.actions.remove(a)
    return C.result_ok(file_sha256=C.sha256(path), sheets=sheets, facts=facts, scene=name,
                       order="views: 3 from above, 3 from below; source_vs_file: rows source, file, source, file")
