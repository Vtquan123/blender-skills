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
vertices (with multiplicity), edges between protected vertices, oriented protected faces, seam
vertices, interface edges and pre-existing non-manifold edges / vertices in a text block (one record
per line, saved with the .blend; its name is kept in the object's "edit_guard_text" property so a
rename does not lose it). Matching uses local coordinates rounded to 5 decimals, so vertex indices
may change during the edit. Cost grows with the protected part: about 0.4 s / 0.8 s (snapshot /
verify, ~3 MB text) at 14k faces and about 7 s / 14 s (~50 MB text) at 210k faces. Run cleanup as
soon as verify passes so the text block does not stay in the saved .blend.

verify: result PASS only when
    - every protected coordinate still holds the same number of vertices (no move, removal, weld or
      split), edges between protected vertices are unchanged, protected faces are unchanged (same
      count, same winding),
    - no face made only of protected vertices was added, and no new face uses a protected vertex
      that was not on the seam (no extrusion or attachment inside the protected part),
    - interface completeness is 100 %: paper IC% (Sec. A.4) — an interface edge has exactly one
      preserved face and one face touching the region before the edit (pre-existing open borders
      excluded); it is complete when it still has its preserved face plus exactly one other face,
    - no new non-manifold edge or vertex appeared (ones present at snapshot are ignored).
New vertices far outside the region's bounding box (beyond one region diagonal or four average
edge lengths, whichever is larger) are reported as a warning, not a failure: edits that stretch or
grow the shape stay quiet, stray geometry far away is flagged. A band vertex moved
exactly onto a protected coordinate is indistinguishable from that protected vertex.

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

ROUND = 5          # decimal places used to match coordinates
LIST_MAX = 20      # how many offending items verify lists
BBOX_MARGIN = 1.0   # new verts beyond region bbox + one region diagonal -> warning


def _key(co):
    return (round(co.x, ROUND), round(co.y, ROUND), round(co.z, ROUND))


def _face_key(f):
    """Orientation-sensitive key: loop order rotated to start at the smallest coordinate."""
    ks = [_key(v.co) for v in f.verts]
    i = ks.index(min(ks))
    return tuple(ks[i:] + ks[:i])


def _edge_key(e):
    return tuple(sorted((_key(e.verts[0].co), _key(e.verts[1].co))))


def _nm_vert(v) -> bool:
    faces = list(v.link_faces)
    if len(faces) < 2:
        return False
    seen, stack = {faces[0]}, [faces[0]]
    while stack:
        f = stack.pop()
        for e in f.edges:
            if v in e.verts:
                for g in e.link_faces:
                    if g not in seen:
                        seen.add(g)
                        stack.append(g)
    return len(seen) != len(faces)


def _text_name(obj):
    return obj.get("edit_guard_text") or ("EDIT_GUARD_" + obj.name)


def _counter(items):
    c = {}
    for it in items:
        c[it] = c.get(it, 0) + 1
    return c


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
    sep = (",", ":")
    lines = [json.dumps(header, separators=sep)]
    for kind, items in records.items():
        lines.extend(json.dumps([kind, it], separators=sep) for it in items)
    name = _text_name(obj)
    txt = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    obj["edit_guard_text"] = txt.name
    txt.from_string("\n".join(lines))


def _read_snapshot(txt):
    lines = txt.as_string().split("\n")
    header = json.loads(lines[0])
    rec = {"pv": [], "pe": [], "pf": [], "sv": [], "ie": [], "nm": [], "nmv": []}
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
    prot_edges = [_edge_key(e) for e in bm.edges
                  if e.verts[0].index in protected and e.verts[1].index in protected]
    seam = sorted({_key(v.co) for i in protected for v in [bm.verts[i]]
                   if any(not preserved(f) for f in v.link_faces)})
    nmv = sorted({_key(v.co) for v in bm.verts if _nm_vert(v)})
    region_edges = [e.calc_length() for i in region for e in bm.verts[i].link_edges]
    avg_edge = sum(region_edges) / len(region_edges) if region_edges else 0.0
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
              "region_bbox": [lo, hi], "avg_edge": avg_edge, "version": 3}
    records = {"pv": [_key(bm.verts[i].co) for i in sorted(protected)], "pe": prot_edges,
               "pf": prot_faces, "sv": seam, "ie": interface, "nm": nm, "nmv": nmv}
    bm.free()

    _set_groups(obj, {"EDIT_PROTECTED": protected, "EDIT_BAND": band})
    _write_snapshot(obj, header, records)
    warnings = []
    if len(band) == len(region):
        warnings.append("core is empty: every region vertex is in the boundary band. Grow the region "
                        "(low-density meshes need a larger one) or use band_rings 0 for a pure move")
    return C.result_ok(object=obj.name, region_size=len(region), band_size=len(band),
                       core_size=len(region) - len(band), warnings=warnings,
                       protected_verts=len(records["pv"]), protected_faces=len(prot_faces),
                       protected_edges=len(prot_edges), seam_verts=len(seam),
                       interface_edges=len(interface), preexisting_nonmanifold_edges=len(nm),
                       preexisting_nonmanifold_verts=len(nmv), text_block=_text_name(obj))


