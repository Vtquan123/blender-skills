"""Regression test for topology_metrics.py, local_edit_guard.py and mesh_metrics.py (topology, G2).

Builds procedural meshes in a temporary scene ("_topology_tests"), so no assets are needed; the
scene, its objects, meshes and snapshot texts are removed afterwards. Includes the cases found by
adversarial review: off-axis degenerate faces, holes sharing a vertex, bow-ties, low-poly cubes,
leaf cards, open-border seams, pre-existing wire edges, Edit Mode, flipped / added protected faces,
large-mesh snapshot speed.

Run inside Blender: runpy.run_path(this)["run"]({}) → {"passed", "failed", "results"}.
"""
import os
import runpy
import time

import bmesh
import bpy

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPTS = os.path.join(HERE, "..", "scripts", "blender")


def run(args: dict) -> dict:
    topo = runpy.run_path(os.path.join(SCRIPTS, "topology_metrics.py"))["run"]
    guard = runpy.run_path(os.path.join(SCRIPTS, "local_edit_guard.py"))["run"]
    metrics = runpy.run_path(os.path.join(SCRIPTS, "mesh_metrics.py"))["run"]

    win = bpy.context.window
    prev = win.scene if win else None
    sc = bpy.data.scenes.new("_topology_tests")
    if win:
        win.scene = sc
    results, failed = {}, []

    def check(name, cond, detail):
        results[name] = {"ok": bool(cond), "detail": detail}
        if not cond:
            failed.append(name)

    def make(name, build):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        build(bm)
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        sc.collection.objects.link(ob)
        return ob

    def cube(cuts):
        def b(bm):
            bmesh.ops.create_cube(bm, size=2)
            if cuts:
                bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
        return b

    def grid(n):
        return lambda bm: bmesh.ops.create_grid(bm, x_segments=n, y_segments=n, size=5)

    def group(ob, name, idx):
        vg = ob.vertex_groups.get(name) or ob.vertex_groups.new(name=name)
        if idx:
            vg.add(list(idx), 1.0, "REPLACE")
        return vg

    def members(ob, name):
        gi = ob.vertex_groups[name].index
        return {v.index for v in ob.data.vertices if any(g.group == gi for g in v.groups)}

    def center_region(ob, r=1.6):
        return [v.index for v in ob.data.vertices if abs(v.co.x) < r and abs(v.co.y) < r]

    def edit_mode(ob, on):
        if not win:
            return False
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode="EDIT" if on else "OBJECT")
        return True

    try:
        # ---------------- topology_metrics ----------------
        clean = make("T_Clean", cube(3))
        r = topo({"object": clean.name, "budget": {"faces": 96}, "watertight": True})
        check("clean_cube_pass", r["ok"] and r["overall"] == "PASS", r.get("grades"))
        r = topo({"object": clean.name, "budget": {"faces": 80}})
        check("budget_over_fails", r["budget"]["grade"] == "FAIL", r["budget"])
        r = topo({"object": clean.name, "budget": {"faces": 200}})
        check("budget_under_warns", r["budget"]["grade"] == "WARN", r["budget"])
        r = topo({"object": clean.name, "budget": {"faces": "96"}})
        check("budget_string_count", r["ok"] and r["budget"]["grade"] == "PASS", r.get("error"))
        r = topo({"object": clean.name, "budget": {"faces": 96, "tris": 192}})
        check("budget_two_units_error", not r["ok"], r.get("error"))
        r = topo({"object": clean.name, "thresholds": {"valence_irregular": 20}})
        check("threshold_unknown_key_error", not r["ok"], r.get("error"))
        r = topo({"object": clean.name, "thresholds": {"valence_irregular_pct": 20}})
        check("threshold_scalar_ok", r["ok"], r.get("error"))

        def broken(bm):
            cube(3)(bm)
            bm.faces.ensure_lookup_table()
            bmesh.ops.delete(bm, geom=[bm.faces[0]], context="FACES_ONLY")
            bm.faces.ensure_lookup_table()
            bm.faces[5].normal_flip()
            a, b, c = (bm.verts.new((x, 0, 0)) for x in (5, 6, 7))
            bm.faces.new((a, b, c))
            bm.edges.new((bm.verts.new((9, 0, 0)), bm.verts.new((9, 1, 0))))
        bro = make("T_Broken", broken)
        r = topo({"object": bro.name, "watertight": True})
        g = r["grades"]
        check("broken_detected", r["overall"] == "FAIL" and all(g[k] == "FAIL" for k in (
            "zero_area_faces", "inconsistent_normal_edges", "loose_elements",
            "small_holes_per_1k", "open_boundary")) and g["nonmanifold_edge_pct"] == "PASS", g)

        def offaxis(bm):
            cube(3)(bm)
            vs = [bm.verts.new(p) for p in ((0.1, 0.3, 0.7), (0.2, 0.6, 1.4), (0.3, 0.9, 2.1))]
            bm.faces.new(vs)
        r = topo({"object": make("T_OffAxis", offaxis).name})
        check("offaxis_degenerate_caught", r["metrics"]["zero_area_faces"] >= 1, r["metrics"])

        def shared_holes(bm):
            cube(9)(bm)
            bm.faces.ensure_lookup_table()
            top = sorted((f for f in bm.faces if f.normal.z > 0.9),
                         key=lambda f: (round(f.calc_center_median().x, 3), round(f.calc_center_median().y, 3)))
            cen = {(round(f.calc_center_median().x, 3), round(f.calc_center_median().y, 3)): f for f in top}
            xs = sorted({k[0] for k in cen})
            diag = [cen[(xs[i], xs[i])] for i in (3, 4, 5)]
            bmesh.ops.delete(bm, geom=diag, context="FACES_ONLY")
        r = topo({"object": make("T_SharedHoles", shared_holes).name, "watertight": True})
        check("shared_vertex_holes_caught", r["metrics"]["nonmanifold_verts"] >= 2
              and r["overall"] == "FAIL", r["metrics"])

        def bowtie(bm):
            a = bmesh.ops.create_cube(bm, size=1)["verts"]
            b = bmesh.ops.create_cube(bm, size=1)["verts"]
            hi = max(a, key=lambda v: sum(v.co))
            lo = min(b, key=lambda v: sum(v.co))
            d = hi.co - lo.co
            for v in b:
                v.co += d
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        r = topo({"object": make("T_Bowtie", bowtie).name, "watertight": True})
        check("bowtie_watertight_fails", r["grades"]["nonmanifold_verts"] == "FAIL"
              and r["grades"]["open_boundary"] == "PASS", r["grades"])

        r = topo({"object": make("T_LowPolyCube", cube(0)).name, "watertight": True})
        check("lowpoly_cube_passes", r["overall"] == "PASS"
              and r["grades"]["valence_irregular_pct"] == "N/A", r["grades"])

        def tri_cube(bm):
            cube(0)(bm)
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
        r = topo({"object": make("T_TriCube", tri_cube).name, "watertight": True})
        check("lowpoly_tri_cube_passes", r["overall"] == "PASS", r["grades"])

        def leaf(bm):
            vs = [bm.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))]
            bm.faces.new(vs)
        r = topo({"object": make("T_Leaf", leaf).name})
        check("leaf_card_not_fail", r["overall"] != "FAIL"
              and r["grades"]["small_holes_per_1k"] == "WARN", r["grades"])

        def fin(bm):
            vs = [bm.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1))]
            for k in (2, 3, 4):
                bm.faces.new((vs[0], vs[1], vs[k]))
        r = topo({"object": make("T_Fin", fin).name})
        check("nonmanifold_edge_caught", r["grades"]["nonmanifold_edge_pct"] == "FAIL", r["metrics"])

        em = make("T_EditMeasure", cube(1))
        if edit_mode(em, True):
            ebm = bmesh.from_edit_mesh(em.data)
            ebm.faces.ensure_lookup_table()
            bmesh.ops.delete(ebm, geom=[ebm.faces[0]], context="FACES_ONLY")
            bmesh.update_edit_mesh(em.data)
            r = topo({"object": em.name, "evaluated": False})
            edit_mode(em, False)
            check("edit_mode_not_stale", r["counts"]["faces"] == 23, r["counts"])

        # ---------------- mesh_metrics G2 + topology ----------------
        r = metrics({"target": bro.name, "gate": "G2", "topology": {"watertight": True},
                     "thresholds": {"triangles_max": 10000}})
        fails = r["gate"]["failing"]
        check("g2_topology_fails", r["gate"]["status"] == "fail" and {"zero_area_faces",
              "inconsistent_normal_edges", "open_boundary"} <= set(fails), fails)
        r = metrics({"target": clean.name, "gate": "G2", "topology": True,
                     "thresholds": {"triangles_max": 10000}})
        check("g2_clean_no_topology_fail", not {"zero_area_faces", "inconsistent_normal_edges",
              "nonmanifold_verts", "open_boundary", "topology_budget"} & set(r["gate"]["failing"]),
              r["gate"]["failing"])
        r = metrics({"target": clean.name, "gate": "G2", "topology": {"budget": {"faces": 80}},
                     "thresholds": {"triangles_max": 10000}})
        check("g2_topology_budget_fails", "topology_budget" in r["gate"]["failing"], r["gate"]["failing"])
        half = make("T_Half", cube(1))
        half.modifiers.new("Mirror", "MIRROR")
        r = metrics({"target": half.name, "gate": "G2", "topology": True,
                     "thresholds": {"triangles_max": 10000}})
        check("g2_topology_same_mesh_as_g2", r["topology"]["counts"]["tris"] == r["geometry"]["triangles"],
              {"topology_tris": r["topology"]["counts"]["tris"], "g2_tris": r["geometry"]["triangles"]})

        # ---------------- local_edit_guard ----------------
        gob = make("T_Grid", grid(10))
        region = center_region(gob)
        group(gob, "EDIT_REGION", region)
        snap = guard({"object": gob.name, "mode": "snapshot", "band_rings": 1})
        band = members(gob, "EDIT_BAND")
        check("snapshot_zones_exact", snap["ok"] and len(region) == 9 and len(band) == 8
              and band < set(region) and members(gob, "EDIT_PROTECTED") == set(range(len(gob.data.vertices))) - set(region),
              snap)
        r = guard({"object": gob.name, "mode": "verify"})
        check("no_edit_pass", r["result"] == "PASS", r)
        for i in set(region) - band:
            gob.data.vertices[i].co.z += 1.0
        for i in band:
            gob.data.vertices[i].co.z += 0.3
        gob.data.update()
        r = guard({"object": gob.name, "mode": "verify"})
        check("local_edit_pass", r["result"] == "PASS" and r["interface_completeness_pct"] == 100.0, r)

        prot = next(v.index for v in gob.data.vertices if v.index not in region)
        gob.data.vertices[prot].co.z += 0.5
        gob.data.update()
        r = guard({"object": gob.name, "mode": "verify"})
        check("protected_move_fails", r["result"] == "FAIL" and r["protected_verts_moved_or_missing"] >= 1
              and r["examples"]["moved_verts"], r)
        gob.data.vertices[prot].co.z -= 0.5
        gob.data.update()

        def edit_bm(ob, fn):
            bm = bmesh.new()
            bm.from_mesh(ob.data)
            bm.verts.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            fn(bm)
            bm.to_mesh(ob.data)
            bm.free()
            ob.data.update()

        def far_face(bm):
            return next(f for f in bm.faces if all(v.index not in region for v in f.verts)
                        and all(abs(v.co.x) > 3 for v in f.verts))

        edit_bm(gob, lambda bm: far_face(bm).normal_flip())
        r = guard({"object": gob.name, "mode": "verify"})
        check("flipped_protected_face_fails", r["result"] == "FAIL" and r["protected_faces_changed"] >= 1, r)
        edit_bm(gob, lambda bm: far_face(bm).normal_flip())
        r = guard({"object": gob.name, "mode": "verify"})
        check("flip_back_passes", r["result"] == "PASS", r)

        edit_bm(gob, lambda bm: bm.faces.new(list(far_face(bm).verts)[:3]))
        r = guard({"object": gob.name, "mode": "verify"})
        check("added_protected_face_fails", r["result"] == "FAIL" and r["protected_faces_added"] >= 1, r)

        gob2 = make("T_Grid2", grid(10))
        region2 = center_region(gob2)
        group(gob2, "EDIT_REGION", region2)
        guard({"object": gob2.name, "mode": "snapshot"})

        def tear(bm):
            f = next(f for f in bm.faces if any(v.index in region2 for v in f.verts)
                     and any(v.index not in region2 for v in f.verts))
            bmesh.ops.delete(bm, geom=[f], context="FACES_ONLY")
        edit_bm(gob2, tear)
        r = guard({"object": gob2.name, "mode": "verify"})
        check("torn_seam_fails", r["result"] == "FAIL" and r["interface_completeness_pct"] < 100.0
              and r["examples"]["open_interface_edges"], r)

        gob3 = make("T_Grid3", grid(10))
        far = [v.index for v in gob3.data.vertices if abs(v.co.x) < 1.6 and abs(v.co.y) < 1.6]
        group(gob3, "EDIT_REGION", far)
        guard({"object": gob3.name, "mode": "snapshot"})
        edit_bm(gob3, lambda bm: [bm.verts.new((40, 40, 40))])
        r = guard({"object": gob3.name, "mode": "verify"})
        check("far_new_geometry_warns_only", r["result"] == "PASS" and r["warnings"], r)

        border = make("T_Border", grid(10))
        corner = min(border.data.vertices, key=lambda v: (v.co.x, v.co.y)).co.copy()
        ring = sorted(border.data.vertices, key=lambda v: (v.co - corner).length)
        inner = next(v.index for v in ring if abs(v.co.x - corner.x) > 0.5 and abs(v.co.y - corner.y) > 0.5)
        group(border, "EDIT_REGION", [inner])
        guard({"object": border.name, "mode": "snapshot"})
        r = guard({"object": border.name, "mode": "verify"})
        check("open_border_seam_no_edit_pass", r["result"] == "PASS", r)

        wire = make("T_Wire", lambda bm: (grid(10)(bm), bm.edges.new(
            (bm.verts.new((9, 9, 0)), bm.verts.new((9, 9, 1))))))
        wire_nm = make("T_WireNM", fin)
        group(wire, "EDIT_REGION", center_region(wire))
        guard({"object": wire.name, "mode": "snapshot"})
        r = guard({"object": wire.name, "mode": "verify"})
        check("preexisting_wire_no_edit_pass", r["result"] == "PASS", r)
        group(wire_nm, "EDIT_REGION", [1])
        guard({"object": wire_nm.name, "mode": "snapshot"})
        r = guard({"object": wire_nm.name, "mode": "verify"})
        check("preexisting_nonmanifold_no_edit_pass", r["result"] == "PASS", r)

        eg = make("T_EditGrid", grid(10))
        if edit_mode(eg, True):
            ebm = bmesh.from_edit_mesh(eg.data)
            for v in ebm.verts:
                v.select = abs(v.co.x) < 1.6 and abs(v.co.y) < 1.6
            bmesh.update_edit_mesh(eg.data)
            s = guard({"object": eg.name, "mode": "snapshot"})
            r = guard({"object": eg.name, "mode": "verify"})
            edit_mode(eg, False)
            check("edit_mode_snapshot", s["ok"] and s["region_size"] == 9 and len(members(eg, "EDIT_BAND")) == 8
                  and r["result"] == "PASS", {"snapshot": s, "verify": r.get("result")})

        es = make("T_EmptyGroup", grid(10))
        group(es, "EDIT_REGION", [])
        for v in es.data.vertices:
            v.select = abs(v.co.x) < 1.6 and abs(v.co.y) < 1.6
        s = guard({"object": es.name, "mode": "snapshot"})
        check("empty_group_uses_selection", s["ok"] and s["region_size"] == 9, s)

        wm = make("T_WholeMesh", grid(4))
        group(wm, "EDIT_REGION", range(len(wm.data.vertices)))
        s = guard({"object": wm.name, "mode": "snapshot"})
        check("whole_mesh_region_error", not s["ok"], s)

        big = make("T_Big", grid(120))
        group(big, "EDIT_REGION", center_region(big, 0.5))
        t0 = time.time()
        s = guard({"object": big.name, "mode": "snapshot"})
        t1 = time.time()
        r = guard({"object": big.name, "mode": "verify"})
        t2 = time.time()
        check("large_mesh_fast", s["ok"] and r["result"] == "PASS" and t1 - t0 < 10 and t2 - t1 < 10,
              {"verts": len(big.data.vertices), "snapshot_s": round(t1 - t0, 2), "verify_s": round(t2 - t1, 2)})

        r = guard({"object": gob.name, "mode": "cleanup"})
        check("cleanup", r["ok"] and "EDIT_BAND" not in gob.vertex_groups
              and not bpy.data.texts.get("EDIT_GUARD_" + gob.name), r)
    finally:
        if bpy.context.object and bpy.context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for ob in list(sc.objects):
            me = ob.data
            txt = bpy.data.texts.get("EDIT_GUARD_" + ob.name)
            if txt:
                bpy.data.texts.remove(txt)
            bpy.data.objects.remove(ob)
            if me and me.users == 0:
                bpy.data.meshes.remove(me)
        if win:
            win.scene = prev
        bpy.data.scenes.remove(sc)

    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
