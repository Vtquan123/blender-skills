"""Prove that a later stage did not disturb an approved one: while lighting, nobody moves a table.

A scene has five factors: geometry, layout (position, rotation, scale), materials, lights (with the world) and camera.
`snapshot` after the user approved a stage, `verify` after the next one with the factors that stage may change.
It only reads the scene. For edits inside one mesh use local_edit_guard.py.
Guide: .claude/skills/blender-director/references/route-reference.md

args:
    mode         snapshot | verify
    project_dir  (str, required)   snapshot: working/stage-lock.json · verify: reports/stage-lock.json (read by G8)
    allow        (list[str])       verify: factors this stage may change, e.g. ["materials"]
    ignore       (list[str])       object names or patterns that are not part of the result, e.g. ["REF_*"]

returns {"ok", "status": "pass" | "fail", "changed": {factor: [names]}, "not_allowed": [factors]}
Added and removed objects count as geometry. Materials are compared where they are used, so an unused material does not
matter. Animated scenes are compared at the current frame: verify at the frame of the snapshot (it is checked).
"""
import fnmatch
import hashlib
import importlib.util
import json
import os
import sys

import bpy
import numpy as np

FACTORS = ("geometry", "layout", "materials", "lights", "camera")


def _load(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


C = _load("u3d_common")
SKIP = {"rna_type", "name", "select", "location", "location_absolute", "width", "height", "dimensions", "is_active",
        "is_active_output", "show_options", "show_preview", "show_texture", "hide", "label", "color", "use_custom_color",
        "warning_propagation", "session_uid", "tag", "users", "use_fake_user", "is_evaluated", "is_missing"}


def _h(x):
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _simple(v):
    if isinstance(v, float):
        return round(v, 5)
    if isinstance(v, (bool, int, str)) or v is None:
        return v
    if isinstance(v, bpy.types.Image):
        return ["image", v.name, bpy.path.abspath(v.filepath)]
    if isinstance(v, bpy.types.ColorRamp):
        return [v.interpolation] + [[round(e.position, 5)] + [round(c, 5) for c in e.color] for e in v.elements]
    if isinstance(v, bpy.types.NodeTree):
        return _tree(v)
    if isinstance(v, bpy.types.ID):
        return v.name
    try:
        return [_simple(x) for x in v] if len(v) <= 64 else None
    except TypeError:
        return None


def _props(x):
    return {p.identifier: _simple(getattr(x, p.identifier)) for p in x.bl_rna.properties
            if p.identifier not in SKIP and p.type != "COLLECTION" and not p.identifier.startswith("bl_")
            and p.identifier not in ("parent", "id_data", "animation_data", "original", "library", "asset_data",
                                     "override_library", "preview", "internal_links", "library_weak_reference")}


def _tree(tree):
    if tree is None:
        return None
    nodes = {n.name: [n.bl_idname, _props(n), [_simple(getattr(s, "default_value", None)) for s in n.inputs],
                      [_simple(getattr(s, "default_value", None)) for s in n.outputs]] for n in tree.nodes}
    links = sorted([ln.from_node.name, ln.from_socket.identifier, ln.to_node.name, ln.to_socket.identifier]
                   for ln in tree.links)
    return [nodes, links]


def _material(m):
    return m and [m.name, _simple(m.diffuse_color), _simple(m.metallic), _simple(m.roughness), _tree(m.node_tree)]


def _matrix(ob):
    return [[round(v, 5) for v in row] for row in ob.matrix_world]


def _geometry(ob, dg):
    ev = ob.evaluated_get(dg)
    try:
        me = ev.to_mesh()
    except RuntimeError:
        return ob.type
    if me is None:
        return ob.type
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    loops = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loops)
    starts = np.empty(len(me.polygons), dtype=np.int32)
    me.polygons.foreach_get("loop_start", starts)
    h = hashlib.sha256(np.round(co, 5).__add__(0.0).tobytes())
    h.update(loops.tobytes())
    h.update(starts.tobytes())
    ev.to_mesh_clear()
    return h.hexdigest()[:16]


def _state(ignore):
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    out = {f: {} for f in FACTORS}
    for ob in sc.objects:
        if any(fnmatch.fnmatch(ob.name, p) for p in ignore):
            continue
        if ob.type == "LIGHT":
            out["lights"][ob.name] = _h([_matrix(ob), _props(ob.data), _tree(ob.data.node_tree), ob.hide_render])
        elif ob.type == "CAMERA":
            out["camera"][ob.name] = _h([_matrix(ob), _props(ob.data), ob == sc.camera])
        else:
            out["geometry"][ob.name] = _h([_geometry(ob, dg), ob.hide_render])
            out["layout"][ob.name] = _h(_matrix(ob))
            if hasattr(ob.data, "materials"):
                faces = []
                if ob.type == "MESH":
                    idx = np.empty(len(ob.data.polygons), dtype=np.int32)
                    ob.data.polygons.foreach_get("material_index", idx)
                    faces = hashlib.sha256(idx.tobytes()).hexdigest()[:16]
                out["materials"][ob.name] = _h([[_material(s.material) for s in ob.material_slots], faces])
    if sc.world:
        out["lights"]["(world)"] = _h([_simple(sc.world.color), _tree(sc.world.node_tree)])
    out["camera"]["(render size)"] = _h([sc.render.resolution_x, sc.render.resolution_y])
    return out, sc.frame_current


def run(args: dict) -> dict:
    proj, mode = args.get("project_dir"), args.get("mode")
    if not proj or mode not in ("snapshot", "verify"):
        return C.result_error("project_dir and mode (snapshot | verify) are required")
    lock = os.path.join(proj, "working", "stage-lock.json")
    allow, ignore = set(args.get("allow") or []), list(args.get("ignore") or [])
    if allow - set(FACTORS):
        return C.result_error(f"allow: use {', '.join(FACTORS)}")
    if mode == "snapshot":
        state, frame = _state(ignore)
        C.write_json(lock, {"at": C.now_iso(), "scene": bpy.context.scene.name, "frame": frame, "ignore": ignore,
                            "state": state})
        return C.result_ok(status="pass", written=lock, objects=len(state["geometry"]))
    old = C.read_json(lock)
    if not old:
        return C.result_error(f"no snapshot at {lock}")
    if bpy.context.scene.name != old["scene"]:
        return C.result_error(f"the snapshot is of scene {old['scene']!r}, this is {bpy.context.scene.name!r}")
    if bpy.context.scene.frame_current != old["frame"]:
        return C.result_error(f"go to frame {old['frame']} first: the snapshot was taken there")
    state, _frame = _state(old["ignore"] + ignore)
    changed = {}
    for f in FACTORS:
        a, b = old["state"][f], state[f]
        if f in ("layout", "materials"):            # added and removed objects are reported once, under geometry
            keys = set(a) & set(b)
        else:
            keys = set(a) | set(b)
        names = sorted(k for k in keys if a.get(k) != b.get(k))
        if names:
            changed[f] = [k + (" (new)" if k not in a else " (removed)" if k not in b else "") for k in names]
    bad = [f for f in changed if f not in allow]
    rep = {"status": "fail" if bad else "pass", "allow": sorted(allow), "changed": changed, "not_allowed": bad,
           "snapshot_at": old["at"], "at": C.now_iso()}
    rep["written"] = C.write_json(os.path.join(proj, "reports", "stage-lock.json"), dict(rep))
    return C.result_ok(**rep)
