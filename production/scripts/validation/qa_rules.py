"""Rules shared by the gate runner: which gates and QA agents a project needs, and what a verdict must hold.

Plain Python, no bpy, no PyYAML. Guide: .claude/skills/qa-review/references/production-gates.md
"""
import hashlib
import json
import os
import re

ROUTES = {                      # what the result is judged against → gates every project of that route needs
    "source": ["G0", "G1"],             # an existing model
    "reference": ["G1", "G1a", "G2a"],  # pictures and at least one real size
    "brief": ["G1", "G1b", "G1c", "G1a", "G2a"],    # words only: brief, chosen blockout, then as reference
}
AGENTS = ("qa-visual", "qa-motion", "qa-adversary")
SIDE_REPORTS = ("motion-qa", "deform-check", "scene-contacts", "stage-lock")      # written next to the gates, not gates themselves
NOT_WAIVABLE = ("G1", "G1a", "G1b", "G1c", "G1d", "G1e", "G8")
MOTION_SOURCES = ("video", "mocap", "user", "generator", "keys")      # where the movement of a clip comes from
VERDICTS = ("PASS", "PASS WITH NOTES", "FAIL")
MODES = ("subagent", "fresh_session", "self_check")
MAX_FAILED_ROUNDS = 3           # the first judgement and two rounds of fixes
GATE = re.compile(r"\bG\d[a-z]?\b")
CURRENT = re.compile(r"gate-(G\d[a-z]?)\.json")


def enabled_stages(plan):
    return {s.get("id"): s for s in plan.get("stages") or [] if s.get("enabled")}


def asks_motion_first(plan):
    """The user has to choose the order: built from pictures or words, and it will move."""
    stages = enabled_stages(plan)
    return (plan.get("route") in ("reference", "brief") or bool(plan.get("compare_pictures"))) and ("rig" in stages or "animation" in stages)


def skin_bends(plan):
    """There is a skin that has to be measured in every clip. Motion first may skip the free poses (G4c, G4d), never this."""
    return "G4c" in required_gates(plan)[0] or (plan.get("motion_first") is True and not str(plan.get("strategy") or "").startswith("rigid"))


def required_gates(plan):
    """(gates, [(skipped gate, reason)], problems). A stage may skip a gate with "G4a n/a (reason)"."""
    route, problems, skipped = plan.get("route"), [], {}
    if route not in ROUTES:
        problems.append(f"plan.yaml: route must be one of {', '.join(ROUTES)} (got {route!r})")
    need = list(ROUTES.get(route, ["G1"]))
    for sid, stage in enabled_stages(plan).items():
        entries = stage.get("gate")
        entries = entries if isinstance(entries, list) else [entries]
        found = 0
        for e in entries:
            for g in GATE.findall(str(e).split("n/a")[0]):
                found += 1
                if "n/a" in str(e):
                    reason = str(e).split("n/a", 1)[1].strip(" ()")
                    if not reason:
                        problems.append(f"stage {sid}: {g} n/a needs a reason")
                    skipped[g] = reason
                elif g != "G8":
                    need.append(g)
        if not found:
            problems.append(f"stage {sid} is enabled but names no gate")
    if "G4c" in need:                   # skin that bends: agreed ranges first, then several joints at once
        need += [g for g in ("G1d", "G4d") if g not in skipped]
    first = plan.get("motion_first")
    if first not in (None, True, False):
        problems.append(f"plan.yaml: motion_first must be true, false or null (got {first!r})")
    if first is None and asks_motion_first(plan):
        problems.append("plan.yaml: motion_first is not decided. Ask the user: make the movement first and the surface to fit it, or the surface first?")
    if first is True:
        if "animation" not in enabled_stages(plan):
            problems.append("plan.yaml: motion_first is true but the animation stage is off")
        need += ["G1d", "G1e"]
        for g in [g for g in ("G1d", "G1e", "G5") if g in skipped]:
            problems.append(f"{g} cannot be skipped when the motion comes first")
            del skipped[g]
    for g in [g for g in skipped if g in ROUTES.get(route, [])]:
        problems.append(f"{g} cannot be skipped on route {route}")
        del skipped[g]
    need = sorted(set(need))
    return need, sorted((g, r) for g, r in skipped.items() if g not in need), problems


