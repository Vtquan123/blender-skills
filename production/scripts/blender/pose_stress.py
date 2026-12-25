"""Combined-pose test of a skin (deformation-prep step 9, gate G4d).

rom_test.py bends one joint at a time. Skin breaks when several joints work together: the armpit while both front legs
swing, the throat while the head turns and nods. This test takes the approved motion contract
(working/motion-limits.json, gate G1d) and poses the rig:
  ends     every joint at both ends of its range and half way
  poses    the named poses of the contract
  random   random poses of the whole body inside the ranges and group budgets (at least 100)
  hunt     starts from the worst of these and changes the joints step by step towards worse skin
Every pose has to stay within the limits (motion_rules.LIMITS["skin"], stricter ones from the contract). One bad pose
fails the gate. The seed follows from the contract, so a passing seed cannot be picked; a reviewer passes another one.

The remedy for a failure is a better skin or rig. A smaller range changes the contract, and the user has to approve it again.

args:
    project_dir  (str, required)   reads working/motion-limits.json, writes reports/pose-stress.json, gate-G4d.json, stress-sheet.png
    seed         (int, optional)   another seed, for a reviewer; the result then goes to `out` and never to gate-G4d.json
    out          (str)             folder for the files of a run with `seed`
    random       (int)             more random poses than the contract asks for (never fewer)
    hunt         (int, 120)        poses tried by the search; at least 60 in a gate run
    sheet        (int, 6)          number of worst poses in the picture sheet, 0 = none
"""
import importlib.util
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Euler, Vector


