"""Skin quality under real clips (gate G5 side report): folds, faces through each other, open seams, crushed edges.

The ROM test bends one joint at a time, pose_stress.py bends many; this looks at the clips that are delivered, on every
frame. All meshes of the skin are judged together (head and body as two objects are one skin). Measures and limits are
those of pose_stress.py (motion_rules.LIMITS["skin"]); one bad frame fails the report.

  fold_length_max, sharp_length_max   edges bent > 50 / > 90 deg more than at rest, as a fraction of the size
  intersections_max                   pairs of faces passing through each other that do not at rest
  gap_max                             opening between points that lie on each other at rest
  stretch_max, squash_min             edge length / rest
  fold_verts, clusters                vertices with a crease (>= 60 deg), grouped, with their mean bone weights and worst
                                      frames, so the fix can be aimed (refine / transfers in skin_weights.py)
  flipped                             triangles turned > 120 deg from their neighbours (information)

args:
    rig          (str, required)
    mesh         (str)                   one skinned mesh, or
    skins        (list[dict])            [{"mesh", "ignore_group", "reason"}]; default: the skins of working/motion-limits.json
    clips        (list[str])             actions to check ("AN_" optional); default: the clips of working/motion-limits.json
    step         (int, 1)                frame step. Above 1 the report cannot pass: a crease of one frame would be missed
    crease_limit (float, 0.5)            for fold_verts: 1 - cos of the extra bend
    ikfk         (dict, optional)        {"upper_arm_parent.L": 0.0, ...} rest values restored after the check
    store_group  (bool, False)           write vertex group "fold" (not deforming; delete before export); first mesh only
    thresholds   (dict, optional)        stricter limits; a looser one needs {"value", "reason"}. fold_verts_max, flipped_max
                                         and edge_min still work
    sheet        (int, 6)                pictures of the worst frames → reports/clips-sheet.png, 0 = none
    project_dir  (str, optional)         write reports/deform-check.json

Corrective shapes have to be keyed in the clip. Slots of the action for shape keys are played with it.
"""
import importlib.util
import os
import sys
from collections import defaultdict

import bpy
import numpy as np


