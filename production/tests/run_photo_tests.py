"""Regression test for photo_measure.py, reference_compare.py and image_tools.py.

Draws boxes with known size from known cameras into small pictures, so no photo is needed. Everything it creates is
removed afterwards. Run inside Blender: runpy.run_path(this)["run"]({}) → {"passed", "failed", "results"}.
"""
import math
import os
import runpy
import shutil
import tempfile

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPTS = os.path.join(HERE, "..", "scripts", "blender")
W, H = 480, 420


def run(args: dict) -> dict:
    pm = runpy.run_path(os.path.join(SCRIPTS, "photo_measure.py"))
    rc = runpy.run_path(os.path.join(SCRIPTS, "reference_compare.py"))
    measure, compare, I = pm["run"], rc["run"], pm["I"]
    tmp = tempfile.mkdtemp(prefix="photo_tests_")
    results, failed = {}, []

    def ok(name, cond, detail=None):
        results[name] = {"ok": bool(cond), "detail": detail}
        if not cond:
            failed.append(name)

    def camera(az, dist, height, focal, roll=0.0, target=.42):
        """Camera around the box, metres; same form as photo_measure returns."""
        a = math.radians(az)
        c = np.array([dist * math.sin(a), -dist * math.cos(a), height])
        z = np.array([0, 0, target]) - c; z /= np.linalg.norm(z)
        x = np.cross(z, [0, 0, 1]); x /= np.linalg.norm(x)
        y = np.cross(z, x)
        cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
        return {"width": W, "height": H, "focal_px": focal, "principal_px": [W / 2, H / 2], "location_m": c.tolist(),
                "world_to_camera": np.array([cr * x - sr * y, sr * x + cr * y, z]).tolist()}

    def project(cam, X):
        q = (np.asarray(X, float) - cam["location_m"]) @ np.array(cam["world_to_camera"]).T
        return q[..., :2] / q[..., 2:] * cam["focal_px"] + np.array(cam["principal_px"])

    def picture(cam, size, name, bg=.95):
        """Box with one grey per face, back faces hidden."""
        w, d, h = np.array(size) / 100
        faces = {(0, -1, 0): [(-1, -1, 0), (1, -1, 0), (1, -1, 1), (-1, -1, 1)], (0, 1, 0): [(-1, 1, 0), (1, 1, 0), (1, 1, 1), (-1, 1, 1)],
                 (1, 0, 0): [(1, -1, 0), (1, 1, 0), (1, 1, 1), (1, -1, 1)], (-1, 0, 0): [(-1, -1, 0), (-1, 1, 0), (-1, 1, 1), (-1, -1, 1)],
                 (0, 0, 1): [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]}
        a = np.full((H, W, 3), bg)
        for k, (n, q) in enumerate(faces.items()):
            q = np.array(q) * [w / 2, d / 2, h]
            if (np.array(cam["location_m"]) - q[0]) @ np.array(n) > 0:
                a[I.fill_triangles(project(cam, q), np.array([[0, 1, 2], [0, 2, 3]]), (H, W))] = (.55, .55, .3, .3, .72)[k]
        return I.save(os.path.join(tmp, name + ".png"), a)

    def marks(cam, size, side, rng, err):
        w, d, h = np.array(size) / 200 * [1, 1, 2]
        x = w if side == "right" else -w
        def e(axis, p, q, **where):
            p, q = np.array(p), np.array(q)
            px = project(cam, [p + (q - p) * .06, q - (q - p) * .06]) + rng.normal(0, 1, (2, 2)) * err
            return {"axis": axis, "px": px.ravel().tolist(), **where}
        return [e("x", (-w, -d, h), (w, -d, h), y="front", z="top"), e("x", (-w, -d, 0), (w, -d, 0), y="front", z="bottom"),
                e("y", (x, -d, h), (x, d, h), x=side, z="top"), e("y", (x, -d, 0), (x, d, 0), x=side, z="bottom"),
                e("z", (x, -d, 0), (x, -d, h), x=side, y="front"), e("z", (-x, -d, 0), (-x, -d, h), x="left" if side == "right" else "right", y="front"),
                e("z", (x, d, 0), (x, d, h), x=side, y="back")]

    win = bpy.context.window
    prev = win.scene if win else None
    sc = bpy.data.scenes.new("_photo_tests")
    if win:
        win.scene = sc
    meshes = set(bpy.data.meshes)

    def box(name, size, center):
        me = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1, matrix=Matrix.Translation(Vector(center) / 100) @ Matrix.Diagonal((*[s / 100 for s in size], 1)))
        bm.to_mesh(me); bm.free()
        ob = bpy.data.objects.new(name, me)
        sc.collection.objects.link(ob)
        return ob

    try:
        # ------------------------------------------------------------------ pictures
        a = np.random.default_rng(0).random((7, 5, 4)).astype(np.float32)
        b = I.load(I.save(os.path.join(tmp, "io.png"), a))
        ok("picture_round_trip", b.shape == a.shape and np.abs(a - b).max() < .003, float(np.abs(a - b).max()))
        m = I.fill_triangles(np.array([[1., 1], [5, 1], [5, 4], [1, 4]]), np.array([[0, 1, 2], [0, 2, 3]]), (6, 8))
        ok("fill_exact", m.sum() == 12 and m[1:4, 1:5].all(), m.astype(int).tolist())

        # ------------------------------------------------------------------ sizes from one photo
        rng, worst, inside, n = np.random.default_rng(3), [], 0, 0
        for k, (size, az, dist, z, focal, roll) in enumerate([((60, 54, 84), 35, 2.6, 1.3, 620, 0), ((60, 54, 84), -48, 2.2, 1.0, 520, 1.5),
                                                              ((120, 40, 75), 30, 3.4, 1.6, 640, -1), ((45, 45, 180), -40, 4.2, 1.5, 700, 0),
                                                              ((80, 60, 40), 52, 2.4, 1.5, 700, 2), ((60, 54, 84), 30, 6.0, .42, 1500, 0)]):
            cam = camera(az, dist, z, focal, roll, size[2] / 200)
            img = picture(cam, size, f"box{k}")
            r = measure({"image": img, "known": {"height": size[2]}, "edges": marks(cam, size, "right" if az > 0 else "left", rng, 1.5)})
            if not r["ok"]:
                worst.append(9); continue
            for name, true in zip(("width", "depth"), size):
                v = r["size_cm"][name]
                worst.append(abs(v["value"] / true - 1)); n += 1
                inside += abs(v["value"] - true) <= 2.5 * v["plus_minus"]
        ok("box_sizes_within_3_pct", max(worst) < .03, [round(float(v), 4) for v in worst])
        ok("uncertainty_covers_the_error", inside >= n - 1, [inside, n])

        size = (60, 54, 84)
        cam = camera(35, 2.6, 1.3, 620)
        img, E = picture(cam, size, "one"), marks(cam, size, "right", rng, 0)
        ring = [project(cam, (.2 * math.cos(t), -.29, .46 + .2 * math.sin(t))).tolist() for t in np.linspace(0, 6, 9)]
        full = {"image": img, "known": {"width": 60}, "edges": E, "circles": [{"name": "door", "px": ring, "plane": "front", "offset": 2}],
                "points": [{"name": "p", "px": project(cam, (.1, -.27, .3)).tolist(), "plane": "front"}], "project_dir": tmp}
        r = measure(full)
        c, p = r["circles"][0], r["points"][0]
        ok("known_width_gives_height", abs(r["size_cm"]["height"]["value"] - 84) < 1 and r["reliable"], r["size_cm"])
        ok("circle_and_point", abs(c["radius_cm"] - 20) < .4 and abs(c["center_cm"][2] - 46) < .6
           and np.abs(np.array(p["position_cm"]) - [10, -27, 30]).max() < .6, [c, p])
        ok("files_written", len(r["written"]) == 3 and all(os.path.exists(f) for f in r["written"]))
        solved = r["camera"]

        # a known photo: marks taken by hand on a product picture of a washing machine sold as 60 x 53 x 84 cm
        blank = I.save(os.path.join(tmp, "blank.png"), np.full((768, 804, 3), .5))
        hand = [("x", (125, 75.8, 495, 42.8), dict(y="front", z="top")), ("x", (125, 173, 500, 151), dict(y="front", z=None)),
                ("x", (125, 694, 480, 725), dict(y="front", z=2.0)), ("y", (530, 49.2, 680, 92.3), dict(x="right", z="top")),
                ("y", (530, 726.7, 680, 682), dict(x="right", z=2.0)), ("z", (112, 200, 112, 680), dict(x="left", y="front")),
                ("z", (519, 170, 519, 700), dict(x="right", y="front")), ("z", (688.5, 150, 688.5, 660), dict(x="right", y="back"))]
        r = measure({"image": blank, "known": {"height": 84}, "refine": False, "edges": [{"axis": a, "px": list(q), **w} for a, q, w in hand]})
        ok("real_photo_marks", abs(r["size_cm"]["width"]["value"] - 60) < 1.5 and abs(r["size_cm"]["depth"]["value"] - 53) < 2.5, r["size_cm"])

        # bad input and photos that cannot be measured
        bad = [dict(e) for e in E]; bad[2] = {**bad[2], "z": "bottom"}
        ok("wrong_label_is_reported", not measure({**full, "edges": bad, "project_dir": None})["reliable"])
        flat = camera(3, 2.6, .42, 620)
        r = measure({"image": picture(flat, size, "flat"), "known": {"height": 84}, "edges": marks(flat, size, "right", rng, 1.0)})
        ok("frontal_view_is_unreliable", not r.get("reliable"), r.get("size_cm"))
        ok("needs_edges", "2 along y" in measure({**full, "edges": [e for e in E if e["axis"] != "y"]})["error"])
        ok("needs_two_positions", "cannot be measured" in measure({**full, "edges": [{**e, "z": None} if e["axis"] != "z" else e for e in E]})["error"])
        ok("one_known_size", not measure({**full, "known": {"width": 60, "height": 84}})["ok"])
        ok("missing_image", not measure({**full, "image": os.path.join(tmp, "nope.png")})["ok"])

        # ------------------------------------------------------------------ silhouette comparison
        ob = box("T_box", size, (0, 0, 42))
        r = compare({"image": img, "camera": solved, "objects": ["T_box"], "align": False, "iou_min": .97})
        ok("photo_camera_matches", r["status"] == "pass", r)
        cam_ob = bpy.data.objects.new("T_cam", bpy.data.cameras.new("T_cam"))
        sc.collection.objects.link(cam_ob)
        rc["apply_camera"](cam_ob, solved, sc)
        bpy.context.view_layer.update()
        from bpy_extras.object_utils import world_to_camera_view
        X = np.array([(.3, -.27, .84), (-.3, -.27, 0), (.3, .27, .4)])
        v = np.array([world_to_camera_view(sc, cam_ob, Vector(x)) for x in X])
        ok("blender_camera_same_view", np.abs(v[:, :2] * [W, -H] + [0, H] - project(solved, X)).max() < .05,
           (v[:, :2] * [W, -H] + [0, H] - project(solved, X)).tolist())

        def flat_view(name, k):
            """Reference drawn at k px per metre: a 60 x 84 cm front with a 20 x 20 cm notch at the bottom right."""
            a = np.ones((H, W, 3))
            x0, y0 = 60, 20
            a[y0:y0 + round(.84 * k), x0:x0 + round(.60 * k)] = .3
            a[y0 + round(.64 * k):y0 + round(.84 * k), x0 + round(.40 * k):x0 + round(.60 * k)] = 1
            return I.save(os.path.join(tmp, name + ".png"), a)
        ref = flat_view("notch", 400)
        bpy.data.objects.remove(ob)
        box("T_top", (60, 54, 64), (0, 0, 52)); box("T_leg", (40, 54, 20), (-10, 0, 10))
        r = compare({"image": ref, "view": "front", "objects": ["T_top", "T_leg"], "iou_min": .99, "project_dir": tmp})
        ok("flat_view_matches", r["status"] == "pass" and not r["gaps"] and os.path.exists(r["written"][0]), r)
        r = compare({"image": ref, "view": "back", "objects": ["T_top", "T_leg"], "iou_min": .99})
        ok("mirrored_view_fails", r["status"] == "fail", r["iou"])
        bpy.data.objects["T_leg"].location.x += .05
        r = compare({"image": ref, "view": "front", "objects": ["T_top", "T_leg"], "iou_min": .99})
        g = {(x["side"], x["at"] > .75): x.get("off_cm") for x in r["gaps"]}
        ok("moved_leg_in_cm", r["status"] == "fail" and abs(g.get(("right", True), 0) - 5) < .4 and abs(g.get(("left", True), 0) + 5) < .4, r["gaps"])
        ok("not_judged_without_limit", compare({"image": ref, "view": "front", "objects": ["T_top"]})["status"] == "needs_review")
        ok("aspect_error", compare({"image": ref, "view": "front", "objects": ["T_top"]})["aspect_error_pct"] > 25)

        a = I.load(ref); a[:, : W // 2, :3] *= .7
        busy = I.save(os.path.join(tmp, "busy.png"), a)
        ok("busy_background_refused", "background" in compare({"image": busy, "view": "front", "objects": ["T_top"]}).get("error", ""))
        mask = I.save(os.path.join(tmp, "mask.png"), (I.load(ref)[..., :3] < .5).astype(float))
        ok("mask_picture", compare({"image": busy, "mask": mask, "view": "front", "objects": ["T_top", "T_leg"]})["ok"])
        ok("needs_camera_or_view", not compare({"image": ref, "objects": ["T_top"]})["ok"])
        ok("camera_of_other_picture", "camera is for" in compare({"image": blank, "mask": blank, "camera": solved, "objects": ["T_top"]}).get("error", ""))
        ok("no_pictures_left", not [i for i in bpy.data.images if i.name.startswith("U3D_tmp")])
    finally:
        for ob in list(sc.objects):
            d = ob.data
            bpy.data.objects.remove(ob)
            if isinstance(d, bpy.types.Camera):
                bpy.data.cameras.remove(d)
        for me in [x for x in bpy.data.meshes if x.users == 0 and x not in meshes]:
            bpy.data.meshes.remove(me)
        if win:
            win.scene = prev
        bpy.data.scenes.remove(sc)
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
