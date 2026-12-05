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
    results, failed, skipped = {}, [], []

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

    def edit_mode(ob, on, name=None):
        if not win:
            if name:
                skipped.append(name)
            return False
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode="EDIT" if on else "OBJECT")
        return True

    try:
        # ---------------- topology_metrics ----------------
        clean = make("T_Clean", cube(3))
        r = topo({"object": clean.name, "budget": {"faces": 96}, "watertight": True})
        check("clean_cube_pass", r["ok"] and r["overall"] == "PASS", r.get("grades"))
        check("valence_tolerates_one_off", r["metrics"]["valence_irregular_pct"] == 0.0,
              r["valence_histogram"])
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

        def two_holes(bm):
            cube(9)(bm)
            top = [f for f in bm.faces if f.normal.z > 0.9]
            cen = {(round(f.calc_center_median().x, 3), round(f.calc_center_median().y, 3)): f for f in top}
            xs = sorted({k[0] for k in cen})
            bmesh.ops.delete(bm, geom=[cen[(xs[4], xs[4])], cen[(xs[5], xs[5])]], context="FACES_ONLY")
        r = topo({"object": make("T_TwoHoles", two_holes).name, "watertight": True})
        check("holes_sharing_vertex_not_small_loop", r["counts"]["small_loops"] == 0
              and r["metrics"]["nonmanifold_verts"] == 1, r["counts"])

        def micro(bm):
            cube(3)(bm)
            vs = [bm.verts.new(p) for p in ((0.01, 0.01, 0.01), (0.01 + 1e-7, 0.01, 0.01),
                                            (0.01, 0.01 + 1e-7, 0.01))]
            bm.faces.new(vs)
        r = topo({"object": make("T_Micro", micro).name})
        check("micro_face_paper_rule", r["metrics"]["zero_area_faces"] == 1, r["metrics"])

        def wire_tail(bm):
            cube(3)(bm)
            bm.verts.ensure_lookup_table()
            bm.edges.new((bm.verts[0], bm.verts.new((5, 5, 5))))
        r = topo({"object": make("T_WireTail", wire_tail).name})
        check("wire_tail_is_loose_not_nm_vert", r["metrics"]["nonmanifold_verts"] == 0
              and r["metrics"]["loose_elements"] == 1, r["metrics"])
        r = topo({"object": "T_WireTail", "budget": {"verts": 98}, "budget_tol": 0})
        check("verts_budget_counts_face_verts", r["budget"]["grade"] == "PASS", r["budget"])

        sub = make("T_SubsurfNew", cube(0))
        sub.modifiers.new("Subsurf", "SUBSURF").levels = 1
        r = topo({"object": sub.name})
        check("new_object_evaluated", r["counts"]["faces"] == 24
              and not any("view layer" in n for n in r["notes"]), {"counts": r["counts"], "notes": r["notes"]})
        hidden = bpy.data.collections.new("_T_hidden")
        sc.collection.children.link(hidden)
        hid = make("T_Hidden", cube(0))
        sc.collection.objects.unlink(hid)
        hidden.objects.link(hid)
        hid.modifiers.new("Subsurf", "SUBSURF").levels = 1
        hidden.hide_viewport = True
        r = topo({"object": hid.name})
        check("hidden_collection_noted", r["counts"]["faces"] == 6
              and any("view layer" in n for n in r["notes"]), r["notes"])

        for name, budget in (("budget_scalar_error", 5000), ("budget_float_error", {"tris": 1.9}),
                             ("budget_bool_error", {"tris": True}), ("budget_zero_error", {"tris": 0})):
            r = topo({"object": clean.name, "budget": budget})
            check(name, not r["ok"], r.get("error"))
        r = topo({"object": clean.name, "thresholds": {"valence_irregular_pct": [30, 15]}})
        check("threshold_warn_above_fail_error", not r["ok"], r.get("error"))

        # profiles: same mesh, different model kinds
        def poles(bm):
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
            bmesh.ops.subdivide_edges(bm, edges=bm.edges[:10], cuts=1, use_grid_fill=True)
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
        pol = make("T_Poles", poles)
        base = topo({"object": pol.name})
        vi = base["metrics"]["valence_irregular_pct"]
        grades = {p: topo({"object": pol.name, "profile": p})["grades"]["valence_irregular_pct"]
                  for p in ("default", "print", "lowpoly", "deform", "hard_surface", "scan_raw")}
        check("profiles_change_valence_gate", 10 < vi < 35 and grades["print"] == "INFO"
              and grades["scan_raw"] == "INFO" and grades["lowpoly"] == "PASS"
              and grades["deform"] in ("WARN", "FAIL"), {"valence_pct": vi, "grades": grades})
        r = topo({"object": "T_Leaf", "profile": "print"})
        check("print_profile_watertight_default", r["watertight"] and r["grades"]["open_boundary"] == "FAIL", r["grades"])
        r = topo({"object": "T_Leaf", "profile": "print", "watertight": False})
        check("explicit_watertight_overrides_profile", not r["watertight"] and "open_boundary" not in r["grades"], r["grades"])
        r = topo({"object": pol.name, "profile": "lowpoly", "thresholds": {"valence_irregular_pct": [1, 2]}})
        check("thresholds_override_profile", r["thresholds"]["valence_irregular_pct"] == [1.0, 2.0]
              and r["grades"]["valence_irregular_pct"] == "FAIL", r["thresholds"]["valence_irregular_pct"])
        r = topo({"object": pol.name, "profile": "print"})
        check("profile_reported", r["profile"] == "print"
              and r["thresholds"]["zero_area_faces"] == [0.0, 0.0], r["thresholds"])
        def ngon_box(bm):
            bmesh.ops.create_cylinder(bm, cap_ends=True, segments=12, radius1=1, radius2=1, depth=2) \
                if hasattr(bmesh.ops, "create_cylinder") else \
                bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=1, radius2=1, depth=2)
            bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if not any(len(f.verts) > 4 for f in e.link_faces)],
                                      cuts=4, use_grid_fill=True)
        nb = make("T_NgonPrint", ngon_box)
        rd = topo({"object": nb.name})
        rp = topo({"object": nb.name, "profile": "print"})
        check("print_flow_metrics_advisory", rd["grades"]["ngon_pct"] == "FAIL" and rp["grades"]["ngon_pct"] == "INFO"
              and rp["overall"] == "PASS", {"default": rd["grades"], "print": rp["grades"]})
        r = metrics({"target": pol.name, "gate": "G2", "topology": {"profile": "print", "watertight": False},
                     "thresholds": {"triangles_max": 100000, "valence_irregular_pct_max": 1}})
        check("g2_info_not_gated", r["topology"]["metrics"]["valence_irregular_pct"] > 1
              and "valence_irregular_pct" not in r["gate"]["failing"], r["gate"])
        def few_quads(bm):
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0)
            f = [x for x in bm.faces][:12]
            bmesh.ops.join_triangles(bm, faces=f, angle_face_threshold=3.2, angle_shape_threshold=3.2)
        fq = make("T_FewQuads", few_quads)
        r = topo({"object": fq.name})
        check("few_quads_angle_na", 0 < r["counts"]["quad_faces"] < 20
              and r["grades"]["quad_angle_outlier_pct"] == "N/A", {"quads": r["counts"]["quad_faces"], "g": r["grades"]})
        r = topo({"object": pol.name, "profile": "nope"})
        check("unknown_profile_error", not r["ok"], r.get("error"))

        em = make("T_EditMeasure", cube(1))
        if edit_mode(em, True, "edit_mode_not_stale"):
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
        r = metrics({"target": "T_Bowtie", "gate": "G2", "topology": {"watertight": True},
                     "thresholds": {"triangles_max": 10000}})
        check("g2_nonmanifold_verts_gated", "nonmanifold_verts" in r["gate"]["failing"], r["gate"]["failing"])
        r = metrics({"target": "T_WireTail", "gate": "G2", "topology": True,
                     "thresholds": {"triangles_max": 10000}})
        check("g2_loose_gated", "loose_elements" in r["gate"]["failing"], r["gate"]["failing"])
        r = metrics({"target": "T_TriCube", "gate": "G2", "topology": {"watertight": True},
                     "thresholds": {"triangles_max": 10000, "valence_irregular_pct_max": 30}})
        check("g2_valence_na_not_failed", "valence_irregular_pct" not in r["gate"]["failing"], r["gate"])
        r = metrics({"target": "T_Leaf", "gate": "G2", "topology": True,
                     "thresholds": {"triangles_max": 10000, "small_holes_per_1k_max": 0}})
        check("g2_small_holes_open_not_failed", "small_holes_per_1k" not in r["gate"]["failing"], r["gate"])
        r = metrics({"target": "T_Broken", "gate": "G2", "topology": {"watertight": True},
                     "thresholds": {"triangles_max": 10000, "small_holes_per_1k_max": 0}})
        check("g2_small_holes_watertight_failed", "small_holes_per_1k" in r["gate"]["failing"], r["gate"]["failing"])
        r = metrics({"target": "T_Leaf", "gate": "G2", "topology": {"profile": "print"},
                     "thresholds": {"triangles_max": 10000}})
        check("g2_print_profile_watertight", "open_boundary" in r["gate"]["failing"], r["gate"]["failing"])
        r = metrics({"target": clean.name, "gate": "G2", "topology": {"budget": 5000},
                     "thresholds": {"triangles_max": 10000}})
        check("g2_bad_topology_args_not_fatal", r["ok"] and "geometry" in r
              and "topology_args" in r["gate"]["failing"], r.get("gate"))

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

        def corner_tri(bm):
            c = min(bm.verts, key=lambda v: (v.co.x, v.co.y))
            nb = [e.other_vert(c) for e in c.link_edges]
            bm.faces.new((c, nb[0], nb[1]))
        edit_bm(gob, corner_tri)
        r = guard({"object": gob.name, "mode": "verify"})
        check("added_protected_face_fails", r["result"] == "FAIL" and r["protected_faces_added"] == 1
              and r["new_nonmanifold_edges"] == 0 and r["new_nonmanifold_verts"] == 0, r)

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

        stretch = make("T_Stretch", grid(40))      # fine grid: the region diagonal sets the margin
        reg_s = center_region(stretch)
        group(stretch, "EDIT_REGION", reg_s)
        guard({"object": stretch.name, "mode": "snapshot"})
        band_s = members(stretch, "EDIT_BAND")
        for i in set(reg_s) - band_s:
            stretch.data.vertices[i].co.z += 2.5          # grow the shape well past the region
        stretch.data.update()
        r = guard({"object": stretch.name, "mode": "verify"})
        check("stretch_edit_no_far_warning", r["result"] == "PASS" and not r["warnings"], r)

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
        if edit_mode(eg, True, "edit_mode_snapshot"):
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

        ec = make("T_EmptyCore", grid(10))
        group(ec, "EDIT_REGION", [v.index for v in ec.data.vertices if abs(v.co.x) < 0.6 and abs(v.co.y) < 0.6])
        s = guard({"object": ec.name, "mode": "snapshot"})
        check("empty_core_warns", s["ok"] and s["core_size"] == 0 and s["warnings"], s)
        s = guard({"object": "T_Grid2", "mode": "snapshot"})
        check("nonempty_core_no_warning", s["ok"] and s["core_size"] == 1 and not s["warnings"], s)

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
        check("large_mesh_fast", s["ok"] and r["result"] == "PASS" and t1 - t0 < 2 and t2 - t1 < 3,
              {"verts": len(big.data.vertices), "snapshot_s": round(t1 - t0, 2), "verify_s": round(t2 - t1, 2)})

        def fresh(name, n=10, r_=1.6, rings=1):
            ob = make(name, grid(n))
            group(ob, "EDIT_REGION", center_region(ob, r_))
            guard({"object": ob.name, "mode": "snapshot", "band_rings": rings})
            return ob

        def interior_prot_edges(bm, reg):
            return [e for e in bm.edges if not e.is_boundary
                    and all(v.index not in reg and abs(v.co.x) > 3 for v in e.verts)][:6]

        def far_tri_grid(bm):
            grid(10)(bm)
            far = [f for f in bm.faces if all(2.5 < abs(v.co.x) < 4.9 and abs(v.co.y) < 4.9 for v in f.verts)][:4]
            bmesh.ops.triangulate(bm, faces=far)
        hole = make("T_HoleRefill", far_tri_grid)
        reg_h = set(center_region(hole))
        gone = []

        def punch(bm):
            t = next(f for f in bm.faces if len(f.verts) == 3)
            gone.extend(v.co.copy() for v in t.verts)
            bmesh.ops.delete(bm, geom=[t], context="FACES_ONLY")
        edit_bm(hole, punch)
        group(hole, "EDIT_REGION", reg_h)
        guard({"object": hole.name, "mode": "snapshot"})

        def refill_hole(bm):
            bm.faces.new([next(v for v in bm.verts if (v.co - c).length < 1e-6) for c in gone])
        edit_bm(hole, refill_hole)
        r = guard({"object": hole.name, "mode": "verify"})
        check("refilled_protected_hole_fails", r["result"] == "FAIL"
              and r["protected_faces_added"] == 1 and r["protected_edges_changed"] == 0, r)

        cwire = fresh("T_WireProt")
        reg_w = set(center_region(cwire))

        def wire_between(bm):
            far = sorted((v for v in bm.verts if v.index not in reg_w and abs(v.co.x) > 3),
                         key=lambda v: (v.co.x, v.co.y))
            bm.edges.new((far[0], far[-1]))
        edit_bm(cwire, wire_between)
        r = guard({"object": cwire.name, "mode": "verify"})
        check("new_edge_between_protected_fails", r["result"] == "FAIL" and r["protected_edges_changed"] == 1
              and r["protected_faces_added"] == 0 and r["faces_attached_inside_protected"] == 0, r)

        cic = fresh("T_DupInterface")
        reg_i = set(center_region(cic))

        swapped = []

        def swap_region_face_for_duplicate(bm):
            def kept(f):
                return all(v.index not in reg_i for v in f.verts)
            e = next(e for e in bm.edges if len(e.link_faces) == 2
                     and sum(kept(f) for f in e.link_faces) == 1)
            keep = next(f for f in e.link_faces if kept(f))
            swapped.append(sorted([[round(c, 5) for c in v.co] for v in e.verts]))
            other = next(f for f in e.link_faces if not kept(f))
            bmesh.ops.delete(bm, geom=[other], context="FACES_ONLY")
            bm.faces.new([bm.verts.new(v.co) for v in keep.verts])
        edit_bm(cic, swap_region_face_for_duplicate)
        r = guard({"object": cic.name, "mode": "verify"})
        check("duplicate_preserved_face_opens_interface", r["result"] == "FAIL"
              and swapped[0] in [sorted(list(map(list, e))) for e in r["examples"]["open_interface_edges"]],
              {"swapped": swapped, "open": r["examples"]["open_interface_edges"]})

        cs = fresh("T_Split")
        reg = set(center_region(cs))
        edit_bm(cs, lambda bm: bmesh.ops.split_edges(bm, edges=interior_prot_edges(bm, reg)))
        r = guard({"object": cs.name, "mode": "verify"})
        check("split_protected_edges_fails", r["result"] == "FAIL", r)

        cw = make("T_Weld", grid(10))
        reg = set(center_region(cw))
        edit_bm(cw, lambda bm: bmesh.ops.split_edges(bm, edges=interior_prot_edges(bm, reg)))
        group(cw, "EDIT_REGION", center_region(cw))
        guard({"object": cw.name, "mode": "snapshot"})
        edit_bm(cw, lambda bm: bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6))
        r = guard({"object": cw.name, "mode": "verify"})
        check("weld_protected_doubles_fails", r["result"] == "FAIL" and r["protected_verts_moved_or_missing"] > 0, r)

        ce = fresh("T_Extrude")

        def extrude_border(bm):
            e = next(e for e in bm.edges if e.is_boundary and all(abs(v.co.x) > 4.9 for v in e.verts))
            geom = bmesh.ops.extrude_edge_only(bm, edges=[e])["geom"]
            for v in geom:
                if isinstance(v, bmesh.types.BMVert):
                    v.co.z += 0.5
        edit_bm(ce, extrude_border)
        r = guard({"object": ce.name, "mode": "verify"})
        check("extrude_protected_border_fails", r["result"] == "FAIL" and r["faces_attached_inside_protected"] >= 1, r)

        cb = fresh("T_BowtieSeam")
        reg = set(center_region(cb))

        def bowtie_at_seam(bm):
            sv = next(v for v in bm.verts if v.index not in reg
                      and any(e.other_vert(v).index in reg for e in v.link_edges))
            a = bm.verts.new(sv.co + type(sv.co)((0, 0, 1)))
            b = bm.verts.new(sv.co + type(sv.co)((0.3, 0, 1)))
            bm.faces.new((sv, a, b))
        edit_bm(cb, bowtie_at_seam)
        r = guard({"object": cb.name, "mode": "verify"})
        check("bowtie_on_seam_vertex_fails", r["result"] == "FAIL" and r["new_nonmanifold_verts"] >= 1, r)

        cd = make("T_DupFace", grid(10))
        reg_d = set(center_region(cd))
        group(cd, "EDIT_REGION", reg_d)
        guard({"object": cd.name, "mode": "snapshot"})

        def dup_face(bm):
            f = next(f for f in bm.faces if all(v.index not in reg_d and abs(v.co.x) > 3 for v in f.verts))
            nv = [bm.verts.new(v.co) for v in f.verts]
            bm.faces.new(nv)
        edit_bm(cd, dup_face)
        r = guard({"object": cd.name, "mode": "verify"})
        check("duplicated_protected_face_fails", r["result"] == "FAIL" and r["protected_faces_changed"] >= 1, r)
        guard({"object": cd.name, "mode": "snapshot"})
        r = guard({"object": cd.name, "mode": "verify"})
        check("preexisting_duplicate_face_passes", r["result"] == "PASS", r)

        cr = fresh("T_RenameA")
        cr.name = "T_RenameB"
        r = guard({"object": cr.name, "mode": "verify"})
        c2 = guard({"object": cr.name, "mode": "cleanup"})
        check("rename_keeps_snapshot", r["ok"] and r["result"] == "PASS" and c2["ok"]
              and not any(t.name.startswith("EDIT_GUARD_T_Rename") for t in bpy.data.texts), r)

        b2 = make("T_Band2", grid(10))
        reg5 = center_region(b2, 2.8)
        group(b2, "EDIT_REGION", reg5)
        s2 = guard({"object": b2.name, "mode": "snapshot", "band_rings": 2})
        check("band_rings_two", s2["ok"] and len(reg5) == 25 and s2["band_size"] == 24, s2)

        ste = make("T_StaleEdit", grid(10))
        if edit_mode(ste, True, "edit_mode_regroup_no_stale"):
            ebm = bmesh.from_edit_mesh(ste.data)
            for v in ebm.verts:
                v.select = v.co.x < -1 and abs(v.co.y) < 1.6
            bmesh.update_edit_mesh(ste.data)
            guard({"object": ste.name, "mode": "snapshot"})
            for v in ebm.verts:
                v.select = v.co.x > 1 and abs(v.co.y) < 1.6
            bmesh.update_edit_mesh(ste.data)
            guard({"object": ste.name, "mode": "snapshot"})
            edit_mode(ste, False)
            band_now = members(ste, "EDIT_BAND")
            check("edit_mode_regroup_no_stale",
                  band_now and all(ste.data.vertices[i].co.x > 0 for i in band_now),
                  sorted(round(ste.data.vertices[i].co.x, 2) for i in band_now))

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
        for col in list(sc.collection.children):
            bpy.data.collections.remove(col)
        if win:
            win.scene = prev
        bpy.data.scenes.remove(sc)

    return {"passed": len(results) - len(failed), "failed": failed, "skipped": skipped,
            "results": results}
