"""Tests for stage_lock.py. Run inside Blender: runpy.run_path(this)["run"]({}) -> {"passed", "failed", "results"}."""
import os
import runpy
import shutil
import tempfile

import bpy

HERE = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
SCRIPT = os.path.join(HERE, "..", "scripts", "blender", "stage_lock.py")


def run(args=None):
    results, failed = [], []

    def ok(name, cond, info=None):
        results.append({"name": name, "ok": bool(cond), **({} if cond else {"info": str(info)[:400]})})
        if not cond:
            failed.append(name)

    ns = runpy.run_path(SCRIPT)
    lock, tmp = ns["run"], tempfile.mkdtemp(prefix="u3d_lock_")
    try:
        with ns["C"].temp_scene("LOCK_TEST") as sc:
            bpy.ops.mesh.primitive_cube_add()
            cube = bpy.context.object
            mat = bpy.data.materials.new("LockMat")
            mat.use_nodes = True
            bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            cube.data.materials.append(mat)
            bpy.ops.object.light_add(type="SUN")
            sun = bpy.context.object
            bpy.ops.object.camera_add(location=(0, -5, 0))
            cam = bpy.context.object
            sc.camera = cam
            snap = lambda: lock({"mode": "snapshot", "project_dir": tmp})
            check = lambda *allow: lock({"mode": "verify", "project_dir": tmp, "allow": list(allow)})
            ok("verify_needs_snapshot", not check()["ok"])
            snap()
            ok("unchanged", check()["status"] == "pass" and not check()["changed"], check())

            def color(): bsdf.inputs["Base Color"].default_value = (1, 0, 0, 1)
            def move(): cube.location.x += .1
            def vertex(): cube.data.vertices[0].co.x += .01
            def modifier(): cube.modifiers.new("Bevel", "BEVEL").width = .1
            def light(): sun.data.energy += 1
            def turn(): sun.rotation_euler.x += .2
            def lens(): cam.data.lens += 5
            def size(): sc.render.resolution_x += 10
            def add(): bpy.ops.mesh.primitive_cube_add()
            def remove(): bpy.data.objects.remove(cube)
            def rough(): bsdf.inputs["Roughness"].default_value = .11
            for fn, factor in ((color, "materials"), (rough, "materials"), (move, "layout"), (vertex, "geometry"),
                               (modifier, "geometry"), (light, "lights"), (turn, "lights"), (lens, "camera"),
                               (size, "camera"), (add, "geometry"), (remove, "geometry")):
                snap()
                fn()
                a, b = check(), check(factor)
                ok(f"{fn.__name__}_is_{factor}", a["status"] == "fail" and a["not_allowed"] == [factor]
                   and b["status"] == "pass", a)
            ok("report_for_g8", ns["C"].read_json(os.path.join(tmp, "reports", "stage-lock.json"))["status"] == "pass")
            ok("unknown_factor", not check("shape")["ok"])
            snap()
            sc.frame_set(5)
            ok("other_frame", not check()["ok"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"passed": len(results) - len(failed), "failed": failed, "results": results}