def required_reports(plan):
    """Side reports that have to exist. A clip that was never measured is not a clip that passed."""
    if "animation" not in enabled_stages(plan):
        return []
    if not skin_bends(plan):
        return []
    return ["motion-qa", "deform-check"] + (["flesh-fit"] if plan.get("motion_first") is True else [])


def required_agents(plan):
    """qa-adversary always; the specialists only where their subject exists. Order = order to run them in."""
    stages, out = enabled_stages(plan), []
    if plan.get("route") in ("reference", "brief") or plan.get("scene") or plan.get("compare_pictures"):
        out.append("qa-visual")
    if "rig" in stages or "animation" in stages:
        out.append("qa-motion")
    return out + ["qa-adversary"]


def plan_fingerprint(plan):
    """The parts of the plan the user approves at G1. Decisions and notes may still grow afterwards."""
    core = {"route": plan.get("route"), "scene": bool(plan.get("scene")), "strategy": plan.get("strategy"),
            "compare_pictures": bool(plan.get("compare_pictures")),
            "stages": [[s.get("id"), bool(s.get("enabled")), s.get("gate")] for s in plan.get("stages") or []]}
    if plan.get("motion_first") is not None:                    # older projects keep their fingerprint
        core["motion_first"] = plan["motion_first"]
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:12]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def gate_id(project):
    """(id, {relative path: sha256}) over every file in output/; id is None when there is none."""
    base, files = os.path.join(project, "output"), {}
    for root, _dirs, names in os.walk(base):
        for n in names:
            if not n.startswith("."):
                p = os.path.join(root, n)
                files[os.path.relpath(p, base).replace(os.sep, "/")] = sha256(p)
    files = dict(sorted(files.items()))
    if not files:
        return None, {}
    return hashlib.sha256(json.dumps(list(files.items())).encode()).hexdigest()[:12], files


def current_gate(filename):
    m = CURRENT.fullmatch(filename)
    return m.group(1) if m else None


def result_path(project, name):
    fn = f"gate-{name}.json" if GATE.fullmatch(name) else f"{name}.json"
    return os.path.join(project, "reports", fn)