def _load_metrics():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skin_metrics.py")
    spec = importlib.util.spec_from_file_location("skin_metrics", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["skin_metrics"] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load_metrics()
C, RULES = M.C, M.RULES


class Poser:
    """Sets poses given as {joint: value} with the joints of the contract."""

    def __init__(self, contract, project):
        self.rig = bpy.data.objects.get(contract["rig"])
        if self.rig is None or self.rig.type != "ARMATURE":
            raise ValueError(f"rig {contract['rig']} not found")
        self.project, self.joints = project, {j["name"]: j for j in contract["joints"]}
        lost = sorted({j["control"] for j in contract["joints"]} - set(self.rig.pose.bones.keys()))
        if lost:
            raise ValueError(f"controls not found: {', '.join(lost)}")
        self.groups = contract.get("groups") or []
        self.hook, self.hook_note, self.hook_changes = None, None, 0.0
        h = contract.get("hook")
        if h:
            path = h["script"].replace("${project}", project)
            spec = importlib.util.spec_from_file_location("u3d_pose_hook", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.hook, self.hook_args, self.hook_note = mod.after_pose, h.get("args") or {}, h.get("limits_joints")

    def set(self, values):
        pb = self.rig.pose.bones
        for b in pb:
            b.matrix_basis.identity()
        ctl = {}
        for n, v in values.items():
            j = self.joints[n]
            e = ctl.setdefault(j["control"], {"local": [0, 0, 0], "rig": [0, 0, 0], "lloc": [0, 0, 0], "rloc": [0, 0, 0]})
            i, space = "XYZ".index(j["axis"]), j.get("space", "local")
            if j.get("channel", "rot") == "rot":
                e[space][i] += math.radians(v)
            else:
                e["lloc" if space == "local" else "rloc"][i] += v
        for n, e in ctl.items():
            b = pb[n]
            R = b.bone.matrix_local.to_3x3()
            q = (R.inverted() @ Euler(e["rig"]).to_matrix() @ R).to_quaternion() @ Euler(e["local"]).to_quaternion()
            if b.rotation_mode == "QUATERNION":
                b.rotation_quaternion = q
            elif b.rotation_mode == "AXIS_ANGLE":
                ax, a = q.to_axis_angle()
                b.rotation_axis_angle = (a, *ax)
            else:
                b.rotation_euler = q.to_euler(b.rotation_mode)
            b.location = Vector(e["lloc"]) + R.inverted() @ Vector(e["rloc"])
        bpy.context.view_layer.update()
        if self.hook:
            before = {n: pb[n].matrix_basis.to_quaternion() for n in ctl}
            self.hook(self.rig, self.project, **self.hook_args)
            bpy.context.view_layer.update()
            for n, q in before.items():
                self.hook_changes = max(self.hook_changes, math.degrees(q.rotation_difference(pb[n].matrix_basis.to_quaternion()).angle))

    def values(self, u):
        """-1..1 per joint → values inside the ranges and the budgets of the groups."""
        u = dict(u)
        for g in self.groups:
            n = math.sqrt(sum(u[k] ** 2 for k in g["joints"]))
            b = float(g.get("budget", 1.5))
            if n > b:
                for k in g["joints"]:
                    u[k] *= b / n
        return {k: (self.joints[k]["range"][1] if x > 0 else -self.joints[k]["range"][0]) * x for k, x in u.items()}


def fk_on(rig):
    """Rigify limbs to FK, so that the *_fk controls move them. Returns the earlier values."""
    old = {}
    for b in rig.pose.bones:
        if "IK_FK" in b.keys():
            old[b.name] = b["IK_FK"]
            b["IK_FK"] = 1.0
    rig.update_tag()
    return old


def run(args: dict) -> dict:
    project = args.get("project_dir")
    if not project:
        return C.result_error("project_dir required")
    path = RULES.contract_path(project)
    if not os.path.exists(path):
        return C.result_error(f"{path} not found: write the motion contract first (deformation-prep/references/motion-contract.md)")
    contract = RULES.load_contract(project)
    errors, _ = RULES.contract_problems(contract)
    if errors:
        return C.result_error("motion-limits.json has errors: " + "; ".join(errors))
    sha = RULES.sha256(path)
    review = args.get("seed") is not None
    if review and not args.get("out"):
        return C.result_error("a run with its own seed needs `out`: it must not replace the gate")
    limits, loosened, _ = RULES.resolve("skin", contract.get("thresholds"))
    try:
        poser = Poser(contract, project)
    except (ValueError, OSError, AttributeError) as exc:
        return C.result_error(str(exc))
    rig = poser.rig
    names = [s["mesh"] for s in contract["skins"]]
    lost = [n for n in names if bpy.data.objects.get(n) is None]
    if lost:
        return C.result_error(f"meshes not found: {', '.join(lost)}")
    state = M.ActionState(rig, [bpy.data.objects[n] for n in names])
    ikfk = fk_on(rig)
    results, U = {}, {}
    try:
        state.clear()
        try:
            skin = M.Skin(rig, contract["skins"])
        except ValueError as exc:
            return C.result_error(str(exc))
        joints = list(poser.joints)

        def judge(label, values, u=None):
            poser.set(values)
            m, info = skin.measure(M.positions(skin.meshes))
            results[label] = {"measures": m, "failing": M.failing(m, limits), **info, "values": {k: round(v, 4) for k, v in values.items()}}
            if u is not None:
                U[label] = u
            return m

        poser.set({})
        rest_m, _ = skin.measure(M.positions(skin.meshes))
        for n, j in poser.joints.items():
            for part in (0.5, 1.0):
                for end in j["range"]:
                    if end:
                        u = {k: 0.0 for k in joints}
                        u[n] = part * (1 if end > 0 else -1)
                        judge(f"{n} {end * part:g}", {n: end * part}, u)
        for p in contract.get("poses") or []:
            judge("pose " + p["name"], p["set"])
        seed = int(args["seed"]) if review else RULES.seed_of(sha)
        rng = np.random.default_rng(seed)
        count = max(int(args.get("random") or 0), int(contract.get("random", RULES.MIN_RANDOM)))
        for i in range(count):
            u = dict(zip(joints, rng.uniform(-1, 1, len(joints))))
            judge(f"random {i:03d}", poser.values(u), u)
        # the search: a hill climb from the worst poses found so far
        hunt = int(args.get("hunt", 120))
        hunt = max(hunt, 60) if not review else hunt
        starts = sorted(U, key=lambda k: -M.danger(results[k]["measures"]))[:4]
        for s, label in enumerate(starts):
            best, val, step = dict(U[label]), M.danger(results[label]["measures"]), .35
            for i in range(hunt // max(len(starts), 1)):
                u = {k: float(np.clip(v + rng.normal(0, step) * (rng.random() < .5), -1, 1)) for k, v in best.items()}
                d = M.danger(judge(f"hunt {s}.{i:02d}", poser.values(u), u))
                if d > val:
                    best, val = u, d
                else:
                    step = max(step * .93, .08)
        worst = sorted(results, key=lambda k: (-M.score(results[k]["measures"], limits), -M.danger(results[k]["measures"])))
        folder = args["out"] if review else os.path.join(project, "reports")
        sheet = None
        if int(args.get("sheet", 6)):
            shown = []                                          # one picture per place, not six of the same crease
            for near in (.08, 0.0):
                for k in worst:
                    spot = np.array(results[k]["at_rest_m"])
                    if len(shown) < int(args.get("sheet", 6)) and k not in shown and \
                            all(np.linalg.norm(spot - np.array(results[o]["at_rest_m"])) >= near * skin.size for o in shown):
                        shown.append(k)
            shots = [{"label": k, "info": results[k], "pose": (lambda v=results[k]["values"]: poser.set(v))} for k in shown]
            sheet = M.sheet(os.path.join(folder, "stress-sheet.png"), shots, skin.size, skin.meshes)
        prints = M.fingerprint(rig, skin.meshes)
    finally:
        for n, v in ikfk.items():
            rig.pose.bones[n]["IK_FK"] = v
        state.restore()

    kinds = {"ends": lambda k: not k.startswith(("pose ", "random ", "hunt ")), "poses": lambda k: k.startswith("pose "),
             "random": lambda k: k.startswith("random "), "hunt": lambda k: k.startswith("hunt ")}
    table = {}
    for kind, f in kinds.items():
        rows = [r for k, r in results.items() if f(k)]
        table[kind] = {"poses": len(rows), "clean": sum(not r["failing"] for r in rows),
                       **{k: (min if k.endswith("_min") else max)(r["measures"][k] for r in rows) for k in limits if rows}}
    bad = [k for k in worst if results[k]["failing"]]
    notes = [f"{len(bad)} of {len(results)} poses break a limit; worst: {', '.join(bad[:5])}"] if bad else []
    notes += loosened
    if poser.hook_changes > .5 and not poser.hook_note:
        notes.append(f"the hook changed joints by up to {poser.hook_changes:.1f} deg without saying so (hook.limits_joints): the tested pose is not the one asked for")
        bad.append("hook")
    if any(M.RULES.broken(k, rest_m[k], v) for k, v in limits.items()):
        notes.append(f"the skin is not at rest with all controls at zero: {rest_m}")
        bad.append("rest")
    if skin.ignored_pct:
        notes.append(f"{skin.ignored_pct} % of the faces were not checked (ignore_group)")
    report = {"seed": seed, "limits_sha256": sha, "limits": limits, "size_m": round(skin.size, 4), "summary": table, "worst": {k: results[k] for k in worst[:20]},
              "failing_poses": bad, "ignored_pct": skin.ignored_pct, "hook_changed_deg": round(poser.hook_changes, 2), "rig_fingerprint": prints, "sheet": sheet, "at": C.now_iso()}
    C.write_json(os.path.join(folder, "pose-stress.json"), report)
    gate = {"gate": "G4d", "status": "fail" if bad else "pass",
            "metrics": {"limits_sha256": sha, "poses": len(results), "failing": len(bad), "summary": table, "seed": seed, "sheet": sheet and sheet["path"]},
            "thresholds": limits, "rig_fingerprint": prints, "notes": notes, "at": C.now_iso()}
    if not review:
        C.write_gate(os.path.join(folder, "gate-G4d.json"), gate)
    return C.result_ok(gate=gate, worst=[{"pose": k, **{q: results[k][q] for q in ("failing", "measures", "at_rest_m", "bend_deg")}} for k in worst[:8]])
