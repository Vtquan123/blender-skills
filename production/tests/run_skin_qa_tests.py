"""Tests for the skin and motion checks: pose_stress, rom_test, deform_check, motion_qa, skin_metrics. In Blender, no assets.

    blender -b --factory-startup --python production/tests/run_skin_qa_tests.py -- [out_dir]

A bending tube is built that has to pass; then one fault is planted at a time and the check has to fail, for that reason.
"""
import json
import math
import os
import runpy
import shutil
import sys
import tempfile

import bpy
import numpy as np

PROD = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(globals().get("__file__", "."))), ".."))
B = os.path.join(PROD, "scripts", "blender")
sys.path.insert(0, os.path.join(PROD, "scripts", "validation"))
import motion_rules as MR  # noqa: E402

RESULTS = []
BONES, LENGTH, RADIUS = 5, 1.0, .06


def ok(name, cond, info=None):
    RESULTS.append((name, bool(cond)))
    if not cond:
        print(f"FAIL {name}: {info}")


def script(name):
    return runpy.run_path(os.path.join(B, name + ".py"))["run"]


def tube(name, z0, z1, weights, rings=81, sides=24):
    """Open tube along Z; weights(z) → {bone: weight}"""
    v, f = [], []
    zs = np.linspace(z0, z1, rings)
    for z in zs:
        v += [(RADIUS * math.cos(2 * math.pi * k / sides), RADIUS * math.sin(2 * math.pi * k / sides), float(z)) for k in range(sides)]
    for i in range(rings - 1):
        f += [(i * sides + k, i * sides + (k + 1) % sides, (i + 1) * sides + (k + 1) % sides, (i + 1) * sides + k) for k in range(sides)]
    me = bpy.data.meshes.new(name)
    me.from_pydata(v, [], f)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    for b in range(BONES):
        ob.vertex_groups.new(name=f"b{b}")
    for i, z in enumerate(zs):
        for b, w in weights(float(z)).items():
            ob.vertex_groups[b].add([i * sides + k for k in range(sides)], w, "REPLACE")
    return ob


def smooth(z, width=.10):
    """Neighbouring bones share the skin over +- width around the joint."""
    L = LENGTH / BONES
    w = np.array([1.0] + [float(np.clip((z - j * L) / (2 * width) + .5, 0, 1)) for j in range(1, BONES)] + [0.0])
    out = {f"b{b}": float(w[b] * (1 - w[b + 1])) for b in range(BONES)}
    s = sum(out.values())
    return {k: x / s for k, x in out.items() if x / s > 1e-4}


def build(parts=((0, LENGTH),), weights=smooth):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    arm = bpy.data.armatures.new("RIG")
    rig = bpy.data.objects.new("RIG", arm)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    prev = None
    for i in range(BONES):
        b = arm.edit_bones.new(f"b{i}")
        b.head, b.tail = (0, 0, i * LENGTH / BONES), (0, 0, (i + 1) * LENGTH / BONES)
        b.parent, prev = prev, b
    bpy.ops.object.mode_set(mode="OBJECT")
    meshes = []
    for i, (a, b) in enumerate(parts):
        ob = tube(f"SKIN{i}", a, b, weights, rings=int(round((b - a) / LENGTH * 80)) + 1)
        ob.parent = rig
        ob.modifiers.new("Armature", "ARMATURE").object = rig
        meshes.append(ob)
    return rig, meshes


def contract(meshes, reach=25, **kw):
    c = {"rig": "RIG", "skins": [{"mesh": m.name} for m in meshes], "random": 100, "clips": [{"name": "bend", "loop": True}],
         "joints": [{"name": f"j{i}", "control": f"b{i}", "axis": "X", "range": [-reach, reach], "basis": "user"} for i in range(1, BONES)],
         "poses": [{"name": "arch", "set": {f"j{i}": reach * .8 for i in range(1, BONES)}}]}
    c.update(kw)
    return c


def project(c):
    p = tempfile.mkdtemp()
    os.makedirs(os.path.join(p, "working"))
    json.dump(c, open(os.path.join(p, MR.CONTRACT), "w"))
    return p


