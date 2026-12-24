"""Tests for qa_shots.py (evidence for the QA agents). Builds its own files, leaves nothing behind.

Run inside Blender: runpy.run_path(this)["run"]({}) -> {"passed", "failed", "results"}.
"""
import os
import runpy
import shutil
import tempfile

import bpy

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPT = os.path.join(HERE, "..", "scripts", "blender", "qa_shots.py")


def _export(path, parts, move=False):
    """parts: [(name, size, center)] in metres."""
    ns = runpy.run_path(SCRIPT)
    before = set(bpy.data.actions)
    with ns["C"].temp_scene("QA_TEST") as sc:
        for name, size, at in parts:
            bpy.ops.mesh.primitive_cube_add(size=1, location=at)
            ob = bpy.context.object
            ob.name, ob.scale = name, size
            if move:
                for f, x in ((1, 0), (11, 1)):
                    ob.location.x = x
                    ob.keyframe_insert("location", frame=f)
        sc.frame_set(1)
        bpy.ops.export_scene.gltf(filepath=path, use_active_scene=True)
    for a in [a for a in bpy.data.actions if a not in before]:
        bpy.data.actions.remove(a)


def run(args=None):
    results, failed = [], []

    def ok(name, cond, info=None):
        results.append({"name": name, "ok": bool(cond), **({} if cond else {"info": str(info)[:400]})})
        if not cond:
            failed.append(name)

    tmp = tempfile.mkdtemp(prefix="u3d_qa_")
    try:
        a, b, m = (os.path.join(tmp, n) for n in ("a.glb", "b.glb", "moving.glb"))
        _export(a, [("Top", (.4, .4, .1), (0, 0, .45)), ("Foot", (.1, .1, .4), (0, 0, .2))])
        _export(b, [("Top", (.4, .4, .1), (0, 0, .45))])
        _export(m, [("Box", (.2, .2, .2), (0, 0, .1))], move=True)
        shots = runpy.run_path(SCRIPT)["run"]
        scenes, objects, actions = len(bpy.data.scenes), len(bpy.data.objects), len(bpy.data.actions)
        small = {"out_dir": os.path.join(tmp, "o"), "size": 48, "samples": 1}

        r = shots({"file": a, **small, "closeups": [{"name": "joint", "at": [0, 0, .4], "size": .1}]})
        ok("sheets", set(r["sheets"]) == {"views", "closeup:joint"} and all(map(os.path.exists, r["sheets"].values())), r)
        ok("facts", r["facts"]["size_m"] == [.4, .4, .5] and len(r["facts"]["objects"]) == 2 and not r["facts"]["clips"], r["facts"])
        ok("open_scene_untouched", (len(bpy.data.scenes), len(bpy.data.objects), len(bpy.data.actions))
           == (scenes, objects, actions))
        r = shots({"file": a, **small, "clip": "all"})
        ok("all_clips_of_a_static_file", r["ok"] and set(r["sheets"]) == {"views"}, r)
        r = shots({"file": m, **small, "clip": "all", "frames": 4})
        ok("clip_sheet", len(r["facts"]["clips"]) == 1 and any(k.startswith("clip:") for k in r["sheets"]), r)
        ok("rest_pose_after_nothing", abs(r["facts"]["size_m"][0] - .2) < 1e-4, r["facts"])
        ok("unknown_clip", not shots({"file": m, **small, "clip": "nope"})["ok"])
        ok("missing_file", not shots({"file": a + "x", **small})["ok"])
        r = shots({"file": a, "source": b, **small, "keep_scene": True})
        kept = bpy.data.scenes[r["scene"]]
        ok("kept_scene_has_only_the_file", sorted(o.name.split(".")[0] for o in kept.objects if o.type == "MESH") == ["Foot", "Top"]
           and not any(o.hide_render for o in kept.objects), [o.name for o in kept.objects])
        ok("source_sheet", "source_vs_file" in r["sheets"] and r["facts"]["source_size_m"] == [.4, .4, .1], r["facts"])
        runpy.run_path(SCRIPT)["C"].remove_scene(kept)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