def _load_common():
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
    path = os.path.join(here, "u3d_common.py")
    if os.path.exists(path):
        spec = importlib.util.spec_from_file_location("u3d_common", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["u3d_common"] = mod
        spec.loader.exec_module(mod)
        return mod
    if "u3d_common" in sys.modules:
        return sys.modules["u3d_common"]
    raise ImportError("u3d_common.py not found")


C = _load_common()


def _load_metrics():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skin_metrics.py")
    spec = importlib.util.spec_from_file_location("skin_metrics", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["skin_metrics"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load_metrics()


def _reset(rig, ikfk):
    for pb in rig.pose.bones:
        pb.matrix_basis.identity()
    for n, v in (ikfk or {}).items():
        if n in rig.pose.bones:
            rig.pose.bones[n]["IK_FK"] = v


def run(args: dict) -> dict:
    rig = bpy.data.objects.get(args.get("rig", ""))
    project = args.get("project_dir")
    contract = {}
    if project and os.path.exists(M.RULES.contract_path(project)):
        contract = M.RULES.load_contract(project)
    skins = args.get("skins") or ([{"mesh": args["mesh"]}] if args.get("mesh") else contract.get("skins")) or []
    if rig is None or not skins or any(bpy.data.objects.get(s["mesh"]) is None for s in skins):
        return C.result_error("rig and mesh (or skins) required")
    left_out = sorted({s["mesh"] for s in contract.get("skins") or []} - {s["mesh"] for s in skins})
    names = args.get("clips") or [c["name"] for c in contract.get("clips") or []]
    given = {**(contract.get("thresholds") or {}), **(args.get("thresholds") or {})}
    old_style = {k: given.pop(k) for k in ("fold_verts_max", "flipped_max", "edge_min") if k in given}
    limits, loosened, problems = M.RULES.resolve("skin", given)
    if left_out:
        problems.append(f"not checked, although motion-limits.json lists them: {', '.join(left_out)}")
    if not names:
        problems.append("no clips given")
    step = max(1, int(args.get("step", 1)))
    if step > 1:
        problems.append(f"only every {step}th frame was checked: run again with step 1")
    lim = float(args.get("crease_limit", 0.5))
    ikfk = args.get("ikfk")
    sc = bpy.context.scene
    meshes = [bpy.data.objects[s["mesh"]] for s in skins]
    ad = rig.animation_data or rig.animation_data_create()
    state = M.ActionState(rig, meshes)
    switches = {b.name: b["IK_FK"] for b in rig.pose.bones if "IK_FK" in b.keys()}
    clips, frames, failing, keyed = {}, [], [], {}
    try:
        state.clear()
        try:
            skin = M.Skin(rig, skins)
        except ValueError as exc:
            return C.result_error(str(exc))
        rest, T, pairs = skin.rest, skin.T, skin.pairs
        nv = len(rest)
        cos0 = np.cos(np.radians(skin.angle0))
        score, worst_f = np.zeros(nv), np.zeros(nv, dtype=int)
        for name in names:
            act = bpy.data.actions.get(name) or bpy.data.actions.get("AN_" + name)
            if act is None:
                problems.append(f"{name}: clip not found")
                continue
            _reset(rig, ikfk)
            for m in meshes:
                if m.data.shape_keys:
                    for k in m.data.shape_keys.key_blocks[1:]:
                        k.value = 0.0
            keyed[name] = M.assign_action(rig, meshes, act)
            silent = [m.name for m in meshes if m.data.shape_keys and m.data.shape_keys.name not in keyed[name]]
            if contract.get("hook") and silent:
                problems.append(f"{name}: the corrective shapes of {', '.join(silent)} are not keyed in this clip (one action, one slot per shape-key block)")
            f0, f1 = (int(round(x)) for x in act.frame_range)
            c = {"frames": 0, "frames_failing": 0, "fold_verts_frame_max": 0, "crease_max": 0.0, "flipped_max": 0, "edge_min": 1.0}
            still = True
            before = None
            for f in range(f0, f1 + 1, step):
                sc.frame_set(f)
                co = M.positions(meshes)
                still = still and (before is None or float(np.abs(co - before).max()) < 1e-5 * skin.size)
                before = co
                m, info = skin.measure(co)
                n = skin._n
                for k, v in m.items():
                    c[k] = (min if k.endswith("_min") else max)(c.get(k, v), v)
                bad = M.failing(m, limits)
                c["frames"] += 1
                c["frames_failing"] += bool(bad)
                frames.append({"clip": name, "frame": f, "measures": m, "failing": bad, **info})
                crease = np.clip(cos0 - np.einsum("ij,ij->i", n[pairs[:, 0]], n[pairs[:, 1]]), 0, None)
                vs = np.zeros(nv)
                for k in (0, 1):
                    np.maximum.at(vs, skin.edge[:, k], crease)
                upd = vs > score
                score[upd] = vs[upd]
                worst_f[upd] = f
                acc = np.zeros_like(n)
                np.add.at(acc, pairs[:, 0], n[pairs[:, 1]])
                np.add.at(acc, pairs[:, 1], n[pairs[:, 0]])
                acc /= np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
                c["fold_verts_frame_max"] = max(c["fold_verts_frame_max"], int((vs > lim).sum()))
                c["crease_max"] = max(c["crease_max"], round(float(crease.max()), 3))
                c["flipped_max"] = max(c["flipped_max"], int((np.einsum("ij,ij->i", n, acc) < -0.5).sum()))
                c["edge_min"] = min(c["edge_min"], round(float((np.linalg.norm(co[skin.edges[:, 0]] - co[skin.edges[:, 1]], axis=1) / skin.len0).min()), 3))
            clips[name] = c
            if still and f1 > f0:
                problems.append(f"{name}: the skin does not move")
            failing += [f"{name}.{k}" for k, v in limits.items() if M.RULES.broken(k, c.get(k), v)]
        order = sorted(range(len(frames)), key=lambda i: (-M.score(frames[i]["measures"], limits), -M.danger(frames[i]["measures"])))
        worst, seen = [], set()
        for i in order:                                         # neighbouring frames show the same fault
            k = (frames[i]["clip"], frames[i]["frame"] // 4)
            if k not in seen:
                seen.add(k)
                worst.append(frames[i])
            if len(worst) == 12:
                break
        sheet = None
        if project and int(args.get("sheet", 6)) and worst:
            def go(f):
                M.assign_action(rig, meshes, bpy.data.actions.get(f["clip"]) or bpy.data.actions["AN_" + f["clip"]])
                sc.frame_set(f["frame"])
            shots = [{"label": f"{f['clip']} frame {f['frame']}", "info": f, "pose": (lambda f=f: go(f))} for f in worst[:int(args.get("sheet", 6))]]
            sheet = M.sheet(os.path.join(project, "reports", "clips-sheet.png"), shots, skin.size, meshes)
        prints = M.fingerprint(rig, meshes)
    finally:
        for n, v in switches.items():
            rig.pose.bones[n]["IK_FK"] = v
        state.restore()

    owner = np.concatenate([[[i, v] for v in range(len(m.data.vertices))] for i, m in enumerate(meshes)])
    bad = np.where(score > lim)[0]
    cl = defaultdict(list)
    for vi in bad:
        cl[tuple((rest[vi] // (0.05 * skin.size)).astype(int))].append(vi)
    clusters = []
    for _, vs in sorted(cl.items(), key=lambda x: -len(x[1]))[:10]:
        w = defaultdict(float)
        for vi in vs:
            m = meshes[owner[vi][0]]
            for g in m.data.vertices[int(owner[vi][1])].groups:
                w[m.vertex_groups[g.group].name] += g.weight / len(vs)
        clusters.append({"verts": len(vs), "centre": [round(float(x), 3) for x in rest[vs].mean(0)],
                         "frames": sorted({int(worst_f[v]) for v in vs})[:6],
                         "weights": sorted(((a, round(b, 2)) for a, b in w.items()), key=lambda x: -x[1])[:5]})
    if args.get("store_group"):
        mesh = meshes[0]
        g = mesh.vertex_groups.get("fold") or mesh.vertex_groups.new(name="fold")
        g.remove(list(range(len(mesh.data.vertices))))
        for vi in np.where(score[:len(mesh.data.vertices)] > 0.05)[0]:
            g.add([int(vi)], float(min(score[vi] / 2.0, 1.0)), "REPLACE")
    metrics = {"fold_verts": int(len(bad)), "crease_limit": lim, "clips": clips, "clusters": clusters}
    if old_style.get("fold_verts_max") is not None and metrics["fold_verts"] > old_style["fold_verts_max"]:
        failing.append("fold_verts")
    for nm, c in clips.items():
        if old_style.get("flipped_max") is not None and c["flipped_max"] > old_style["flipped_max"]:
            failing.append(f"{nm}.flipped")
        if old_style.get("edge_min") is not None and c["edge_min"] < old_style["edge_min"]:
            failing.append(f"{nm}.edge_min")
    out = {"status": "fail" if failing or problems else "pass", "metrics": metrics, "failing": failing, "problems": problems,
           "notes": loosened + ([f"{skin.ignored_pct} % of the faces were not checked (ignore_group)"] if skin.ignored_pct else []),
           "worst_frames": worst, "shape_keys_played": keyed, "thresholds": {**limits, **old_style}, "meshes": [m.name for m in meshes],
           "rig_fingerprint": prints, "sheet": sheet and sheet["path"], "sheet_order": sheet and sheet["order"], "at": C.now_iso()}
    if project:
        C.write_json(os.path.join(project, "reports", "deform-check.json"), out)
    return C.result_ok(**out)