def clip(rig, name="bend", deg=20, spike=None, close=True, n=20):
    act = bpy.data.actions.new(name)
    rig.animation_data_create().action = act
    for f in range(n + 1):
        for i in range(1, BONES):
            pb = rig.pose.bones[f"b{i}"]
            pb.rotation_mode = "XYZ"
            a = deg * math.sin(2 * math.pi * f / n)
            pb.rotation_euler = (math.radians(spike[1] if spike and f == spike[0] and i == 2 else a), 0, 0)
            pb.keyframe_insert("rotation_euler", frame=f + 1)
    for fc in [c for l in act.layers for s in l.strips for cb in s.channelbags for c in cb.fcurves]:
        for k in fc.keyframe_points:
            k.interpolation = "LINEAR"
    rig.animation_data.action = None
    for pb in rig.pose.bones:
        pb.matrix_basis.identity()
    return act


def stress(c, **kw):
    p = project(c)
    r = script("pose_stress")({"project_dir": p, "sheet": 0, "hunt": 60, **kw})
    return r, p


def main(out=None):
    # ---- combined poses
    rig, meshes = build()
    r, p = stress(contract(meshes), sheet=2)
    ok("sound_skin_passes", r["ok"] and r["gate"]["status"] == "pass", r.get("error") or (r["gate"]["notes"], r["worst"][:2]))
    ok("gate_written", os.path.exists(os.path.join(p, "reports", "gate-G4d.json")))
    ok("sheet_written", os.path.exists(r["gate"]["metrics"]["sheet"]))
    if out:
        shutil.copy(r["gate"]["metrics"]["sheet"], os.path.join(out, "sheet-sound.png"))
    ok("rig_left_at_rest", all(np.allclose(np.array(b.matrix_basis), np.eye(4)) for b in rig.pose.bones))
    ok("scene_left_clean", {o.name for o in bpy.data.objects} == {"RIG", "SKIN0"}, [o.name for o in bpy.data.objects])
    first = r["gate"]["metrics"]
    r2 = script("pose_stress")({"project_dir": p, "sheet": 0, "hunt": 60})
    ok("same_contract_same_result", r2["gate"]["metrics"]["summary"] == first["summary"] and r2["gate"]["metrics"]["seed"] == first["seed"])
    r3 = script("pose_stress")({"project_dir": p, "sheet": 0, "seed": 5})
    ok("own_seed_needs_out", not r3["ok"])
    before = open(os.path.join(p, "reports", "gate-G4d.json")).read()
    r3 = script("pose_stress")({"project_dir": p, "sheet": 0, "seed": 5, "out": os.path.join(p, "qa")})
    ok("reviewer_run_leaves_gate", r3["ok"] and open(os.path.join(p, "reports", "gate-G4d.json")).read() == before and os.path.exists(os.path.join(p, "qa", "pose-stress.json")))
    ok("few_random_poses_refused", not stress(contract(meshes, random=10))[0]["ok"])

    # every joint alone is fine, together the tube runs through itself: what the one-joint test cannot see
    r, _ = stress(contract(meshes, reach=78, poses=[{"name": "curl", "set": {f"j{i}": 78 for i in range(1, BONES)}}],
                           thresholds={"fold_length_max": {"value": 5, "reason": "test"}, "stretch_max": {"value": 9, "reason": "test"}, "sharp_length_max": {"value": 9, "reason": "test"}, "squash_min": {"value": 0, "reason": "test"}}))
    s = r["gate"]["metrics"]["summary"]
    ok("combined_only_fault_found", r["gate"]["status"] == "fail" and s["ends"]["intersections_max"] == 0 and s["poses"]["intersections_max"] > 0, s)
    ok("loosened_limits_are_named", sum("loosened" in n for n in r["gate"]["notes"]) == 4, r["gate"]["notes"])

    # hard weight border: creases
    rig, meshes = build(weights=lambda z: {f"b{min(int(z / LENGTH * BONES + 1e-9), BONES - 1)}": 1.0})
    r, _ = stress(contract(meshes, reach=60))
    ok("crease_found", r["gate"]["status"] == "fail" and "sharp_length_max" in r["worst"][0]["failing"] + r["worst"][1]["failing"] or "fold_length_max" in r["worst"][0]["failing"], r["worst"][:2])

    # two meshes with a seam
    rig, meshes = build(parts=((0, .5), (.5, 1)))
    r, _ = stress(contract(meshes))
    ok("sound_seam_passes", r["gate"]["status"] == "pass", (r["gate"]["notes"], r["worst"][:1]))
    ring = [v.index for v in meshes[1].data.vertices if abs(v.co.z - .5) < 1e-6 and v.co.x > .02]        # a part of the ring only
    for b in range(BONES):
        meshes[1].vertex_groups[f"b{b}"].add(ring, 1.0 if b == 4 else 0.0, "REPLACE")
    r, _ = stress(contract(meshes))
    ok("open_seam_found", r["gate"]["status"] == "fail" and any("gap_max" in w["failing"] for w in r["worst"]), r["worst"][:1])

    # a hook that quietly makes the pose easier
    rig, meshes = build()
    hook = os.path.join(tempfile.mkdtemp(), "hook.py")
    open(hook, "w").write("def after_pose(rig, project_dir, share=.5):\n    for b in rig.pose.bones:\n        b.matrix_basis = b.matrix_basis.lerp(__import__('mathutils').Matrix(), share)\n")
    r, _ = stress(contract(meshes, hook={"script": hook}))
    ok("silent_hook_fails", r["gate"]["status"] == "fail" and any("hook changed" in n for n in r["gate"]["notes"]), r["gate"]["notes"])
    r, _ = stress(contract(meshes, hook={"script": hook, "limits_joints": "half of every angle (test)"}))
    ok("declared_hook_passes", r["gate"]["status"] == "pass", r["gate"]["notes"])

    # ignored faces are reported
    g = meshes[0].vertex_groups.new(name="skip")
    g.add(list(range(48)), 1, "REPLACE")
    r, _ = stress(contract(meshes, skins=[{"mesh": "SKIN0", "ignore_group": "skip", "reason": "test"}]))
    ok("ignored_faces_reported", any("not checked" in n for n in r["gate"]["notes"]), r["gate"]["notes"])

    # ---- one joint at a time: an empty threshold is not a pass
    rig, meshes = build(weights=lambda z: {f"b{min(int(z / LENGTH * BONES + 1e-9), BONES - 1)}": 1.0})
    j = [{"name": "j2", "control": "b2", "measure_bone": "b2", "axis": "X", "limits": [0, 100]}]
    r = script("rom_test")({"rig": "RIG", "mesh": "SKIN0", "joints": j})
    ok("rom_fails_without_thresholds", r["gate"]["status"] == "fail" and r["joints"][0]["self_intersections"] > 0, r["gate"])
    r = script("rom_test")({"rig": "RIG", "mesh": "SKIN0", "joints": j, "thresholds": {"self_intersections_max": 999}})
    ok("rom_loose_without_reason_fails", r["gate"]["status"] == "fail" and "reason" in r["gate"]["notes"][0], r["gate"]["notes"])
    r = script("rom_test")({"rig": "RIG", "mesh": "SKIN0", "joints": [{**j[0], "limits": [-10, 10]}]})
    ok("rom_sound_is_for_the_user", r["gate"]["status"] == "needs_review", r["gate"])

    flat = os.path.join(tempfile.mkdtemp(), "flat.py")
    open(flat, "w").write("def after_pose(rig, project_dir):\n    rig.pose.bones['b2'].matrix_basis.identity()\n")
    r = script("rom_test")({"rig": "RIG", "mesh": "SKIN0", "joints": j, "hook": {"script": flat}})
    ok("rom_uses_the_hook", r["ok"] and r["joints"][0]["self_intersections"] == 0, r.get("error") or r["joints"])

    # ---- clips
    def clips(prepare=None, names=("bend",), **kw):
        rig, meshes = build()
        act = clip(rig)
        c = contract(meshes, clips=[{"name": n, "loop": True} for n in names])
        if prepare:
            act = prepare(rig, meshes, act) or act
        p = project(c)
        return script("deform_check")({"rig": "RIG", "project_dir": p, "sheet": 0, **kw}), p, rig, meshes

    r, p, rig, meshes = clips(sheet=2)
    ok("sound_clip_passes", r["status"] == "pass", (r["failing"], r["problems"]))
    ok("clip_sheet_written", os.path.exists(r["sheet"]))
    ok("missing_clip_fails", clips(names=("bend", "walk"))[0]["status"] == "fail")
    ok("coarse_step_cannot_pass", clips(step=2)[0]["status"] == "fail")

    def spike(rig, meshes, act):
        bpy.data.actions.remove(act)
        return clip(rig, spike=(7, 130))
    r, _, _, _ = clips(spike)
    ok("one_bad_frame_fails", r["status"] == "fail" and r["worst_frames"][0]["frame"] == 8 and r["metrics"]["clips"]["bend"]["frames_failing"] == 1, (r["failing"], r["worst_frames"][0]["frame"]))

    def still(rig, meshes, act):
        bpy.data.actions.remove(act)
        return clip(rig, deg=0)
    ok("still_clip_fails", any("does not move" in q for q in clips(still)[0]["problems"]))

    # shape keys baked into the clip count: here they do the damage
    def keyed(rig, meshes, act):
        ob = meshes[0]
        ob.shape_key_add(name="Basis")
        k = ob.shape_key_add(name="FIX", from_mix=False)
        for v in ob.data.vertices:
            if abs(v.co.z - .5) < .02:
                k.data[v.index].co.z += .1
        sk = ob.data.shape_keys
        sk.animation_data_create().action = act
        sk.animation_data.action_slot = act.slots.new("KEY", sk.name)
        for f, x in ((1, 0), (10, 1), (21, 0)):
            k.value = x
            k.keyframe_insert("value", frame=f)
        sk.animation_data.action = None
        k.value = 0
    r, p, rig, meshes = clips(keyed)
    ok("baked_shape_keys_are_played", r["status"] == "fail" and r["shape_keys_played"]["bend"], (r["status"], r["shape_keys_played"]))
    ok("shape_keys_put_back", all(k.value == 0 for k in meshes[0].data.shape_keys.key_blocks[1:]))

    def hooked(rig, meshes, act):
        meshes[0].shape_key_add(name="Basis")
        meshes[0].shape_key_add(name="FIX")
    p = project(contract(build()[1], hook={"script": "x.py"}))
    rig, meshes = build()
    clip(rig)
    hooked(rig, meshes, None)
    r = script("deform_check")({"rig": "RIG", "project_dir": p, "sheet": 0})
    ok("corrective_shapes_missing_in_clip", r["status"] == "fail" and any("not keyed" in q for q in r["problems"]), r["problems"])

    # ---- weights of a character in several meshes
    rig, meshes = build(parts=((0, .5), (.5, 1)))
    r = script("skin_weights")({"mesh": "SKIN0", "armature": "RIG"})
    ok("weights_see_the_other_mesh", r["gate"]["status"] == "pass", r["gate"]["notes"])
    meshes[1].modifiers.clear()
    ok("weights_missing_bones_still_fail", script("skin_weights")({"mesh": "SKIN0", "armature": "RIG"})["gate"]["status"] == "fail")

    # ---- fingerprints
    SM = runpy.run_path(os.path.join(B, "skin_metrics.py"))
    rig, meshes = build()
    a = SM["fingerprint"](rig, meshes)
    clip(rig)
    rig.pose.bones["b2"].rotation_euler = (.3, 0, 0)
    bpy.context.view_layer.update()
    ok("fingerprint_ignores_pose_and_clip", SM["fingerprint"](rig, meshes) == a)
    meshes[0].vertex_groups["b2"].add([900], .123, "REPLACE")
    b = SM["fingerprint"](rig, meshes)
    ok("fingerprint_sees_weights", b["rig"] == a["rig"] and b["SKIN0"] != a["SKIN0"])

    # ---- clip gate
    r = script("anim_check")({"armature": "RIG", "clips": ["bend"], "loops": ["bend"]})
    ok("unmeasured_feet_fail", r["gate"]["status"] == "fail" and any("foot slide was not measured" in n for n in r["gate"]["notes"]), r["gate"]["notes"])
    r = script("anim_check")({"armature": "RIG", "clips": ["bend"], "loops": ["bend"], "no_feet": "a tube"})
    ok("no_feet_with_reason", r["gate"]["status"] == "needs_review", r["gate"]["notes"])
    r = script("anim_check")({"armature": "RIG", "clips": ["bend"], "loops": ["bend"], "feet": ["b4"], "contact_eps": 1})
    ok("foot_slide_judged_without_threshold", r["gate"]["status"] == "fail" and any("foot slide" in n for n in r["gate"]["notes"]), r["gate"]["notes"])
    r = script("motion_qa")({"armature": "RIG", "clips": ["bend", "walk"], "mesh": "SKIN0"})
    ok("motion_qa_reports_missing_clip", r["report"]["status"] == "fail" and "SKIN0" in r["report"]["rig_fingerprint"], r["report"]["notes"])

    bad = [n for n, c in RESULTS if not c]
    print(json.dumps({"passed": len(RESULTS) - len(bad), "failed": bad}))
    return {"ok": not bad, "passed": len(RESULTS) - len(bad), "failed": bad}


def run(args):
    return main(args.get("out_dir"))


if __name__ == "__main__":
    extra = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    res = main(extra[0] if extra else None)
    if not res["ok"]:
        sys.exit(1)
