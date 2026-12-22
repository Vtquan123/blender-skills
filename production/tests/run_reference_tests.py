"""Regression test for camera_match.py, color_match.py and scene_contacts.py.

Builds everything in a temporary scene ("_reference_tests") and a temporary folder, so no assets are
needed and nothing is left behind. Expected values come from Blender itself (world_to_camera_view), from
geometry with known depths, and from the published CIEDE2000 test pairs (Sharma et al. 2005).

Run inside Blender: runpy.run_path(this)["run"]({}) -> {"passed", "failed", "results"}.
"""
import math
import os
import random
import runpy
import shutil
import tempfile

import bmesh
import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Vector

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPTS = os.path.join(HERE, "..", "scripts", "blender")


def run(args: dict) -> dict:
    cam_ns = runpy.run_path(os.path.join(SCRIPTS, "camera_match.py"))
    col_ns = runpy.run_path(os.path.join(SCRIPTS, "color_match.py"))
    camera, color = cam_ns["run"], col_ns["run"]
    contacts = runpy.run_path(os.path.join(SCRIPTS, "scene_contacts.py"))["run"]

    win = bpy.context.window
    prev = win.scene if win else None
    before = {k: set(getattr(bpy.data, k).keys()) for k in ("objects", "meshes", "cameras", "materials", "images")}
    sc = bpy.data.scenes.new("_reference_tests")
    if win:
        win.scene = sc
    tmp = tempfile.mkdtemp(prefix="u3d_ref_")
    results, failed = {}, []

    def check(name, cond, detail=None):
        results[name] = {"ok": bool(cond), "detail": detail}
        if not cond:
            failed.append(name)

    # ------------------------------------------------------------ camera_match
    W, H = 1600, 900
    ROOM = [(-3, -2, 0), (3, -2, 0), (3, 2, 0), (-3, 2, 0), (-3, 2, 2.5), (3, 2, 2.5), (0, 0, 0.8), (-3, -2, 1.0)]

    def make_cam(name, loc, rot, lens, shift=(0, 0), size=(W, H)):
        d = bpy.data.cameras.new(name)
        d.lens, (d.shift_x, d.shift_y) = lens, shift
        ob = bpy.data.objects.new(name, d)
        sc.collection.objects.link(ob)
        ob.location, ob.rotation_euler = loc, [math.radians(v) for v in rot]
        sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = *size, 100
        bpy.context.view_layer.update()
        return ob

    def px(ob, p, size=(W, H)):
        q = world_to_camera_view(sc, ob, Vector(p))
        return [q.x * size[0], (1 - q.y) * size[1]]

    def cam_tests():
        rng = random.Random(4)
        for k, (loc, rot, lens) in enumerate([((6, -9, 5), (65, 0, 32), 35), ((0, -14, 16), (42, 0, 0), 70),
                                              ((-5, 7, 3), (78, 0, 215), 24)]):
            ob = make_cam(f"T_Cam{k}", loc, rot, lens)
            pts = [{"name": f"p{i}", "world": list(p), "px": px(ob, p)} for i, p in enumerate(ROOM)]
            r = camera({"mode": "solve", "size": [W, H], "points": pts})
            c = r.get("camera", {})
            err = max(abs(a - b) for a, b in zip(c.get("location", [99] * 3), loc))
            check(f"solve_exact_{k}", r["ok"] and r["overall"] == "PASS" and err < 0.01 and abs(c["lens"] - lens) < 0.1,
                  [r.get("rms_px"), c, r.get("notes")])
        ob = bpy.data.objects["T_Cam0"]
        pts = [{"name": f"p{i}", "world": list(p), "px": px(ob, p)} for i, p in enumerate(ROOM)]

        r = camera({"mode": "solve", "size": [W, H], "points": pts, "lens": 35})
        check("solve_fixed_lens", r["overall"] == "PASS" and r["camera"]["lens"] == 35, r.get("camera"))

        unk = [dict(p, world=["?h" if v == 2.5 else v for v in p["world"]]) for p in pts]
        r = camera({"mode": "solve", "size": [W, H], "points": unk})
        check("solve_unknown_height", abs(r["unknowns"]["h"]["value"] - 2.5) < 0.01, r.get("unknowns"))
        sym = [dict(p, world=[{3: "?w", -3: "-?w"}.get(p["world"][0], p["world"][0])] + p["world"][1:]) for p in pts]
        r = camera({"mode": "solve", "size": [W, H], "points": sym})
        check("solve_unknown_signed", abs(r["unknowns"]["w"]["value"] - 3) < 0.01, r.get("unknowns"))

        noisy = [dict(p, px=[p["px"][0] + rng.gauss(0, 1.5), p["px"][1] + rng.gauss(0, 1.5)]) for p in pts]
        r = camera({"mode": "solve", "size": [W, H], "points": noisy})
        check("solve_noise", r["overall"] == "PASS" and math.dist(r["camera"]["location"], (6, -9, 5)) < 0.6
              and r["camera"]["lens_sigma"] > 0, [r["rms_px"], r["camera"]])
        bad = [dict(p) for p in pts]
        bad[4] = dict(bad[4], px=[bad[4]["px"][0] + 140, bad[4]["px"][1] - 60])
        r = camera({"mode": "solve", "size": [W, H], "points": bad})
        check("solve_outlier_named", r["outliers"] == ["p4"] and r["overall"] != "PASS"
              and math.dist(r["camera"]["location"], (6, -9, 5)) < 0.3, [r["outliers"], r["camera"]["location"]])

        rolled = make_cam("T_Roll", (6, -9, 5), (65, 9, 32), 35)
        rp = [{"world": list(p), "px": px(rolled, p)} for p in ROOM]
        r = camera({"mode": "solve", "size": [W, H], "points": rp, "roll": True})
        r0 = camera({"mode": "solve", "size": [W, H], "points": rp})
        check("solve_roll", r["overall"] == "PASS" and abs(r["camera"]["roll_deg"]) > 5 and r0["rms_px"] > 5 * r["rms_px"] + 1,
              [r["rms_px"], r0["rms_px"], r["camera"]["roll_deg"]])

        far = make_cam("T_Far", (120, -160, 150), (53, 0, 36.87), 900)
        r = camera({"mode": "solve", "size": [W, H], "lens_range": [10, 3000],
                    "points": [{"world": list(p), "px": px(far, p)} for p in ROOM]})
        check("solve_flags_orthographic", r["ok"] and any("orthographic" in n for n in r["notes"]), r.get("notes"))

        line = [{"world": [x, 0, 0], "px": px(ob, (x, 0, 0))} for x in (-3, -1, 0, 1, 3)]
        r = camera({"mode": "solve", "size": [W, H], "points": line})
        check("solve_line_not_pass", r["ok"] and r["overall"] != "PASS", r.get("notes"))
        four = camera({"mode": "solve", "size": [W, H], "points": pts[:4]})
        check("solve_few_points_warn", four["ok"] and four["overall"] != "PASS", four.get("notes"))

        # apply: Blender's own projection must land on the pixels, portrait format included
        for tag, size in (("wide", (W, H)), ("portrait", (900, 1600))):
            src = make_cam(f"T_Src_{tag}", (6, -11, 5), (66, 0, 30), 30, size=size)
            pp = [{"name": f"p{i}", "world": list(p), "px": px(src, p, size)} for i, p in enumerate(ROOM)]
            r = camera({"mode": "solve", "size": size, "points": pp, "apply": f"CAM_T_{tag}"})
            new = bpy.data.objects.get(f"CAM_T_{tag}")
            e = max(math.dist(px(new, p, size), q["px"]) for p, q in zip(ROOM, pp)) if new else 99
            check(f"apply_{tag}", r["ok"] and sc.camera == new and e < 0.5
                  and (sc.render.resolution_x, sc.render.resolution_y) == size, e)
            c = camera({"mode": "check", "size": size, "points": pp})
            check(f"check_{tag}", c["overall"] == "PASS" and c["rms_px"] < 0.5, c.get("rms_px"))
        n_obj = len(bpy.data.objects)
        camera({"mode": "solve", "size": [W, H], "points": pts})
        check("solve_leaves_scene_alone", len(bpy.data.objects) == n_obj)

        sh = make_cam("T_Shift", (6, -9, 5), (65, 0, 32), 35, shift=(0.12, -0.07))
        sc.camera = sh
        sc.render.resolution_percentage = 50
        half = (W / 2, H / 2)
        p, top = (1.2, -0.7, 0.4), (1.2, -0.7, 1.9)
        r = camera({"mode": "locate", "items": [
            {"name": "a", "px": px(sh, p, half), "plane": {"z": 0.4}},
            {"name": "b", "base": px(sh, p, half), "top": px(sh, top, half), "z": 0.4},
            {"name": "c", "px": px(sh, (-3, 0.5, 1.1), half), "plane": {"x": -3}}]})
        it = r.get("items", [{}] * 3)
        check("locate_plane_with_shift", math.dist(it[0]["world"], p) < 0.002, it[0])
        check("locate_height", abs(it[1]["height"] - 1.5) < 0.002 and it[1]["lean"] < 0.002, it[1])
        check("locate_wall", math.dist(it[2]["world"], (-3, 0.5, 1.1)) < 0.002, it[2])
        r = camera({"mode": "locate", "size": [W, H], "items": [{"name": "sky", "px": [800, -4000]}]})
        check("locate_sky_fails", r["ok"] and r["overall"] == "FAIL" and "error" in r["items"][0], r)
        sc.render.resolution_percentage = 100

        for name, a in {"no_points": {"size": [W, H]}, "bad_mode": {"mode": "x"},
                        "bad_name": {"size": [W, H], "points": [{"world": [0, "?1", 0], "px": [1, 1]}] * 6},
                        "too_few": {"size": [W, H], "points": pts[:3]}, "no_size": {"points": pts},
                        "missing_image": {"image": "/nope.png", "points": pts},
                        "no_px": {"size": [W, H], "points": [{"world": [0, 0, 0]}] * 6}}.items():
            r = camera(a)
            check(f"camera_error_{name}", r["ok"] is False and r.get("error"), r)

    # ------------------------------------------------------------ color_match
    def save(name, arr):
        h, w = arr.shape[:2]
        im = bpy.data.images.new(name, w, h)
        im.colorspace_settings.name = "Non-Color"
        buf = np.ones((h, w, 4), np.float32)
        buf[:, :, :3] = arr[::-1]
        im.pixels.foreach_set(buf.ravel())
        im.filepath_raw, im.file_format = os.path.join(tmp, name + ".png"), "PNG"
        im.save()
        bpy.data.images.remove(im)
        return os.path.join(tmp, name + ".png")

    def color_tests():
        sharma = [((50, 2.6772, -79.7751), (50, 0, -82.7485), 2.0425), ((50, 3.1571, -77.2803), (50, 0, -82.7485), 2.8615),
                  ((50, 2.5, 0), (73, 25, -18), 27.1492), ((50, 2.5, 0), (61, -5, 29), 22.8977),
                  ((50, 2.5, 0), (56, -27, -3), 31.9030), ((50, 2.5, 0), (58, 24, 15), 19.4535)]
        got = [round(col_ns["ciede2000"](a, b), 4) for a, b, _ in sharma]
        check("ciede2000_published_pairs", all(abs(g - e[2]) < 1e-3 for g, e in zip(got, sharma)), got)

        base = np.array([[.20, .10, .05], [.05, .20, .08], [.10, .12, .30], [.40, .35, .25], [.30, .05, .05], [.18, .18, .18]])
        disp = col_ns["to_display"]

        def tiles(lin, s=40):
            a = np.zeros((2 * s, 3 * s, 3))
            for i, c in enumerate(lin):
                a[(i // 3) * s:(i // 3 + 1) * s, (i % 3) * s:(i % 3 + 1) * s] = disp(c)
            return a
        P = [{"name": f"t{i}", "ref": [(i % 3) * 40 + 20, (i // 3) * 40 + 20], "r": 8, "material": f"T_M{i}"} for i in range(6)]
        ref = save("ref", tiles(base))
        for i, c in enumerate(base):
            m = bpy.data.materials.new(f"T_M{i}")
            if not m.node_tree:
                m.use_nodes = True
            next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value = (*c, 1)

        def base_of(i):
            n = bpy.data.materials[f"T_M{i}"].node_tree.nodes
            return np.array(next(q for q in n if q.type == "BSDF_PRINCIPLED").inputs["Base Color"].default_value[:3])
        sc.view_settings.view_transform = "Standard"

        r = color({"reference": ref, "render": ref, "patches": P})
        check("color_identical", r["overall"] == "PASS" and r["summary"]["worst_delta_e"] == 0
              and r["global"]["exposure_stops"] == 0, r.get("summary"))
        check("color_top_left_origin", r["patches"] and {p["name"]: p["ref_hex"] for p in r["patches"]}["t0"]
              == col_ns["to_hex"](disp(base[0])), r["patches"][:2])

        dark = save("dark", tiles(base * 0.5))
        r = color({"reference": ref, "render": dark, "patches": P})
        check("color_exposure_found", abs(r["global"]["exposure_stops"] - 1) < 0.05
              and r["summary"]["median_delta_e_after_global"] < 1 and any("light" in n for n in r["notes"]), r["global"])
        check("color_residual_keeps_materials", all(abs(f - 1) < 0.05 for m in r["materials"].values() for f in m["factor"]),
              r["materials"])

        one = base.copy()
        one[1] *= [2.0, 0.5, 1.0]
        off = save("off", tiles(one))
        r = color({"reference": ref, "render": off, "patches": P})
        check("color_one_material", r["patches"][0]["name"] == "t1" and r["overall"] != "PASS"
              and np.allclose(r["materials"]["T_M1"]["factor"], [0.5, 2.0, 1.0], atol=0.05)
              and np.allclose(r["materials"]["T_M0"]["factor"], 1, atol=0.03), r["materials"])
        check("color_no_apply_by_default", np.allclose(base_of(1), base[1]), base_of(1).tolist())
        color({"reference": ref, "render": off, "patches": P, "apply": True})
        check("color_apply", np.allclose(base_of(1), base[1] * [0.5, 2, 1], atol=0.01)
              and np.allclose(base_of(0), base[0], atol=0.01), base_of(1).tolist())

        nt = bpy.data.materials["T_M2"].node_tree
        mix = nt.nodes.new("ShaderNodeMix")
        mix.name, mix.data_type = "Paint", "RGBA"
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        nt.links.new(next(s for s in mix.outputs if s.type == "RGBA"), bsdf.inputs["Base Color"])
        colour_b = next(s for s in mix.inputs if s.name == "B" and s.type == "RGBA")
        colour_b.default_value = (0.1, 0.1, 0.1, 1)
        two = base.copy()
        two[2] *= 0.5
        d2 = save("two", tiles(two))
        r = color({"reference": ref, "render": d2, "patches": P, "apply": True})
        check("color_linked_reported", "error" in r["materials"]["T_M2"] and any("T_M2" in n for n in r["notes"]),
              r["materials"]["T_M2"])
        r = color({"reference": ref, "render": d2, "patches": P, "apply": True, "materials": {"T_M2": {"node": "Paint", "input": "B"}}})
        check("color_named_socket", r["materials"]["T_M2"].get("applied") and abs(colour_b.default_value[0] - 0.2) < 0.01,
              list(colour_b.default_value))

        shade = P + [dict(P[3], name="shadow", ref=P[5]["ref"], render=P[0]["ref"])]
        r = color({"reference": ref, "render": ref, "patches": shade, "apply": True})
        check("color_disagreeing_patches_held", "warning" in r["materials"]["T_M3"]
              and not r["materials"]["T_M3"].get("applied"), r["materials"]["T_M3"])

        big = save("big", np.kron(tiles(base), np.ones((2, 2, 1))))
        r = color({"reference": ref, "render": big, "patches": P})
        check("color_other_resolution", r["summary"]["worst_delta_e"] < 0.5, r["summary"])
        crop = save("crop", tiles(base)[:60])
        r = color({"reference": ref, "render": crop, "patches": P[:3]})
        check("color_aspect_note", any("aspect" in n for n in r["notes"]), r["notes"])
        r = color({"reference": ref, "render": ref, "grid": [6, 4], "board": os.path.join(tmp, "sub", "board.png")})
        check("color_grid_board", r["ok"] and r["summary"]["patches"] > 6 and os.path.getsize(r["board"]) > 500, r.get("summary"))
        sc.view_settings.view_transform = "AgX"
        r = color({"reference": ref, "render": ref, "patches": P})
        check("color_agx_note", any("AgX" in n for n in r["notes"]), r["notes"])
        black = save("black", tiles(base * 0))
        r = color({"reference": ref, "render": black, "patches": P})
        check("color_black_render", r["ok"] and r["overall"] == "FAIL" and all("error" in m for m in r["materials"].values()), r)
        sc.view_settings.view_transform = "Standard"                # 16-bit files are read as stored, too
        deep = bpy.data.images.new("deep", 120, 80, float_buffer=True)
        buf = np.ones((80, 120, 4), np.float32)
        buf[:, :, :3] = col_ns["to_linear"](tiles(base))[::-1]
        deep.pixels.foreach_set(buf.ravel())
        st = sc.render.image_settings
        st.file_format, st.color_mode, st.color_depth = "PNG", "RGB", "16"
        deep.save_render(os.path.join(tmp, "deep.png"), scene=sc)
        bpy.data.images.remove(deep)
        r = color({"reference": ref, "render": os.path.join(tmp, "deep.png"), "patches": P})
        check("color_16_bit", r["summary"]["worst_delta_e"] < 0.5, r["patches"][:2])
        n_im = len(bpy.data.images)
        color({"reference": ref, "render": ref, "patches": P})
        check("color_leaves_no_images", len(bpy.data.images) == n_im)
        for name, a in {"missing": {"reference": "/nope.png", "render": ref, "patches": P}, "nothing": {"reference": ref, "render": ref},
                        "outside": {"reference": ref, "render": ref, "patches": [{"ref": [900, 5]}]},
                        "overwrite": {"reference": ref, "render": ref, "patches": P, "board": ref},
                        "basis": {"reference": ref, "render": ref, "patches": P, "basis": "x"}}.items():
            r = color(a)
            check(f"color_error_{name}", r["ok"] is False and r.get("error"), r)

    # ------------------------------------------------------------ scene_contacts
    def box(name, lo, hi, rot=0.0, flip=False, open_=False):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1)
        size, mid = Vector(hi) - Vector(lo), (Vector(hi) + Vector(lo)) / 2
        bmesh.ops.transform(bm, matrix=Matrix.Diagonal((*size, 1)), verts=bm.verts)
        if flip:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        if open_:
            bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.normal.z > 0.5], context="FACES")
        bm.to_mesh(me)
        bm.free()
        ob = bpy.data.objects.new(name, me)
        sc.collection.objects.link(ob)
        ob.location, ob.rotation_euler = mid, Euler((0, 0, rot))
        return ob

    def clear():
        for o in [o for o in sc.collection.all_objects if o.type == "MESH"]:
            bpy.data.objects.remove(o)

    def pair(r, a, b):
        return next((h for h in r["intersections"] if {h["a"], h["b"]} == {a, b}), None)

    def contact_tests():
        clear()
        box("Floor", (-5, -5, -.2), (5, 5, 0))
        box("Table", (-1, -1, 0), (1, 1, 1))
        r = contacts({})
        check("contact_resting_passes", r["overall"] == "PASS" and not r["floating"] and not r["unsupported"], r)
        box("Post", (3, 3, -.01), (3.2, 3.2, 1))
        r = contacts({})
        check("contact_sunk_is_supported", not r["unsupported"] and pair(r, "Floor", "Post")["grade"] == "WARN", r)
        clear()                                                    # other order, mirrored floor
        box("Post", (3, 3, -.01), (3.2, 3.2, 1))
        box("Floor", (-5, -5, -.2), (5, 5, 0)).scale.x = -1
        check("contact_sunk_in_mirrored_floor", not contacts({})["unsupported"], contacts({})["unsupported"])
        box("Table", (-1, -1, 0), (1, 1, 1))
        bpy.data.objects.remove(bpy.data.objects["Post"])
        box("Cup", (0, 0, 1.13), (.2, .2, 1.33))
        r = contacts({})
        check("contact_floating", r["overall"] == "FAIL" and r["floating"] == [
            {"objects": ["Cup"], "gap_below": 0.13, "below": "Table"}], r["floating"])
        box("Lid", (0, 0, 1.33), (.2, .2, 1.36))
        r = contacts({})
        check("contact_floating_group", len(r["floating"]) == 1 and r["floating"][0]["objects"] == ["Cup", "Lid"]
              and abs(r["floating"][0]["gap_below"] - .13) < 1e-3, r["floating"])
        check("contact_anchor", not contacts({"anchors": ["Cup"]})["floating"])
        bpy.data.objects["Cup"].hide_set(True)
        check("contact_hidden_ignored", contacts({})["floating"][0]["objects"] == ["Lid"])

        clear()
        box("Floor", (-5, -5, -.2), (5, 5, 0))
        box("A", (0, 0, 0), (1, 1, 1))
        for dx, grade in ((1.0, None), (0.998, "PASS"), (0.99, "WARN"), (0.9, "FAIL")):
            b = box("B", (dx, .2, 0), (dx + 1, .8, .8))
            r = contacts({})
            h = pair(r, "A", "B")
            want = round(1 - dx, 4)
            check(f"contact_depth_{want}", (h is None) if grade is None else (h and h["grade"] == grade
                  and abs(h["depth"] - want) < 1e-3), h)
            bpy.data.objects.remove(b)
        box("B", (.7, .2, 0), (1.7, .8, .8))
        r = contacts({"allow": [["B*", "A"]]})
        check("contact_allow", r["overall"] == "PASS" and pair(r, "A", "B")["grade"] == "INFO"
              and r["counts"]["intersections_allowed"] == 1, r["counts"])

        clear()
        box("BarX", (-2, -.1, .9), (2, .1, 1.1))
        box("BarY", (-.1, -2, .9), (.1, 2, 1.1))
        h = pair(contacts({}), "BarX", "BarY")
        check("contact_crossing_bars", h and h["grade"] == "FAIL" and h["depth"] > .05, h)

        for tag, flip in (("", False), ("_flipped", True)):
            clear()
            box("Shell", (0, 0, 0), (1, 1, 1), flip=flip)
            box("Core", (.3, .3, .3), (.5, .5, .5))
            h = pair(contacts({}), "Shell", "Core")
            check("contact_inside" + tag, h and h["kind"] == "inside" and abs(h["depth"] - .5) < 1e-3, h)
        clear()
        box("Basket", (0, 0, 0), (1, 1, .5), open_=True)
        box("Toy", (.35, .35, .13), (.6, .6, .3))
        r = contacts({})
        check("contact_in_open_basket", not r["intersections"] and r["floating"]
              and abs(r["floating"][0]["gap_below"] - .13) < 1e-3, r)
        box("Toy2", (.002, .35, .2), (.3, .6, .4))
        r = contacts({"objects": ["Basket", "Toy2"]})
        check("contact_side_only_unsupported", r["overall"] == "PASS" and r["unsupported"]
              and r["unsupported"][0]["object"] == "Toy2" and abs(r["unsupported"][0]["drop"] - .2) < 1e-3, r["unsupported"])

        # two overlapping shells in one object: inside both is still inside
        clear()
        a, b = box("Two", (0, 0, 0), (1, 1, 1)), box("Part", (.4, 0, 0), (1.4, 1, 1))
        bm = bmesh.new()
        for o in (a, b):
            t = bmesh.new()
            t.from_mesh(o.data)
            t.transform(o.matrix_basis)
            tmp_me = bpy.data.meshes.new("tmp")
            t.to_mesh(tmp_me)
            t.free()
            bm.from_mesh(tmp_me)
            bpy.data.meshes.remove(tmp_me)
        bm.to_mesh(a.data)
        bm.free()
        a.location = (0, 0, 0)
        bpy.data.objects.remove(b)
        box("Pin", (.6, .45, .3), (.7, .55, 2))
        h = pair(contacts({}), "Two", "Pin")
        check("contact_overlapping_shells", h and h["grade"] == "FAIL", h)

        # planks flush on a leg (coincident faces): a cloth beside the leg is not inside the table
        clear()
        parts = [box("Tab", (0, 0, 0), (.1, .1, .5))] + [box(f"Plank{i}", (-1 + i * .5, -1, .5), (-.5 + i * .5, 1, .6)) for i in range(4)]
        bpy.context.view_layer.update()
        bm = bmesh.new()
        for o in parts:
            t = o.data.copy()
            t.transform(o.matrix_world)
            bm.from_mesh(t)
            bpy.data.meshes.remove(t)
        bm.to_mesh(parts[0].data)
        bm.free()
        parts[0].location = (0, 0, 0)
        for o in parts[1:]:
            bpy.data.objects.remove(o)
        box("Mat", (-.9, -.9, .0), (.02, .9, .02))
        h = pair(contacts({}), "Tab", "Mat")
        check("contact_flush_shells", h and abs(h["depth"] - .02) < .012, h)

        # open leaves on a closed pot: the pot is still solid; leaf through leaf has no depth
        clear()

        def sheet(name, z, size=1.0, at=(0, 0), tilt=0.0):
            me = bpy.data.meshes.new(name)
            bm = bmesh.new()
            bmesh.ops.create_grid(bm, x_segments=4, y_segments=4, size=size)
            bm.to_mesh(me)
            bm.free()
            ob = bpy.data.objects.new(name, me)
            sc.collection.objects.link(ob)
            ob.location, ob.rotation_euler = (*at, z), (tilt, 0, 0)
            return ob
        pot, leaf = box("Pot", (0, 0, 0), (1, 1, 1)), sheet("Leaf", .5, .3, (.75, .5))
        leaf.rotation_euler = (0, math.pi / 2, 0)                  # an open leaf right beside the deepest point
        bpy.context.view_layer.update()
        bm = bmesh.new()
        for o in (pot, leaf):
            t = o.data.copy()
            t.transform(o.matrix_world)
            bm.from_mesh(t)
            bpy.data.meshes.remove(t)
        bm.to_mesh(pot.data)
        bm.free()
        pot.location = (0, 0, 0)
        bpy.data.objects.remove(leaf)
        box("Wall", (.8, 0, 0), (1.02, 1, 1.2))
        h = pair(contacts({}), "Pot", "Wall")
        check("contact_solid_part_of_open_mesh", h and h["grade"] == "FAIL" and abs(h["depth"] - .2) < 1e-3, h)
        clear()
        sheet("LeafA", 1)
        sheet("LeafB", 1, at=(.1, .13), tilt=1.2)
        r = contacts({})
        check("contact_leaf_crossing_info", r["counts"]["crossings"] == 1 and not r["intersections"], r)
        clear()
        sheet("Ground", 0, 5)
        box("Rock", (-.5, -.5, -.04), (.5, .5, .8))
        h = pair(contacts({}), "Ground", "Rock")
        check("contact_sunk_in_terrain", h and h["kind"] == "sheet" and abs(h["depth"] - .04) < 1e-3, h)

        # small pole under the middle of a wide plate: no plate vertex above it
        clear()
        box("Floor", (-5, -5, -.2), (5, 5, 0))
        box("Pole", (-.05, -.05, 0), (.05, .05, 1))
        box("Plate", (-2, -2, 1.07), (2, 2, 1.1))
        f = contacts({})["floating"]
        check("contact_gap_over_pole", f and f[0]["below"] == "Pole" and abs(f[0]["gap_below"] - .07) < 1e-3, f)
        r = contacts({"gap": .1})
        check("contact_gap_arg", not r["floating"], r["floating"])

        # transforms, modifiers, units, exclude
        clear()
        box("Floor", (-5, -5, -.2), (5, 5, 0))
        o = box("Mir", (0, 0, 0), (1, 1, 1))
        o.scale.x = -1
        o.rotation_euler.z = .4
        box("Rod", (.45, .45, .2), (.55, .55, 3))
        h = pair(contacts({}), "Mir", "Rod")
        check("contact_mirrored_rotated", h and h["grade"] == "FAIL", h)
        clear()
        box("Floor", (-5, -5, -.2), (5, 5, 0))
        o = box("Grow", (0, 0, 0), (1, 1, 1))
        box("Side", (1.1, 0, 0), (2, 1, 1))
        md = o.modifiers.new("S", "SOLIDIFY")
        md.thickness, md.offset = .3, 1
        check("contact_modifiers", pair(contacts({}), "Grow", "Side") and not pair(contacts({"evaluated": False}), "Grow", "Side"))
        check("contact_exclude", not contacts({"exclude": ["Side"]})["intersections"][1:]
              and contacts({"exclude": ["Side"]})["counts"]["objects"] == 2)
        clear()
        sc.unit_settings.scale_length = .01
        box("Floor", (-500, -500, -20), (500, 500, 0))
        box("Cm", (0, 0, 13), (10, 10, 20))
        r = contacts({})
        check("contact_unit_scale", r["floating"] and abs(r["floating"][0]["gap_below"] - .13) < 1e-3, r["floating"])
        sc.unit_settings.scale_length = 1
        for name, a in {"empty": {"objects": ["Nope"]}, "limits": {"warn_depth": 1}, "string": {"objects": "Cm"},
                        "allow": {"allow": [["a"]]}}.items():
            r = contacts(a)
            check(f"contact_error_{name}", r["ok"] is False and r.get("error"), r)

    try:
        with bpy.context.temp_override(scene=sc, view_layer=sc.view_layers[0]):
            cam_tests()
            color_tests()
            contact_tests()
    finally:
        if win:
            win.scene = prev
        bpy.data.scenes.remove(sc)
        for kind in ("objects", "meshes", "cameras", "materials", "images"):
            coll = getattr(bpy.data, kind)
            for name in [n for n in coll.keys() if n not in before[kind]]:
                coll.remove(coll[name])
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": len(results) - len(failed), "failed": failed,
            "results": {k: v for k, v in results.items() if not v["ok"]} if args.get("brief") else results}
