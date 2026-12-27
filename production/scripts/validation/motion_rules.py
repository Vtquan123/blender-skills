"""Rules for rigs and clips: built-in limits for skin and motion, the motion contract, and what must be true before
the user is asked to approve. Plain Python, no bpy, no PyYAML; used by the Blender scripts and by gates.py.

Why limits are built in: with an empty threshold a gate could measure 46 faces passing through each other and still
report "nothing failing". Here an empty threshold means the built-in limit. A stricter value is taken as it is. A looser
one needs a reason the user can read: {"value": 3.0, "reason": "..."}.

Guide: .claude/skills/deformation-prep/references/motion-contract.md
"""
import hashlib
import json
import os

CONTRACT = os.path.join("working", "motion-limits.json")
# measure: (limit, "max" or "min"). Lengths are fractions of the size of the skin (bounding box diagonal).
LIMITS = {
    "G4c": {"volume_loss_max": 0.35, "pinch_max": 0.6, "stretch_max": 2.5, "self_intersections_max": 0},
    "skin": {"fold_length_max": 0.02,      # edges bent > 50 deg more than at rest, summed length
             "sharp_length_max": 0.0,      # the same for > 90 deg
             "intersections_max": 0,       # pairs of faces passing through each other that do not at rest
             "gap_max": 0.0005,            # opening between points that lie on each other at rest (seams between meshes)
             "stretch_max": 2.5,           # 99.9th percentile of edge length / rest
             "squash_min": 0.2},           # 0.1th percentile
    "G5": {"loop_seam_max_deg": 1.0, "foot_slide_max": 0.005},          # slide per frame, fraction of the size
}
BASIS = ("measured", "source", "user", "estimate")
MIN_RANDOM = 100
SIDE_REPORTS = ("motion-qa", "deform-check")        # a clip gate cannot be approved without them


def loose(name, value, limit):
    return value < limit if name.endswith("_min") else value > limit


def broken(name, value, limit):
    """The measured value breaks its limit. Not measured (None) counts as broken."""
    return value is None or (value < limit if name.endswith("_min") else value > limit)


def resolve(group, given=None):
    """(limits to use, notes, errors). given: {name: number | null | {"value", "reason"}}"""
    out, notes, errors = dict(LIMITS[group]), [], []
    for name, v in (given or {}).items():
        if v is None or name not in out:
            if name not in out and v is not None:
                errors.append(f"{group}.{name} is not a known limit ({', '.join(out)})")
            continue
        reason = ""
        if isinstance(v, dict):
            v, reason = v.get("value"), str(v.get("reason") or "").strip()
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            errors.append(f"{group}.{name} must be a number")
            continue
        if loose(name, v, out[name]):
            if not reason:
                errors.append(f"{group}.{name} = {v} is looser than the built-in {out[name]}: give a reason the user can read")
                continue
            notes.append(f"{group}.{name} loosened from {out[name]} to {v}: {reason}")
        out[name] = v
    return out, notes, errors


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def contract_path(project):
    return os.path.join(project, CONTRACT)


