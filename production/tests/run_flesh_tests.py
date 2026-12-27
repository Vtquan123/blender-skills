"""Tests for flesh_sim.py (skin made from the motion). Python with bpy and scipy, no assets.

    python3 production/tests/run_flesh_tests.py

A tube in two pieces with narrow weights is bent hard, so that the plain weights fold. The simulated skin has to pass the
clip check that the plain one fails; then one thing at a time is left out, and "fit" has to refuse.
"""
import json
import math
import os
import runpy
import shutil
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_skin_qa_tests as S  # noqa: E402  the tube and its clips

ok, RESULTS = S.ok, S.RESULTS


def main():
    flesh = runpy.run_path(os.path.join(S.B, "flesh_sim.py"))["run"]
    check = S.script("deform_check")
    rig, meshes = S.build(parts=((0, .5), (.5, S.LENGTH)), weights=lambda z: S.smooth(z, .02))
    S.clip(rig, "bend", 55, n=8)
    S.clip(rig, "nod", 48, n=8)
    c = S.contract(meshes, clips=[{"name": "bend", "loop": True}, {"name": "nod", "loop": True}])
    p = S.project(c)
    a = {"project_dir": p, "cell": .02, "shapes": 12}

    before = check({"rig": "RIG", "project_dir": p, "sheet": 0})
    ok("plain_weights_fold", before["status"] == "fail", before["failing"])
    ok("fit_needs_frames", not flesh({**a, "mode": "fit"})["ok"] and not meshes[0].data.shape_keys)

    r = flesh({**a, "mode": "simulate", "part": [0, 2]})
    ok("half_the_frames", r["ok"] and r["frames_new"] == 10, r)
    r = flesh({**a, "mode": "fit"})
    ok("fit_refuses_missing_frames", not r["ok"] and any("4 of 9 frames" in x for x in r.get("problems", [])), r)
    r = flesh({**a, "mode": "simulate"})
    ok("resumes", r["ok"] and (r["frames_new"], r["frames_kept"]) == (8, 10), r)

    r = flesh({**a, "mode": "fit"})
    ok("fit", r["ok"] and r["shapes"] <= 12, r)
    ok("little_is_lost", all(v["miss_max"] < .004 for v in r["clips"].values()), r.get("clips"))
    ok("report_written", os.path.exists(os.path.join(p, "reports", "flesh-fit.json")))
    after = check({"rig": "RIG", "project_dir": p, "sheet": 0})
    ok("simulated_skin_passes", after["status"] == "pass", (after["failing"], after["problems"], [w["measures"] for w in after["worst_frames"][:2]]))
    ok("shapes_are_played", all(len(v) == 2 for v in after["shape_keys_played"].values()), after["shape_keys_played"])
    ok("fingerprints_agree", r["rig_fingerprint"] == after["rig_fingerprint"])

    # volume in the hardest frame, closed by the size of the tube's middle ring: the plain weights pinch it
    SM = runpy.run_path(os.path.join(S.B, "skin_metrics.py"))

    def narrow(with_shapes):
        SM["assign_action"](rig, meshes, bpy.data.actions["bend"])
        for m in meshes:
            for kb in m.data.shape_keys.key_blocks[1:]:
                kb.mute = not with_shapes
        bpy.context.scene.frame_set(3)
        co = SM["positions"](meshes)
        rings = co.reshape(-1, 24, 3)
        return min(np.linalg.norm(q[:, None] - q[None], axis=2).max(1).min() for q in rings) / (2 * S.RADIUS)
    plain, sim = narrow(False), narrow(True)
    ok("less_pinched", sim > plain + .03, (plain, sim))
    for m in meshes:
        for kb in m.data.shape_keys.key_blocks[1:]:
            kb.mute = False

    # at rest the shape is the original one
    rest = SM["rest_positions"](rig, meshes)
    ok("rest_shape_kept", np.abs(rest[:24, 2]).max() < 1e-6 and abs(np.linalg.norm(rest[0, :2]) - S.RADIUS) < 1e-6)

    # running it again replaces the shapes, other keys of the mesh stay
    meshes[0].shape_key_add(name="FACE_smile", from_mix=False)
    r2 = flesh({**a, "mode": "fit"})
    names = [k.name for k in meshes[0].data.shape_keys.key_blocks]
    ok("fit_twice", r2["ok"] and names.count("SKIN_000") == 1 and "FACE_smile" in names and len([n for n in names if n.startswith("SKIN_")]) == r2["shapes"], names)
    ok("fit_twice_still_passes", check({"rig": "RIG", "project_dir": p, "sheet": 0})["status"] == "pass")

    # what "fit" has to refuse
    S.clip(rig, "wave", 10, n=6)
    r = flesh({**a, "mode": "fit"})
    ok("refuses_clip_nobody_simulated", not r["ok"] and any(x.startswith("wave:") for x in r.get("problems", [])), r)
    ok("leave_out_needs_reason", not flesh({**a, "mode": "fit", "leave_out": [{"name": "wave"}]})["ok"])
    ok("leave_out_with_reason", flesh({**a, "mode": "fit", "leave_out": [{"name": "wave", "reason": "test clip"}]})["ok"])
    bpy.data.actions.remove(bpy.data.actions["wave"])
    fc = [f for f in SM["C"].action_fcurves(bpy.data.actions["nod"]) if f.data_path.startswith("pose")][0]
    fc.keyframe_points[4].co[1] += math.radians(8)
    fc.update()
    r = flesh({**a, "mode": "fit"})
    ok("refuses_changed_clip", not r["ok"] and any("nod: the clip was changed" in x for x in r.get("problems", [])), r)
    r = flesh({**a, "mode": "simulate"})
    ok("changed_clip_is_done_again", r["ok"] and (r["frames_new"], r["frames_kept"]) == (9, 9), r)
    ok("unknown_stiff_bone", not flesh({**a, "mode": "simulate", "stiff": ["paw"]})["ok"])
    ok("unknown_mode", not flesh({**a, "mode": "bake"})["ok"])
    # lids and lips have shapes of their own: their points stay with the weights
    g = meshes[1].vertex_groups.new(name="QA_mouth")
    g.add(list(range(480, 504)), 1, "REPLACE")
    skins = [{"mesh": "SKIN0"}, {"mesh": "SKIN1", "ignore_group": "QA_mouth"}]
    r = flesh({**a, "mode": "fit", "skins": skins})
    ok("new_group_means_new_simulation", not r["ok"] and any("body or its weights" in x for x in r["problems"]), r)
    flesh({**a, "mode": "simulate", "skins": skins})
    r = flesh({**a, "mode": "fit", "skins": skins, "shapes": 18, "smooth": 0})
    sk = meshes[1].data.shape_keys.key_blocks
    off = max(max((k.data[i].co - sk[0].data[i].co).length for i in range(480, 504)) for k in sk if k.name.startswith("SKIN_"))
    ok("ignored_points_stay_with_the_weights", r["ok"] and off < 1e-5, (r.get("error"), off))
    shutil.rmtree(p)

    bad = [n for n, good in RESULTS if not good]
    print(json.dumps({"passed": len(RESULTS) - len(bad), "failed": bad}))
    return {"ok": not bad, "passed": len(RESULTS) - len(bad), "failed": bad}


def run(args):
    return main()


if __name__ == "__main__":
    if not main()["ok"]:
        sys.exit(1)
