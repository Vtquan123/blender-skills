"""Local edit guard: change one region of a mesh, prove the rest did not move.

Adapted from Kiln (arXiv 2611.37349): only the target region is regenerated, the protected region K
stays fixed, and a thin boundary band inside the region adapts so the seam closes. In the paper's
Tab. 4, regenerate-and-stitch kept 7.8 % of interface edges complete against 99.3 % for regional
editing. Guide: `.claude/skills/references/local-edit-protocol.md`.

Zones: protected (faces whose vertices are all outside the region: nothing changes) / band
(`band_rings` edge rings inside the region next to the protected part: may move to blend) /
core (free to rebuild).

args:
    object       (str, required)
    mode         (str, "verify")       snapshot | verify | cleanup
    region_group (str, "EDIT_REGION")  vertex group marking the region; missing or empty -> selection
    band_rings   (int, 1)              1 for small / hard-surface edits, 2 for organic blends
    project_dir  (str, optional)       verify: write reports/local-edit-<object>.json

snapshot: creates vertex groups EDIT_PROTECTED / EDIT_BAND (also in Edit Mode) and stores protected
vertices, oriented protected faces, interface edges and pre-existing non-manifold edges in text
block EDIT_GUARD_<object> (one record per line, saved with the .blend). Matching uses local
coordinates rounded to 5 decimals, so vertex indices may change during the edit.

verify: result PASS only when
    - no protected vertex moved or disappeared, no protected face changed or flipped,
    - no face made only of protected vertices was added,
    - interface completeness is 100 %: paper IC% (Sec. A.4) — an interface edge has exactly one
      preserved face and one face touching the region before the edit (pre-existing open borders
      excluded); it is complete when it still has its preserved face plus exactly one other face,
    - no new non-manifold edge appeared (edges that were non-manifold at snapshot are ignored).
New vertices far outside the region's bounding box are reported as a warning, not a failure.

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

ROUND = 5          # decimal places used to match coordinates
LIST_MAX = 20      # how many offending items verify lists
BBOX_MARGIN = 0.25  # new verts beyond region bbox + 25 % of its diagonal -> warning


def _key(co):
    return (round(co.x, ROUND), round(co.y, ROUND), round(co.z, ROUND))


def _face_key(f):
    """Orientation-sensitive key: loop order rotated to start at the smallest coordinate."""
    ks = [_key(v.co) for v in f.verts]
    i = ks.index(min(ks))
    return tuple(ks[i:] + ks[:i])


def _edge_key(e):
    return tuple(sorted((_key(e.verts[0].co), _key(e.verts[1].co))))


def _bm(obj):
    if obj.mode == "EDIT":
        obj.update_from_editmode()
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()
    return bm


def _set_groups(obj, groups: dict):
    """groups: name -> set of vertex indices. Works in Object and Edit Mode."""
    vgs = {}
    for name in groups:
        vgs[name] = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        bm.verts.ensure_lookup_table()
        deform = bm.verts.layers.deform.verify()
        for name, idx in groups.items():
            gi = vgs[name].index
            for v in bm.verts:
                d = v[deform]
                if v.index in idx:
                    d[gi] = 1.0
                elif gi in d:
                    del d[gi]
        bmesh.update_edit_mesh(obj.data)
    else:
        n = len(obj.data.vertices)
        for name, idx in groups.items():
            vgs[name].remove(list(range(n)))
            if idx:
                vgs[name].add(list(idx), 1.0, "REPLACE")


def _region(obj, bm, region_group):
    vg = obj.vertex_groups.get(region_group)
    region = set()
    if vg:
        if obj.mode == "EDIT":
            deform = bm.verts.layers.deform.active
            if deform is not None:
                region = {v.index for v in bm.verts if v[deform].get(vg.index, 0.0) > 0.0}
        else:
            for v in obj.data.vertices:
                if any(g.group == vg.index and g.weight > 0 for g in v.groups):
                    region.add(v.index)
    if not region:
        region = {v.index for v in bm.verts if v.select}
    return region


def _write_snapshot(obj, header: dict, records: dict):
    lines = [json.dumps(header)]
    for kind, items in records.items():
        lines.extend(json.dumps([kind, it]) for it in items)
    txt = bpy.data.texts.get("EDIT_GUARD_" + obj.name) or bpy.data.texts.new("EDIT_GUARD_" + obj.name)
    txt.from_string("\n".join(lines))


def _read_snapshot(txt):
    lines = txt.as_string().split("\n")
    header = json.loads(lines[0])
    rec = {"pv": [], "pf": [], "ie": [], "nm": []}
    for ln in lines[1:]:
        if ln:
            kind, it = json.loads(ln)
            rec[kind].append(it)
    return header, rec


def _tup(x):
    return tuple(_tup(i) for i in x) if isinstance(x, list) else x


def snapshot(obj_name, region_group="EDIT_REGION", band_rings=1):
    """Record protected geometry. Region = vertex group (if non-empty), else current selection."""
    obj = bpy.data.objects[obj_name]
    bm = _bm(obj)
    region = _region(obj, bm, region_group)
    if not region:
        bm.free()
        return C.result_error("empty region: assign vertex group EDIT_REGION or select vertices")
    protected = {v.index for v in bm.verts} - region
    if not protected:
        bm.free()
        return C.result_error("region covers the whole mesh: nothing to protect")

    band, frontier = set(), set(protected)
    for _ in range(max(0, band_rings)):
        nxt = set()
        for i in frontier:
            for e in bm.verts[i].link_edges:
                j = e.other_vert(bm.verts[i]).index
                if j in region and j not in band:
                    nxt.add(j)
        band |= nxt
        frontier = nxt

    def preserved(f):
        return all(v.index in protected for v in f.verts)

    prot_faces = [_face_key(f) for f in bm.faces if preserved(f)]
    interface = []
    for e in bm.edges:
        lf = list(e.link_faces)
        if len(lf) == 2 and sum(preserved(f) for f in lf) == 1:
            pf = next(f for f in lf if preserved(f))
            interface.append([_edge_key(e), _face_key(pf)])
    nm = [_edge_key(e) for e in bm.edges if len(e.link_faces) > 2]

    rco = [bm.verts[i].co for i in region]
    lo = [min(c[k] for c in rco) for k in range(3)]
    hi = [max(c[k] for c in rco) for k in range(3)]
    header = {"object": obj.name, "region_size": len(region), "band_size": len(band),
              "region_bbox": [lo, hi], "version": 2}
    records = {"pv": [_key(bm.verts[i].co) for i in sorted(protected)],
               "pf": prot_faces, "ie": interface, "nm": nm}
    bm.free()

    _set_groups(obj, {"EDIT_PROTECTED": protected, "EDIT_BAND": band})
    _write_snapshot(obj, header, records)
    return C.result_ok(object=obj.name, region_size=len(region), band_size=len(band),
                       protected_verts=len(records["pv"]), protected_faces=len(prot_faces),
                       interface_edges=len(interface), preexisting_nonmanifold_edges=len(nm))


def verify(obj_name):
    """Compare the current mesh with the snapshot. Returns PASS/FAIL with offending items."""
    obj = bpy.data.objects[obj_name]
    txt = bpy.data.texts.get("EDIT_GUARD_" + obj.name)
    if not txt:
        return C.result_error("no snapshot: run mode snapshot first")
    header, rec = _read_snapshot(txt)
    pv = {_tup(k) for k in rec["pv"]}
    pf = {_tup(f) for f in rec["pf"]}
    nm_before = {_tup(e) for e in rec["nm"]}

    bm = _bm(obj)
    vert_keys = {_key(v.co) for v in bm.verts}
    face_keys = {}
    for f in bm.faces:
        face_keys[_face_key(f)] = face_keys.get(_face_key(f), 0) + 1
    edge_faces = {}
    for e in bm.edges:
        edge_faces[_edge_key(e)] = [_face_key(f) for f in e.link_faces]
    nm_now = {_edge_key(e) for e in bm.edges if len(e.link_faces) > 2}
    added = [fk for fk in face_keys if fk not in pf and all(c in pv for c in fk)]
    lo, hi = header["region_bbox"]
    diag = sum((h - l) ** 2 for h, l in zip(hi, lo)) ** 0.5
    m = BBOX_MARGIN * diag + 10 ** -ROUND
    far = [k for k in vert_keys if k not in pv
           and any(k[i] < lo[i] - m or k[i] > hi[i] + m for i in range(3))]
    bm.free()

    moved = [k for k in pv if k not in vert_keys]
    changed = [f for f in pf if face_keys.get(f, 0) != 1]
    open_ie = []
    for ek, fk in rec["ie"]:
        ek, fk = _tup(ek), _tup(fk)
        faces = edge_faces.get(ek, [])
        if not (len(faces) == 2 and faces.count(fk) == 1):
            open_ie.append(ek)
    n_ie = len(rec["ie"])
    ic = 100.0 * (n_ie - len(open_ie)) / n_ie if n_ie else 100.0
    new_nm = sorted(nm_now - nm_before)

    ok = not moved and not changed and not added and not open_ie and not new_nm
    warnings = []
    if far:
        warnings.append(f"{len(far)} new vertices lie well outside the edit region's bounding box")
    return C.result_ok(
        object=obj.name,
        protected_verts_moved_or_missing=len(moved),
        protected_faces_changed=len(changed),
        protected_faces_added=len(added),
        interface_completeness_pct=round(ic, 2),
        interface_edges_open=len(open_ie),
        new_nonmanifold_edges=len(new_nm),
        examples={"moved_verts": moved[:LIST_MAX], "changed_faces": changed[:LIST_MAX],
                  "added_faces": added[:LIST_MAX], "open_interface_edges": open_ie[:LIST_MAX],
                  "new_nonmanifold_edges": new_nm[:LIST_MAX]},
        warnings=warnings,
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