def load_contract(project):
    with open(contract_path(project), encoding="utf-8") as fh:
        return json.load(fh)


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def contract_problems(c):
    """(errors, notes) of working/motion-limits.json. Notes are what the user should read before approving."""
    if not isinstance(c, dict):
        return ["motion-limits.json must be an object"], []
    err, notes = [], []
    if str(c.get("notes", "")).startswith("EXAMPLE"):
        err.append("this is still the example from the template: replace every value, then the notes")
    if not str(c.get("rig") or "").strip():
        err.append("rig is empty")
    skins = c.get("skins")
    if not isinstance(skins, list) or not skins or not all(isinstance(s, dict) and s.get("mesh") for s in skins):
        err.append('skins must list the meshes that bend: [{"mesh": "SM_x"}]. Meshes that share a seam belong in one list')
        skins = []
    for s in skins:
        if s.get("ignore_group"):
            if not str(s.get("reason") or "").strip():
                err.append(f"skin {s['mesh']}: ignore_group needs a reason (what checks these faces instead)")
            else:
                notes.append(f"{s['mesh']}: faces of group {s['ignore_group']} are not checked: {s['reason']}")
    joints, names = c.get("joints") or [], set()
    if not joints:
        err.append("joints is empty")
    estimates = []
    for i, j in enumerate(joints):
        if not isinstance(j, dict):
            err.append(f"joints[{i}] must be an object")
            continue
        n = j.get("name")
        where = n or f"joints[{i}]"
        if not n or n in names:
            err.append(f"joints[{i}]: name is missing or used twice")
        names.add(n)
        if not j.get("control"):
            err.append(f"{where}: control is missing")
        if j.get("channel", "rot") not in ("rot", "loc") or j.get("axis") not in ("X", "Y", "Z") or j.get("space", "local") not in ("local", "rig"):
            err.append(f"{where}: channel rot|loc, axis X|Y|Z, space local|rig")
        r = j.get("range")
        if not isinstance(r, list) or len(r) != 2 or not all(_number(v) for v in r) or not r[0] <= 0 <= r[1] or r[0] == r[1]:
            err.append(f"{where}: range must be [low, high] around 0 (degrees, or metres for loc)")
        if j.get("basis") not in BASIS:
            err.append(f"{where}: basis must be one of {', '.join(BASIS)}")
        elif j["basis"] in ("source", "measured") and not str(j.get("source") or "").strip():
            err.append(f"{where}: basis {j['basis']} needs source (link, picture or measurement)")
        elif j["basis"] == "estimate":
            estimates.append(where)
    if estimates:
        notes.append(f"{len(estimates)} of {len(joints)} ranges are estimates: {', '.join(map(str, estimates[:12]))}")
    for g in c.get("groups") or []:
        missing = [n for n in g.get("joints") or [] if n not in names]
        if not g.get("name") or not g.get("joints") or missing:
            err.append(f"group {g.get('name')}: needs a name and known joints (unknown: {missing})")
        b = g.get("budget", 1.5)
        if not _number(b) or b < 1:
            err.append(f"group {g.get('name')}: budget must be 1 or more (1 = one joint may reach its end)")
        else:
            notes.append(f"{g.get('name')}: the joints together stay within {b} (1 = one joint at its end)")
    ranges = {j.get("name"): j.get("range") for j in joints if isinstance(j, dict)}
    for p in c.get("poses") or []:
        if not p.get("name") or not isinstance(p.get("set"), dict) or not p["set"]:
            err.append(f"pose {p.get('name')}: needs a name and set {{joint: value}}")
            continue
        for n, v in p["set"].items():
            r = ranges.get(n)
            if n not in names:
                err.append(f"pose {p['name']}: unknown joint {n}")
            elif not _number(v) or not isinstance(r, list) or len(r) != 2 or not r[0] <= v <= r[1]:
                err.append(f"pose {p['name']}: {n} = {v} is outside its range {r}")
    if len(joints) > 1 and not c.get("poses"):
        err.append("poses is empty: name the poses the clips will need (longest step, crouch, head down, ...)")
    clips = c.get("clips")
    if not isinstance(clips, list) or not all(isinstance(k, dict) and k.get("name") for k in clips):
        err.append('clips must be a list of {"name", "loop"} (empty only for a rig without animation)')
    rnd = c.get("random", MIN_RANDOM)
    if not isinstance(rnd, int) or isinstance(rnd, bool) or rnd < MIN_RANDOM:
        err.append(f"random must be a whole number of at least {MIN_RANDOM}")
    hook = c.get("hook")
    if hook is not None:
        if not isinstance(hook, dict) or not hook.get("script"):
            err.append("hook needs script (a file with after_pose(rig, project_dir, **args))")
        elif hook.get("limits_joints"):
            notes.append(f"the hook changes poses: {hook['limits_joints']}")
    _, n2, e2 = resolve("skin", c.get("thresholds"))
    return err + e2, notes + n2


