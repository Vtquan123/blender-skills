"""Local edit guard: change one region of a mesh, prove the rest did not move.

Adapted from Kiln (arXiv 2611.37349): only the target region is regenerated, everything outside it
stays fixed, and a thin boundary band inside the region adapts so the seam closes. Guide:
`.claude/skills/references/local-edit-protocol.md`.

Zones: protected (outside the region: nothing moves) / band (`band_rings` edge rings inside the
region next to the protected part: may move to blend) / core (free to rebuild).

args:
    object       (str, required)
    mode         (str, "verify")       snapshot | verify | cleanup
    region_group (str, "EDIT_REGION")  vertex group marking the region; empty -> current selection
    band_rings   (int, 1)              1 for small / hard-surface edits, 2 for organic blends
    project_dir  (str, optional)       verify: write reports/local-edit-<object>.json

snapshot: creates vertex groups EDIT_PROTECTED / EDIT_BAND and stores protected vertices, faces and
seam edges in text block EDIT_GUARD_<object> (saved with the .blend). Matching is by local
coordinates rounded to 1e-5, so vertex indices may change during the edit.
verify: result PASS only when no protected vertex moved, no protected face changed, every seam edge
still has faces on both sides (interface_completeness_pct = 100) and there are 0 non-manifold edges.
cleanup: removes the text block and EDIT_* groups (do this before export).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys

import bmesh
import bpy


def _load_common():
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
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

ROUND = 5  # decimal places used to match coordinates (0.01 mm at 1 unit = 1 m)


def _key(co):
    return (round(co.x, ROUND), round(co.y, ROUND), round(co.z, ROUND))


def _bm(obj):
    if obj.mode == "EDIT":
        obj.update_from_editmode()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    return bm


def _set_group(obj, name, indices):
    vg = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    vg.remove(list(range(len(obj.data.vertices))))
    if indices:
        vg.add(list(indices), 1.0, "REPLACE")


def snapshot(obj_name, region_group="EDIT_REGION", band_rings=1):
    """Record protected geometry. Region = vertex group, else current selection.

    band_rings: edge rings inside the region, next to the protected part,
    that may move to blend the seam (the boundary band).
    """
    obj = bpy.data.objects[obj_name]
    bm = _bm(obj)
    bm.verts.ensure_lookup_table()

    vg = obj.vertex_groups.get(region_group)
    if vg:
        region = set()
        for v in obj.data.vertices:
            if any(g.group == vg.index and g.weight > 0 for g in v.groups):
                region.add(v.index)
    else:
        region = {v.index for v in bm.verts if v.select}
    if not region:
        bm.free()
        return C.result_error("empty region: assign vertex group EDIT_REGION or select vertices")

    protected = {v.index for v in bm.verts} - region

    # Boundary band: region verts within band_rings edges of the protected set.
    band, frontier = set(), set(protected)
    for _ in range(band_rings):
        nxt = set()
        for i in frontier:
            for e in bm.verts[i].link_edges:
                j = e.other_vert(bm.verts[i]).index
                if j in region and j not in band:
                    nxt.add(j)
        band |= nxt
        frontier = nxt

    # Protected faces: every vertex protected. Seam edges: both verts protected,
    # with at least one linked face that touches the region.
    prot_faces = [sorted(_key(v.co) for v in f.verts)
                  for f in bm.faces if all(v.index in protected for v in f.verts)]
    seam = []
    for e in bm.edges:
        a, b = e.verts
        if a.index in protected and b.index in protected:
            if any(any(v.index in region for v in f.verts) for f in e.link_faces):
                seam.append(sorted([_key(a.co), _key(b.co)]))

    data = {
        "object": obj.name,
        "protected_verts": [_key(bm.verts[i].co) for i in sorted(protected)],
        "protected_faces": prot_faces,
        "seam_edges": seam,
        "region_size": len(region),
        "band_size": len(band),
    }
    bm.free()

    _set_group(obj, "EDIT_PROTECTED", protected)
    _set_group(obj, "EDIT_BAND", band)
    txt = bpy.data.texts.get("EDIT_GUARD_" + obj.name) or bpy.data.texts.new("EDIT_GUARD_" + obj.name)
    txt.from_string(json.dumps(data))

    return C.result_ok(object=obj.name, region_size=len(region), band_size=len(band),
                       protected_verts=len(data["protected_verts"]),
                       protected_faces=len(prot_faces), seam_edges=len(seam))


def verify(obj_name):
    """Compare current mesh to the snapshot. Returns JSON with PASS/FAIL."""
    obj = bpy.data.objects[obj_name]
    txt = bpy.data.texts.get("EDIT_GUARD_" + obj.name)
    if not txt:
        return C.result_error("no snapshot: run mode snapshot first")
    data = json.loads(txt.as_string())

    bm = _bm(obj)
    vert_keys = {_key(v.co) for v in bm.verts}
    face_keys = {tuple(sorted(_key(v.co) for v in f.verts)) for f in bm.faces}
    edge_faces = {}
    for e in bm.edges:
        k = tuple(sorted([_key(e.verts[0].co), _key(e.verts[1].co)]))
        edge_faces[k] = len(e.link_faces)
    nm = sum(1 for e in bm.edges if len(e.link_faces) == 0 or len(e.link_faces) > 2)
    bm.free()

    pv = [tuple(k) for k in data["protected_verts"]]
    pf = [tuple(tuple(c) for c in f) for f in data["protected_faces"]]
    se = [tuple(tuple(c) for c in e) for e in data["seam_edges"]]

    moved = sum(1 for k in pv if k not in vert_keys)
    lost_faces = sum(1 for f in pf if f not in face_keys)
    closed = sum(1 for e in se if edge_faces.get(e, 0) == 2)
    ic = 100.0 * closed / len(se) if se else 100.0

    ok = moved == 0 and lost_faces == 0 and ic == 100.0 and nm == 0
    return C.result_ok(
        object=obj.name,
        protected_verts_moved_or_missing=moved,
        protected_faces_changed=lost_faces,
        interface_completeness_pct=round(ic, 2),
        seam_edges_open=len(se) - closed,
        nonmanifold_edges_total=nm,
        result="PASS" if ok else "FAIL",
    )


def cleanup(obj_name):
    """Remove the snapshot text block and EDIT_* vertex groups (before export)."""
    obj = bpy.data.objects[obj_name]
    for n in ("EDIT_REGION", "EDIT_PROTECTED", "EDIT_BAND"):
        vg = obj.vertex_groups.get(n)
        if vg:
            obj.vertex_groups.remove(vg)
    txt = bpy.data.texts.get("EDIT_GUARD_" + obj.name)
    if txt:
        bpy.data.texts.remove(txt)
    return C.result_ok(object=obj.name, cleaned=True)


def run(args: dict) -> dict:
    name = args.get("object", "")
    ob = bpy.data.objects.get(name)
    if ob is None or ob.type != "MESH":
        return C.result_error(f"mesh object not found: {name}")
    mode = args.get("mode", "verify")
    if mode == "snapshot":
        return snapshot(name, args.get("region_group", "EDIT_REGION"), int(args.get("band_rings", 1)))
    if mode == "verify":
        res = verify(name)
        if args.get("project_dir") and res.get("ok"):
            res["written"] = C.write_json(
                os.path.join(args["project_dir"], "reports", f"local-edit-{ob.name}.json"), res)
        return res
    if mode == "cleanup":
        return cleanup(name)
    return C.result_error(f"unknown mode {mode}; use snapshot, verify or cleanup")