def keep_history(path):
    """Move an earlier result to <name>.<n>.json, so that a later run never hides it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        n = 1
        while os.path.exists(f"{path[:-5]}.{n}.json"):
            n += 1
        os.replace(path, f"{path[:-5]}.{n}.json")


def brief_problems(b):
    """(errors, unknown) of working/brief.json."""
    if not isinstance(b, dict):
        return ["brief.json must be an object"], []
    err = []
    if str(b.get("notes", "")).startswith("EXAMPLE"):
        err.append("this is still the example from the template: replace every value, then the notes")
    for k in ("asset", "request"):
        if not isinstance(b.get(k), str) or not b[k].strip():
            err.append(f"{k} is empty")
    if b.get("subject") not in ("measurable", "organic"):
        err.append("subject must be measurable (could be measured with a ruler) or organic (has to be sculpted)")
    size = b.get("size_m")
    if not isinstance(size, list) or len(size) != 3:
        err.append("size_m must be [x, y, z] in metres; use null for a side that is not known")
    elif not any(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in size):
        err.append("size_m needs at least one real size")
    elif any(v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0) for v in size):
        err.append("size_m: sizes are numbers above 0, or null")
    for k in ("must_have", "must_not"):
        if not isinstance(b.get(k), list) or not all(isinstance(v, str) and v.strip() for v in b[k]):
            err.append(f"{k} must be a list of texts" + (" (may be empty)" if k == "must_not" else ""))
    if b.get("must_have") == []:
        err.append("must_have is empty: nobody could say whether the result is right")
    unknown = [k for k in ("use", "style", "colors") if b.get(k) in (None, "", [])]
    if isinstance(size, list) and None in size:
        unknown.append("size_m")
    return err, unknown


def motion_problems(m):
    """(errors, notes) of working/motion.json. Notes are what the user should read before approving."""
    if not isinstance(m, dict):
        return ["motion.json must be an object"], []
    err, notes = [], []
    if str(m.get("notes", "")).startswith("EXAMPLE"):
        err.append("this is still the example from the template: replace every value, then the notes")
    clips = m.get("clips")
    if not isinstance(clips, list) or not clips or not all(isinstance(c, dict) and str(c.get("name") or "").strip() for c in clips):
        return err + ["clips must list every clip: name, loop, source"], notes
    names = [c["name"] for c in clips]
    if len(set(names)) != len(names):
        err.append("a clip name is used twice")
    for c in clips:
        s = c.get("source") if isinstance(c.get("source"), dict) else {}
        if s.get("type") not in MOTION_SOURCES:
            err.append(f"{c['name']}: source.type must be one of {', '.join(MOTION_SOURCES)}")
        elif s["type"] in ("video", "mocap"):
            for k, why in (("where", "file or link"), ("rights", "who may use it, and for what")):
                if not str(s.get(k) or "").strip():
                    err.append(f"{c['name']}: source.{k} is missing ({why})")
        else:
            notes.append(f"{c['name']}: no recording behind it ({s['type']}), so it is judged by eye only")
        if s.get("rights"):
            notes.append(f"{c['name']}: rights of the source: {s['rights']}")
        steps = c.get("steps")
        if c.get("gait"):
            if not isinstance(steps, list) or len(steps) < 2 or not all(isinstance(q, dict) and q.get("foot") and isinstance(q.get("lift"), (int, float))
                                                                        and isinstance(q.get("land"), (int, float)) for q in steps):
                err.append(f"{c['name']}: a gait needs steps: foot, lift and land of every foot as a part of the cycle (0 to 1), read from the source")
            else:
                notes.append(f"{c['name']}: feet lift in the order {' → '.join(q['foot'] for q in sorted(steps, key=lambda q: q['lift']))}")
    return err, notes


def request_sections(text):
    """What the user wants, from PROJECT.md: "Model" and "Constraints". Status, decisions and changelog stay out, so
    that the judge does not read how the builder explains its work."""
    parts = re.split(r"(?m)^(?=## )", text)
    return "\n".join(p.strip() for p in parts if re.match(r"## \d+\. (Model|Constraints)", p))


def failed_rounds(project, agent):
    """Earlier FAIL verdicts of an agent, oldest first."""
    base, out = result_path(project, agent)[:-5], []
    paths, n = [], 1
    while os.path.exists(f"{base}.{n}.json"):
        paths.append(f"{base}.{n}.json")
        n += 1
    for p in paths + [f"{base}.json"]:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as fh:
                v = json.load(fh)
            if v.get("verdict") == "FAIL":
                out.append(v)
    return out


def verdict_problems(v, gid):
    """Why a verdict cannot be stored; [] when it can."""
    if not isinstance(v, dict):
        return ["a verdict is a JSON object"]
    bad = []
    if v.get("agent") not in AGENTS:
        bad.append(f"agent must be one of {', '.join(AGENTS)}")
    if v.get("verdict") not in VERDICTS:
        bad.append(f"verdict must be one of {', '.join(VERDICTS)}")
    if v.get("mode") not in MODES:
        bad.append(f"mode must be one of {', '.join(MODES)}: say who judged")
    if v.get("mode") == "self_check" and not str(v.get("user_quote") or "").strip():
        bad.append("the builder judged its own work (self_check): user_quote must hold the user's consent to that")
    if gid is None:
        bad.append("output/ is empty: nothing to judge")
    elif v.get("gate_id") != gid:
        bad.append(f"gate_id is {v.get('gate_id')!r}, output/ is {gid}: the files changed or were not the ones judged")
    for key in ("blockers", "majors", "minors"):
        items = v.get(key)
        if not isinstance(items, list):
            bad.append(f"{key} must be a list (may be empty)")
            continue
        for i, f in enumerate(items):
            if not isinstance(f, dict) or not all(str(f.get(k) or "").strip() for k in ("what", "where", "evidence")):
                bad.append(f"{key}[{i}] needs what, where and evidence")
    if not v.get("checked"):
        bad.append("checked must list what was measured or looked at")
    if v.get("blockers") and v.get("verdict") != "FAIL":
        bad.append("there are blockers, so the verdict is FAIL")
    if v.get("verdict") == "FAIL" and not v.get("blockers"):
        bad.append("FAIL needs at least one blocker")
    if v.get("verdict") == "PASS" and v.get("majors"):
        bad.append("there are majors, so the verdict is at most PASS WITH NOTES")
    return bad