def verify(obj_name):
    """Compare the current mesh with the snapshot. Returns PASS/FAIL with offending items."""
    obj = bpy.data.objects[obj_name]
    txt = bpy.data.texts.get(_text_name(obj))
    if not txt:
        return C.result_error("no snapshot: run mode snapshot first")
    header, rec = _read_snapshot(txt)
    if header.get("version", 0) < 3:
        return C.result_error("snapshot from an older guard version: run mode snapshot again")
    pv_count = _counter(_tup(k) for k in rec["pv"])
    pe_count = _counter(_tup(e) for e in rec["pe"])
    pf_count = _counter(_tup(f) for f in rec["pf"])
    seam = {_tup(k) for k in rec["sv"]}
    nm_before = {_tup(e) for e in rec["nm"]}
    nmv_before = {_tup(k) for k in rec["nmv"]}

    bm = _bm(obj)
    vert_count = _counter(_key(v.co) for v in bm.verts)
    face_list = [_face_key(f) for f in bm.faces]
    face_count = _counter(face_list)
    edge_faces = {}
    for e in bm.edges:
        edge_faces.setdefault(_edge_key(e), []).extend(_face_key(f) for f in e.link_faces)
    edge_count_now = _counter(_edge_key(e) for e in bm.edges
                              if _key(e.verts[0].co) in pv_count and _key(e.verts[1].co) in pv_count)
    nm_now = {_edge_key(e) for e in bm.edges if len(e.link_faces) > 2}
    nmv_now = {_key(v.co) for v in bm.verts if _nm_vert(v)}
    attached = sorted({fk for fk in face_list if fk not in pf_count
                       and any(c in pv_count and c not in seam for c in fk)})
    lo, hi = header["region_bbox"]
    diag = sum((h - l) ** 2 for h, l in zip(hi, lo)) ** 0.5
    m = max(BBOX_MARGIN * diag, 4.0 * header.get("avg_edge", 0.0)) + 10 ** -ROUND
    far = [k for k in vert_count if k not in pv_count
           and any(k[i] < lo[i] - m or k[i] > hi[i] + m for i in range(3))]
    bm.free()

    moved = sorted(k for k, n in pv_count.items() if vert_count.get(k, 0) != n)
    edges_changed = sorted(k for k in set(pe_count) | set(edge_count_now)
                           if pe_count.get(k, 0) != edge_count_now.get(k, 0))
    changed = sorted(f for f, n in pf_count.items() if face_count.get(f, 0) != n)
    added = sorted(fk for fk in face_count if fk not in pf_count and all(c in pv_count for c in fk))
    attached = [fk for fk in attached if fk not in added]
    open_ie = []
    for ek, fk in rec["ie"]:
        ek, fk = _tup(ek), _tup(fk)
        faces = edge_faces.get(ek, [])
        if not (len(faces) == 2 and faces.count(fk) == 1):
            open_ie.append(ek)
    n_ie = len(rec["ie"])
    ic = 100.0 * (n_ie - len(open_ie)) / n_ie if n_ie else 100.0
    new_nm = sorted(nm_now - nm_before)
    new_nmv = sorted(nmv_now - nmv_before)

    ok = not (moved or edges_changed or changed or added or attached or open_ie or new_nm or new_nmv)
    warnings = []
    if far:
        warnings.append(f"{len(far)} new vertices lie well outside the edit region's bounding box")
    return C.result_ok(
        object=obj.name,
        protected_verts_moved_or_missing=len(moved),
        protected_edges_changed=len(edges_changed),
        protected_faces_changed=len(changed),
        protected_faces_added=len(added),
        faces_attached_inside_protected=len(attached),
        interface_completeness_pct=round(ic, 2),
        interface_edges_open=len(open_ie),
        new_nonmanifold_edges=len(new_nm),
        new_nonmanifold_verts=len(new_nmv),
        examples={"moved_verts": moved[:LIST_MAX], "changed_edges": edges_changed[:LIST_MAX],
                  "changed_faces": changed[:LIST_MAX], "added_faces": added[:LIST_MAX],
                  "attached_faces": attached[:LIST_MAX], "open_interface_edges": open_ie[:LIST_MAX],
                  "new_nonmanifold_edges": new_nm[:LIST_MAX],
                  "new_nonmanifold_verts": new_nmv[:LIST_MAX]},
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
    txt = bpy.data.texts.get(_text_name(obj))
    if txt:
        bpy.data.texts.remove(txt)
    if "edit_guard_text" in obj:
        del obj["edit_guard_text"]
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
