"""Regression test for topology_metrics.py, local_edit_guard.py and mesh_metrics.py (topology, G2).

Builds procedural meshes in a temporary scene, so no assets are needed.
Run inside Blender: runpy.run_path(this)["run"]({}) → {"passed", "failed", "results"}.
"""
import os
import runpy

import bmesh
import bpy

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPTS = os.path.join(HERE, "..", "scripts", "blender")


def _make(name, build):
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    build(bm)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def _cube(bm):
    bmesh.ops.create_cube(bm, size=2)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=3, use_grid_fill=True)


def _broken(bm):
    _cube(bm)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY")            # small hole
    bm.faces.ensure_lookup_table()
    bm.faces[5].normal_flip()                                                 # mixed winding
    a, b, c = (bm.verts.new((x, 0, 0)) for x in (5, 6, 7))
    bm.faces.new((a, b, c))                                                   # zero-area face
    bm.edges.new((bm.verts.new((9, 0, 0)), bm.verts.new((9, 1, 0))))          # wire edge


def _grid(bm):
    bmesh.ops.create_grid(bm, x_segments=10, y_segments=10, size=5)


def run(args: dict) -> dict:
    topo = runpy.run_path(os.path.join(SCRIPTS, "topology_metrics.py"))["run"]
    guard = runpy.run_path(os.path.join(SCRIPTS, "local_edit_guard.py"))["run"]
    metrics = runpy.run_path(os.path.join(SCRIPTS, "mesh_metrics.py"))["run"]

    prev = bpy.context.window.scene if bpy.context.window else bpy.context.scene
    sc = bpy.data.scenes.new("_topology_tests")
    if bpy.context.window:
        bpy.context.window.scene = sc
    results, failed = {}, []

    def check(name, cond, detail):
        results[name] = {"ok": bool(cond), "detail": detail}
        if not cond:
            failed.append(name)

    try:
        clean = _make("T_Clean", _cube)
        r = topo({"object": clean.name, "budget": {"faces": 96}, "watertight": True})
        check("clean_cube_pass", r["ok"] and r["overall"] == "PASS" and r["budget"]["grade"] == "PASS",
              r.get("metrics"))
        r = topo({"object": clean.name, "budget": {"faces": 80}})
        check("budget_over_fails", r["budget"]["grade"] == "FAIL", r["budget"])
        r = topo({"object": clean.name, "budget": {"faces": 200}})
        check("budget_under_warns", r["budget"]["grade"] == "WARN", r["budget"])

        broken = _make("T_Broken", _broken)
        r = topo({"object": broken.name, "watertight": True})
        g = r["grades"]
        check("broken_detected",
              r["overall"] == "FAIL" and all(g[k] == "FAIL" for k in (
                  "nonmanifold_edge_pct", "zero_area_faces", "inconsistent_normal_edges",
                  "loose_elements", "small_holes_per_1k", "open_boundary")), g)

        r = metrics({"target": broken.name, "gate": "G2", "topology": {"watertight": True},
                     "thresholds": {"triangles_max": 10000}})
        fails = r["gate"]["failing"]
        check("g2_topology_fails", r["gate"]["status"] == "fail" and "zero_area_faces" in fails
              and "inconsistent_normal_edges" in fails and "open_boundary" in fails, fails)
        r = metrics({"target": clean.name, "gate": "G2", "topology": True,
                     "thresholds": {"triangles_max": 10000}})
        check("g2_topology_clean_no_topology_fail",
              not {"zero_area_faces", "inconsistent_normal_edges", "open_boundary"} & set(r["gate"]["failing"]),
              r["gate"]["failing"])

        grid = _make("T_Grid", _grid)
        region = [v.index for v in grid.data.vertices if abs(v.co.x) < 1.6 and abs(v.co.y) < 1.6]
        grid.vertex_groups.new(name="EDIT_REGION").add(region, 1.0, "REPLACE")
        snap = guard({"object": grid.name, "mode": "snapshot", "band_rings": 1})
        band_idx = grid.vertex_groups["EDIT_BAND"].index
        band = {v.index for v in grid.data.vertices if any(x.group == band_idx for x in v.groups)}
        check("snapshot_zones", snap["ok"] and snap["band_size"] > 0 and snap["seam_edges"] > 0, snap)

        for i in set(region) - band:
            grid.data.vertices[i].co.z += 1.0
        for i in band:
            grid.data.vertices[i].co.z += 0.3
        grid.data.update()
        r = guard({"object": grid.name, "mode": "verify"})
        check("local_edit_pass", r["result"] == "PASS" and r["interface_completeness_pct"] == 100.0, r)

        prot = next(v.index for v in grid.data.vertices if v.index not in region)
        grid.data.vertices[prot].co.z += 0.5
        grid.data.update()
        r = guard({"object": grid.name, "mode": "verify"})
        check("protected_move_fails", r["result"] == "FAIL" and r["protected_verts_moved_or_missing"] >= 1, r)
        grid.data.vertices[prot].co.z -= 0.5
        grid.data.update()

        bm = bmesh.new()
        bm.from_mesh(grid.data)
        bm.verts.ensure_lookup_table()
        seam_face = next(f for f in bm.faces if any(v.index in band for v in f.verts)
                         and any(v.index not in region for v in f.verts))
        bmesh.ops.delete(bm, geom=[seam_face], context="FACES_ONLY")
        bm.to_mesh(grid.data)
        bm.free()
        r = guard({"object": grid.name, "mode": "verify"})
        check("torn_seam_fails", r["result"] == "FAIL" and r["interface_completeness_pct"] < 100.0, r)

        r = guard({"object": grid.name, "mode": "cleanup"})
        check("cleanup", r["ok"] and "EDIT_BAND" not in grid.vertex_groups
              and not bpy.data.texts.get("EDIT_GUARD_" + grid.name), r)
    finally:
        for ob in list(sc.objects):
            me = ob.data
            bpy.data.objects.remove(ob)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)
        if bpy.context.window:
            bpy.context.window.scene = prev
        bpy.data.scenes.remove(sc)

    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