def seed_of(contract_sha):
    """The seed follows from the approved contract, so nobody can pick the seed that happens to pass."""
    return int(contract_sha[:8], 16)


def _read(project, name):
    p = os.path.join(project, "reports", name)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def same_rig(a, b):
    """Two reports measured the same rig and the same meshes. None when one of them does not say."""
    if not a or not b:
        return None
    common = set(a) & set(b)
    return bool(common) and "rig" in common and all(a[k] == b[k] for k in common)


def contract_state(project):
    """Problem with the contract as text, or None: approved and unchanged since."""
    g = _read(project, "gate-G1d.json")
    if g is None:
        return "G1d is missing: write working/motion-limits.json, run gates.py limits and let the user approve it"
    if not os.path.exists(contract_path(project)):
        return f"{CONTRACT} is missing"
    if not g.get("approved_by") or g.get("status") == "fail":
        return "G1d (motion limits) is not approved"
    if (g.get("metrics") or {}).get("limits_sha256") != sha256(contract_path(project)):
        return f"{CONTRACT} changed after the user approved it: run gates.py limits and ask again"
    return None


def approval_blockers(project, gate, is_waived=lambda name: False, poses=True):
    """What has to be done before the user is asked about G4c (skin) or G5 (clips); [] when nothing is missing.
    poses=False: the plan skips the free poses in the open (motion first: the skin is made for the clips), so G4d is not
    asked for; the clip reports still have to agree on one rig."""
    if gate not in ("G4c", "G5"):
        return []
    out = []
    state = contract_state(project)
    if state:
        out.append(state)
    g4d = _read(project, "gate-G4d.json") if poses else _read(project, "deform-check.json")
    if not poses:
        pass
    elif g4d is None:
        out.append("G4d is missing: run pose_stress.py")
    else:
        if g4d.get("status") != "pass" and not is_waived("G4d"):
            out.append(f"G4d (combined poses) is {g4d.get('status')}")
        if (g4d.get("metrics") or {}).get("limits_sha256") != (sha256(contract_path(project)) if os.path.exists(contract_path(project)) else None):
            out.append("G4d was measured with other motion limits: run pose_stress.py again")
        if not (g4d.get("metrics") or {}).get("sheet"):
            out.append("G4d has no picture sheet of the worst poses: run pose_stress.py with sheet")
    rig = (g4d or {}).get("rig_fingerprint")
    reports = {"gate-G4b": "gate-G4b.json", "gate-G4c": "gate-G4c.json"} if gate == "G4c" else {n: n + ".json" for n in SIDE_REPORTS}
    for name, fn in reports.items():
        r = _read(project, fn)
        short = name.replace("gate-", "")
        if r is None:
            out.append(f"{name} is missing")
            continue
        if r.get("status") != ("needs_review" if short == "G4c" else "pass") and not is_waived(short) and not (short == "G4c" and r.get("status") == "pass"):
            out.append(f"{name} is {r.get('status')}")
        if rig and same_rig(rig, r.get("rig_fingerprint")) is not True:
            out.append(f"{name} was measured on another version of the rig or skin than {'G4d' if poses else 'deform-check'} (or does not say): run it again")
    if gate == "G5" and os.path.exists(contract_path(project)):
        want = {c["name"] for c in load_contract(project).get("clips") or []}
        for name in SIDE_REPORTS:
            r = _read(project, name + ".json") or {}
            have = r.get("clips") or (r.get("metrics") or {}).get("clips") or {}
            lost = sorted(n for n in want if n not in have and "AN_" + n not in have)
            if r and lost:
                out.append(f"{name} did not measure: {', '.join(lost)}")
    return out
