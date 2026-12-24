"""Regression test for parts_spec.py, assembly_check.py (gates G1a, G2a), project_init.py --from-reference and the scene
name returned by intake.py.

Builds procedural meshes in a temporary scene ("_assembly_tests") and files in a temporary folder; everything is removed
afterwards. Run inside Blender: runpy.run_path(this)["run"]({}) → {"passed", "failed", "results"}.
"""
import contextlib
import copy
import io
import json
import os
import runpy
import shutil
import tempfile

import bmesh
import bpy
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
PROD = os.path.join(HERE, "..")
SCRIPTS = os.path.join(PROD, "scripts")


def run(args: dict) -> dict:
    ns = runpy.run_path(os.path.join(SCRIPTS, "blender", "assembly_check.py"))
    check, S, C = ns["run"], ns["S"], ns["C"]
    tmp = tempfile.mkdtemp(prefix="assembly_tests_")
    results, failed = {}, []

    def ok(name, cond, detail=None):
        results[name] = {"ok": bool(cond), "detail": detail}
        if not cond:
            failed.append(name)

    meshes_before = set(bpy.data.meshes)
    win = bpy.context.window
    prev = win.scene if win else None
    sc = bpy.data.scenes.new("_assembly_tests")
    if win:
        win.scene = sc

    def mesh(name, build, matrix=None):
        old = bpy.data.objects.get(name)
        if old:
            bpy.data.objects.remove(old)
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        build(bm)
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        sc.collection.objects.link(ob)
        if matrix:
            ob.matrix_world = matrix
        return ob

    def box(size, center, rot=None):
        m = Matrix.Translation(center) @ (rot or Matrix()) @ Matrix.Diagonal((*size, 1))
        return lambda bm: bmesh.ops.create_cube(bm, size=1, matrix=m)

    def both(*builds):
        return lambda bm: [b(bm) for b in builds]

    def spec(parts, **kw):
        d = {"unit": "mm", "size": None, "tolerance": {"size": 0.5, "position": 0.5, "gap": 0.1},
             "budget": {"triangles": 5000}, "parts": parts}
        d.update(kw)
        return d

    def part(pid, size, center, attach=None, **kw):
        return {"id": pid, "size": size, "center": center, "attach": attach, **kw}

    def to(pid, joint, **kw):
        return {"to": pid, "joint": joint, **kw}

    def measure(data, **kw):
        path = os.path.join(tmp, "parts.json")
        json.dump(data, open(path, "w"))
        return check({"parts_file": path, **kw})

    def problems(r, pid):
        return r["parts"][pid]["problems"] if r.get("ok") else r

    def near(v, want, tol=0.01):
        return v is not None and abs(v - want) <= tol

    try:
        # ------------------------------------------------------------------ parts list alone
        tpl = json.load(open(os.path.join(PROD, "templates", "parts.json")))
        ok("template_marked_as_example", any("example" in e for e in S.validate(tpl)["errors"]))
        tpl["notes"] = ""
        v = S.validate(tpl)
        ok("template_valid", not v["errors"] and not v["warnings"] and not v["unknown"], v["errors"] + v["warnings"])

        def errs(change):
            d = copy.deepcopy(tpl)
            change(d)
            return S.validate(d)

        def has(name, change, text, key="errors"):
            r = errs(change)[key]
            ok(name, any(text in e for e in r), r)

        has("gap_found_before_modelling", lambda d: d["parts"][1].update(size=[4, 4, 35], center=[-16, -16, 17.5]),
            "leave a 5 cm gap")
        has("size_mismatch_found", lambda d: d.update(size=[40, 40, 50]), "size.Z is 50 cm but the parts span 45 cm")
        has("loop", lambda d: (d["parts"][1]["attach"].update(to="leg_fr"), d["parts"][2]["attach"].update(to="leg_fl")),
            "never reaches the root")
        has("two_roots", lambda d: d["parts"][1].update(attach=None), "exactly one root")
        has("unknown_parent", lambda d: d["parts"][1].update(attach=[to("seat", "touch"), to("nope", "touch")]), "unknown part 'nope'")
        has("duplicate_id", lambda d: d["parts"][1].update(id="seat"), "duplicate id")
        has("shared_object", lambda d: d["parts"][1].update(object="SM_Stool_Seat"), "already belongs")
        has("attach_missing", lambda d: d["parts"][1].pop("attach"), "attach is missing")
        has("bad_unit", lambda d: d.update(unit="inch"), "unit must be")
        has("bad_unit_type", lambda d: d.update(unit=["cm"]), "unit must be")
        has("negative_size", lambda d: d["parts"][0].update(size=[40, -1, 5]), "seat.size.Y")
        has("text_number", lambda d: d["parts"][0].update(size=[40, "40", 5]), "seat.size.Y")
        has("nan", lambda d: d["parts"][0].update(center=[0, float("nan"), 5]), "seat.center.Y")
        has("bad_joint", lambda d: d["parts"][1]["attach"].update(joint="glue"), "leg_fl.attach")
        has("tolerance_typo", lambda d: d["tolerance"].update(gaps=1), "tolerance.gaps")
        has("overlap_needs_common_volume", lambda d: d["parts"][1]["attach"].update(joint="overlap"), "boxes share 0 cm")
        has("clearance_without_gap_is_unknown", lambda d: d["parts"][1].update(attach=to("seat", "clearance")),
            "leg_fl.attach.gap", "unknown")
        has("null_is_unknown", lambda d: d["parts"][1].update(size=[4, None, 40]), "leg_fl.size.Y", "unknown")
        has("no_tolerance_only_warns", lambda d: (d["tolerance"].update(gap=None),
                                                  d["parts"][1].update(size=[4, 4, 35], center=[-16, -16, 17.5])),
            "tolerance not set", "warnings")
        ok("garbage_does_not_raise", all(S.validate(x)["errors"] for x in
                                         ([], {}, {"parts": 3}, {"parts": [1, {}]}, {"unit": "mm", "parts": [],
                                                                                      "tolerance": 3, "budget": 4})))

        # ------------------------------------------------------------------ joints (metres in Blender, mm in the list)
        seat = part("seat", [450, 450, 40], [0, 0, 450])
        leg = part("leg", [40, 40, 430], [200, 200, 215], to("seat", "touch"))
        mesh("seat", box((.45, .45, .04), (0, 0, .45)))
        mesh("leg", box((.04, .04, .43), (.2, .2, .215)))
        r = measure(spec([seat, leg]))
        ok("touch_ok", r["ok"] and not r["gate"]["failing"] and near(r["parts"]["leg"]["joints"][0]["gap"], 0), r)
        ok("not_approved_needs_review", r["status"] == "needs_review", r["gate"]["notes"])
        mesh("leg", box((.04, .04, .38), (.2, .2, .19)))
        r = measure(spec([seat, leg]))
        ok("leg_floats_50mm", r["status"] == "fail" and near(r["parts"]["leg"]["joints"][0]["gap"], 50)
           and any("floats" in p for p in problems(r, "leg")), problems(r, "leg"))
        ok("size_and_position_reported", any("size.Z 380" in p for p in problems(r, "leg"))
           and any("center.Z 190" in p for p in problems(r, "leg")), problems(r, "leg"))
        mesh("leg", box((.04, .04, .43), (.2, .2, .235)))
        r = measure(spec([seat, leg]))
        ok("leg_sinks_20mm", any("sinks" in p for p in problems(r, "leg"))
           and near(r["parts"]["leg"]["joints"][0]["penetration"], 20, 0.5), r["parts"]["leg"])

        # crossed bars: closest points lie on two edges / surfaces cross without any vertex inside
        rot = Matrix.Rotation(0.7854, 4, "X")
        mesh("a", box((1, .1, .1), (0, 0, 0), rot))
        mesh("b", box((.1, 1, .1), (0, 0, .5), Matrix.Rotation(0.7854, 4, "Y")))
        bars = [part("a", [None] * 3, [None] * 3), part("b", [None] * 3, [None] * 3, to("a", "touch"))]
        r = measure(spec(bars))
        ok("edge_to_edge_gap", near(r["parts"]["b"]["joints"][0]["gap"], 500 - 2 * 70.711, 0.05), r["parts"]["b"])
        mesh("a", box((1, .1, .1), (0, 0, 0)))
        mesh("b", box((.1, 1, .1), (0, 0, .05)))
        bars[1]["attach"] = to("a", "overlap", depth=40)
        r = measure(spec(bars))
        ok("crossed_bars_overlap", not r["gate"]["failing"] and near(r["parts"]["b"]["joints"][0]["penetration"], 50, 1.5), r["parts"]["b"])   # sampled
        mesh("b", box((.1, 1, .1), (0, 0, .09)))
        ok("overlap_too_shallow", any("instead of at least" in p for p in problems(measure(spec(bars)), "b")))
        mesh("b", box((.1, 1, .1), (0, 0, .1)))
        ok("overlap_only_touches", any("only touches" in p for p in problems(measure(spec(bars)), "b")))
        mesh("b", box((.1, 1, .1), (0, 0, .2)))
        ok("overlap_floats", any("floats" in p for p in problems(measure(spec(bars)), "b")))
        mesh("b", box((.02, .02, .02), (0, 0, 0)))
        bars[1]["attach"] = to("a", "touch")
        ok("part_buried_inside", any("sinks" in p for p in problems(measure(spec(bars)), "b")))

        # a rail between two posts: a small gap at the far end is inside the size tolerance, only the joint shows it
        mesh("p1", box((.04, .04, .4), (-.2, 0, .2)))
        mesh("p2", box((.04, .04, .4), (.2, 0, .2)))
        mesh("rail", box((.3597, .02, .05), (-.00015, 0, .2)))
        posts = [part("p1", [40, 40, 400], [-200, 0, 200]), part("p2", None, None, to("rail", "touch"))]
        rail = part("rail", [360, 20, 50], [0, 0, 200], to("p1", "touch"))
        ok("two_joints_far_end", problems(measure(spec(posts + [rail])), "p2") == ["floats 0.3 mm from rail"])
        posts[1]["attach"] = to("p1", "clearance", gap=360)
        rail["attach"] = [to("p1", "touch"), to("p2", "touch")]
        r = measure(spec(posts + [rail]))
        ok("attach_list", problems(r, "rail") == ["floats 0.3 mm from p2"] and len(r["parts"]["rail"]["joints"]) == 2,
           r["parts"]["rail"])
        rail["attach"].append(to("p1", "touch"))
        ok("attach_listed_twice", any("listed twice" in e for e in S.validate(spec(posts + [rail]))["errors"]))

        # parts that collide without a listed joint: a knob whose position in the list is wrong
        mesh("panel", box((.3, .02, .1), (0, 0, 0)))
        mesh("screen", box((.1, .01, .05), (0, -.015, 0)))
        mesh("knob", box((.04, .02, .04), (.05, -.02, 0)))
        face = [part("panel", None, None), part("screen", None, None, to("panel", "touch")), part("knob", None, None, to("panel", "touch"))]
        r = measure(spec(face))
        ok("unlisted_collision", any("into knob, no joint is listed" in p for p in problems(r, "screen"))
           and r["gate"]["metrics"]["unlisted_overlaps"] == 1, r["gate"])
        face[2]["attach"] = [to("panel", "touch"), to("screen", "overlap")]
        ok("listed_collision_allowed", not measure(spec(face))["gate"]["failing"])
        mesh("knob", box((.04, .02, .04), (.07, -.02, 0)))
        face[2]["attach"] = to("panel", "touch")
        ok("neighbours_that_touch_are_fine", not measure(spec(face))["gate"]["failing"])

        # print fit: ring (hole radius 5.2 mm) around a pin (radius 5 mm), 1 Blender unit = 1 mm
        def tube(bm, ri=5.2, ro=8.0, h=10.0, n=64):
            from math import cos, sin, tau
            rings = [[bm.verts.new((rad * cos(tau * i / n), rad * sin(tau * i / n), z)) for i in range(n)]
                     for rad, z in ((ro, 0), (ro, h), (ri, h), (ri, 0))]
            for k in range(4):
                p, q = rings[k], rings[(k + 1) % 4]
                for i in range(n):
                    j = (i + 1) % n
                    bm.faces.new((p[i], p[j], q[j], q[i]))

        def pin(rad, x=0.0):
            return lambda bm: bmesh.ops.create_cone(bm, cap_ends=True, segments=64, radius1=rad, radius2=rad, depth=14,
                                                    matrix=Matrix.Translation((x, 0, 5)))
        ring_pin = [part("ring", [16, 16, 10], [0, 0, 5]), part("pin", None, None, to("ring", "clearance", gap=0.2))]
        fit = spec(ring_pin, blender_unit_m=0.001, tolerance={"size": 0.1, "position": 0.1, "gap": 0.05})
        mesh("ring", tube)
        mesh("pin", pin(5.0))
        r = measure(fit)
        ok("clearance_ok", not r["gate"]["failing"] and near(r["parts"]["pin"]["joints"][0]["gap"], 0.2, 0.011), r["parts"]["pin"])
        mesh("pin", pin(5.1))
        ok("clearance_too_tight", any("clearance to ring" in p for p in problems(measure(fit), "pin")))
        mesh("pin", pin(5.0, 0.5))
        ok("clearance_collides", any("sinks" in p for p in problems(measure(fit), "pin")))

        # ------------------------------------------------------------------ shape handling
        plain = part("p", None, None)
        mesh("p", both(box((.1, .1, .1), (0, 0, 0)), box((.02, .02, .02), (0, 0, .2))))
        ok("floating_piece_inside_part", problems(measure(spec([plain])), "p") == ["1 floating piece(s) inside the part"])
        mesh("p", both(box((.1, .1, .1), (0, 0, 0)), box((.02, .02, .1), (0, 0, .08))))
        r = measure(spec([plain]))
        ok("pieces_that_cross_are_connected", r["parts"]["p"]["floating"] == 0 and r["parts"]["p"]["shells"] == 2, r["parts"]["p"])
        mesh("p", both(box((.1, .1, .1), (0, 0, 0)), box((.02, .02, .02), (0, 0, 0))))
        ok("piece_buried_in_solid_is_connected", measure(spec([plain]))["parts"]["p"]["floating"] == 0)
        ob = mesh("p", box((.1, .1, .1), (0, 0, 0)), Matrix.Translation((3, 0, 0)) @ Matrix.Diagonal((2, 1, 1, 1)))
        r = measure(spec([plain]))
        ok("object_transform_used", r["parts"]["p"]["size"] == [200, 100, 100] and r["parts"]["p"]["center"] == [3000, 0, 0],
           r["parts"]["p"])
        ob.modifiers.new("A", "ARRAY").count = 2
        ok("modifiers_used", measure(spec([plain]))["parts"]["p"]["size"][0] == 400
           and measure(spec([plain]), evaluated=False)["parts"]["p"]["size"][0] == 200)

        def split(bm):
            box((.45, .45, .04), (0, 0, .45))(bm)
            bmesh.ops.split_edges(bm, edges=bm.edges[:])
        mesh("seat", split)
        mesh("leg", box((.04, .04, .43), (.2, .2, .235)))
        r = measure(spec([seat, leg]))
        ok("uv_split_mesh_counts_as_closed", r["parts"]["seat"]["closed"] and r["parts"]["seat"]["shells"] == 1
           and r["parts"]["leg"]["joints"][0]["penetration"], r["parts"])
        mesh("seat", lambda bm: bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=.225,
                                                      matrix=Matrix.Translation((0, 0, .43))))
        mesh("leg", box((.04, .04, .43), (.2, .2, .215)))
        r = measure(spec([part("seat", None, None), leg]))
        ok("open_mesh_not_judged", r["parts"]["leg"]["joints"][0]["penetration"] is None and not r["gate"]["failing"]
           and "leg.penetration" in " ".join(r["gate"]["notes"]), r["gate"])

        plane = lambda m: lambda bm: bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=.5, matrix=m)
        mesh("a", plane(Matrix()))
        mesh("b", plane(Matrix.Translation((.1, 0, .1)) @ Matrix.Rotation(1.5708, 4, "X") @ Matrix.Scale(.5, 4)))
        r = measure(spec([part("a", None, None), part("b", None, None, to("a", "overlap"))]))
        ok("open_surfaces_that_cross", r["parts"]["b"]["joints"][0]["gap"] == 0 and not r["gate"]["failing"], r["parts"]["b"])

        # ------------------------------------------------------------------ gate logic
        mesh("seat", box((.45, .45, .04), (0, 0, .45)))
        r = measure(spec([seat, leg], budget={"triangles": 20}))
        ok("triangle_budget", any("24 triangles, budget 20" in f for f in r["gate"]["failing"]), r["gate"]["failing"])
        r = measure(spec([seat, leg], tolerance={}))
        ok("no_tolerance_not_judged", r["status"] == "needs_review" and not r["gate"]["failing"], r["gate"])
        r = measure(spec([seat, leg, part("back", [1, 1, 1], [0, 0, 470.5], to("seat", "touch"))]))
        ok("missing_object_fails", "back: missing object" in r["gate"]["failing"], r["gate"]["failing"])
        bad = measure(spec([seat, seat]))
        ok("invalid_list_refused", not bad["ok"] and bad["errors"], bad)
        ok("no_args", not check({})["ok"])
        n0 = (len(bpy.data.objects), len(bpy.data.meshes))
        measure(spec([seat, leg]))
        ok("scene_unchanged", n0 == (len(bpy.data.objects), len(bpy.data.meshes)))

        # ------------------------------------------------------------------ one joined mesh, no parts list
        legs = [(x, y) for x in (-.2, .2) for y in (-.2, .2)]
        mesh("chair", both(box((.45, .45, .04), (0, 0, .45)), *[box((.04, .04, .38), (x, y, .19)) for x, y in legs]))
        r = check({"objects": ["chair"]})
        ok("joined_chair_floats", r["status"] == "fail" and r["assembly"]["floating"] == 4, r)
        mesh("chair", both(box((.45, .45, .04), (0, 0, .45)), *[box((.04, .04, .43), (x, y, .215)) for x, y in legs]))
        r = check({"objects": ["chair"]})
        ok("joined_chair_ok", r["status"] == "pass", r)
        mesh("far", box((.1, .1, .1), (0, 0, 0)), Matrix.Translation((5000, 5000, 0)))
        mesh("far2", box((.1, .1, .1), (0, 0, .1)), Matrix.Translation((5000, 5000, 0)))
        ok("far_from_origin", check({"objects": ["far", "far2"], "contact_tol_m": 0.001})["status"] == "pass")
        ok("missing_mesh_error", not check({"objects": ["nope"]})["ok"])

        # ------------------------------------------------------------------ project: init → G1a → approve → G2a
        ref = os.path.join(tmp, "side.png")
        open(ref, "wb").write(b"png")
        init = runpy.run_path(os.path.join(SCRIPTS, "project_init.py"))["main"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            init(["--workspace", tmp, "--name", "stool", "--from-reference", ref])
            init(["--workspace", tmp, "--name", "stool", "--from-reference", ref])          # re-run fills in only
            init(["--workspace", tmp, "--name", "old", "--source", ref])
        proj = os.path.join(tmp, "projects", "stool")
        pj = os.path.join(proj, "working", "parts.json")
        d = json.load(open(pj))
        plan = open(os.path.join(proj, "plan.yaml")).read()
        ok("init_from_reference", d["asset"] == "stool" and d["references"] == ["input/side.png"]
           and "id: intake,    enabled: false" in plan and "[G1a, G2a, G2]" in plan, plan[:900])
        ok("init_source_unchanged", open(os.path.join(tmp, "projects", "old", "plan.yaml")).read()
           == open(os.path.join(PROD, "templates", "plan.yaml")).read()
           and not os.path.exists(os.path.join(tmp, "projects", "old", "working", "parts.json")))

        json.dump(spec([seat, leg], size=[450, 450, 470]), open(pj, "w"))
        r = check({"project_dir": proj})
        ok("gate_written", C.read_json(os.path.join(proj, "reports", "gate-G2a.json"))["status"] == "needs_review", r["gate"])
        gates = runpy.run_path(os.path.join(SCRIPTS, "validation", "gates.py"))["main"]
        with contextlib.redirect_stdout(io.StringIO()):
            gates(["parts", "--project", proj])
            gates(["approve", "--project", proj, "--gate", "G1a", "--quote", "ok"])
        r = check({"project_dir": proj})
        ok("g1a_then_pass", r["status"] == "pass", r["gate"])
        json.dump(spec([seat, leg], size=[450, 450, 470], budget={"triangles": 4999}), open(pj, "w"))
        ok("edited_list_loses_approval", check({"project_dir": proj})["status"] == "needs_review")
        json.dump(spec([seat, leg]), open(pj, "w"))                                      # overall size left null
        with contextlib.redirect_stdout(io.StringIO()):
            gates(["parts", "--project", proj])
            gates(["approve", "--project", proj, "--gate", "G1a", "--quote", "ok"])
        r = check({"project_dir": proj})
        ok("undecided_number_blocks_pass", r["gate"]["metrics"]["parts_approved"] and r["status"] == "needs_review", r["gate"])
        json.dump(spec([seat, seat]), open(pj, "w"))
        with contextlib.redirect_stdout(io.StringIO()):
            gates(["parts", "--project", proj])
        ok("g1a_fails_on_errors", C.read_json(os.path.join(proj, "reports", "gate-G1a.json"))["status"] == "fail")

        # ------------------------------------------------------------------ recipe step that lives in the project
        open(os.path.join(proj, "working", "scripts", "build.py"), "w").write(
            "import bpy\ndef run(args):\n    me = bpy.data.meshes.new(args['name'])\n"
            "    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])\n"
            "    bpy.context.scene.collection.objects.link(bpy.data.objects.new(args['name'], me))\n"
            "    return {'ok': True, 'parts': [args['name']]}\n")
        json.dump({"steps": [
            {"id": "build", "script": "${project}/working/scripts/build.py", "scene": "T_recipe", "create_scene": True,
             "args": {"name": "T_tri"}},
            {"id": "metrics", "script": "blender/mesh_metrics.py", "args": {"target": "${out.build.parts.0}"}}]},
            open(os.path.join(proj, "working", "recipe.json"), "w"))
        r = runpy.run_path(os.path.join(SCRIPTS, "blender", "run_recipe.py"))["run"]({"project_dir": proj})
        ok("recipe_runs_project_script", r["ok"] and len(r["ran"]) == 2 and "T_tri" in bpy.data.scenes["T_recipe"].objects, r)
        if win:
            win.scene = sc
        C.remove_scene(bpy.data.scenes["T_recipe"])

        # ------------------------------------------------------------------ intake.py run twice
        glb = os.path.join(tmp, "asset.glb")
        for o in sc.objects:
            o.select_set(o.name == "chair")
        bpy.ops.export_scene.gltf(filepath=glb, use_selection=True, use_active_scene=True)
        intake = runpy.run_path(os.path.join(SCRIPTS, "blender", "intake.py"))["run"]
        kept = [intake({"source": glb, "keep_scene": True})["scene"] for _ in range(2)]
        ok("intake_returns_real_scene", kept[0] != kept[1] and all(len(C.mesh_objects(bpy.data.scenes[k].objects)) == 1
                                                                 for k in kept), kept)
        for k in kept:
            C.remove_scene(bpy.data.scenes[k])
        # data that was already in the open file must not end up in input-spec or fail G0
        other = bpy.data.actions.new("T_other")
        other.use_fake_user = True
        img = bpy.data.images.new("T_missing", 4, 4)
        img.source, img.filepath, img.use_fake_user = "FILE", os.path.join(tmp, "nope.png"), True
        r = intake({"source": glb})
        ok("intake_ignores_other_data", r["gate"]["status"] == "pass" and not r["spec"]["animation"]["actions"]
           and not r["spec"]["textures"], [r["gate"], r["spec"]["animation"], r["spec"]["textures"]])
        bpy.data.actions.remove(other)
        bpy.data.images.remove(img)
        # ... while the asset's own action and texture are listed, on the first and on a second run
        pic = bpy.data.images.new("T_pic", 4, 4)
        pic.pack()
        mat = bpy.data.materials.new("T_mat")
        mat.use_nodes = True
        tex = mat.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = pic
        mat.node_tree.links.new(tex.outputs[0], mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
        ob = mesh("anim", box((.1, .1, .1), (0, 0, 0)))
        ob.data.materials.append(mat)
        ob.data.uv_layers.new()
        for f, x in ((1, 0), (10, 1)):
            ob.location.x = x
            ob.keyframe_insert("location", frame=f)
        for o in sc.objects:
            o.select_set(o == ob)
        bpy.ops.export_scene.gltf(filepath=glb, use_selection=True, use_active_scene=True)
        runs = [intake({"source": glb, "keep_scene": True}) for _ in range(2)]
        got = [(len(r["spec"]["animation"]["actions"]), len(r["spec"]["textures"])) for r in runs]
        ok("intake_lists_own_data_once", got == [(1, 1), (1, 1)], got)
        for r in runs:
            C.remove_scene(bpy.data.scenes[r["scene"]])
        bpy.data.materials.remove(mat)
        bpy.data.images.remove(pic)
        ok("intake_scene_none_when_not_kept", intake({"source": glb})["scene"] is None)
    finally:
        for ob in list(sc.objects):
            bpy.data.objects.remove(ob)
        for me in [m for m in bpy.data.meshes if m.users == 0 and m not in meshes_before]:
            bpy.data.meshes.remove(me)
        if win:
            win.scene = prev
        bpy.data.scenes.remove(sc)
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
