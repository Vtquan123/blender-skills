#!/usr/bin/env python3
"""Gate runner for Production Mode (plain Python 3.9+, outside Blender).
Requires PyYAML (pip install pyyaml), except for `parts`, `approve` and `id`.

    python3 production/scripts/validation/gates.py plan    --project <projects/name>
    python3 production/scripts/validation/gates.py parts   --project <dir>
    python3 production/scripts/validation/gates.py brief   --project <dir>
    python3 production/scripts/validation/gates.py blockout --project <dir> --option A=<picture> B=<picture>
    python3 production/scripts/validation/gates.py limits  --project <dir>
    python3 production/scripts/validation/gates.py motion  --project <dir> --clip walk=<video> run=<video>
    python3 production/scripts/validation/gates.py approve --project <dir> --gate G4a --quote "<the user's words>"
    python3 production/scripts/validation/gates.py waive   --project <dir> --gate G2  --quote "<the user's words>"
    python3 production/scripts/validation/gates.py id      --project <dir>
    python3 production/scripts/validation/gates.py handoff --project <dir> --agent qa-adversary
    python3 production/scripts/validation/gates.py verdict --project <dir> --file <verdict.json>
    python3 production/scripts/validation/gates.py summary --project <dir>
    python3 production/scripts/validation/gates.py final   --project <dir>

plan    → gate G1: checks output-spec.yaml for the fields the enabled stages need (never fills them in), and
          lists the gates this project has to pass; the approval holds for that route and those stages only
parts   → gate G1a: checks working/parts.json (model built from a reference) before anything is modelled: ids, attach
          chain, and numbers that contradict each other; the user then approves the list
brief   → gate G1b: checks working/brief.json (model built from words); the user approves that version of it
blockout → gate G1c: records the pictures of two or three rough shapes; the user picks one (approve --choice A)
limits  → gate G1d: checks working/motion-limits.json (how far each joint goes, which poses and clips, how good the skin
          has to be) before the rig is built; the user approves that version of it
motion  → gate G1e (motion_first: true): checks working/motion.json (every clip, its source and rights, the order of the
          steps) and records a preview per clip, before the surface is made; the user approves the movement
approve → records the user's approval on a needs_review gate, with the user's own words. G4c (skin) and G5 (clips) are
          refused while a measurement behind them is missing, failing, or about another version of the rig
waive   → accepts one failing gate result, or one FAIL verdict, with the user's own words. A new result of that
          gate, or a changed deliverable, is not covered
id      → prints the gate_id: a checksum over every file in output/. It changes when a deliverable changes
handoff → prints the INPUT block of a QA agent: the request, the files and where the numbers are, taken from the
          project files, without the build history
verdict → stores the verdict of a QA agent (reports/qa-<agent>.json) after checking its form and its gate_id
summary → table of all gates, the missing ones included (used in the report)
final   → gate G8. Fails when: an input changed, output/ is empty, a gate the plan requires is missing, failing or
          not approved, G6 or G7 measured another file than the one in output/, a side report (motion QA, skin
          folds, scene contacts) failed, a QA verdict is missing, FAIL or about other files, or report.md is missing
Metric-producing scripts (Blender/Node) write the other gates themselves. Rules: qa_rules.py.
"""
import argparse
import glob
import hashlib
import json
import os
import sys
from datetime import datetime

try:
    import yaml
except ImportError:  # only `plan` reads YAML
    yaml = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import motion_rules as MR  # noqa: E402
import parts_spec  # noqa: E402
import qa_rules as Q  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CATS = os.path.join(REPO, "production", "presets", "categories")


def load_yaml(path):
    if yaml is None:
        sys.exit("PyYAML is required: python3 -m pip install pyyaml")
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_plan(project):
    path = os.path.join(project, "plan.yaml")
    if not os.path.exists(path):
        sys.exit(f"{path} not found")
    return load_yaml(path)


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def get(d, dotted):
    cur = d
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def write_gate(project, gate):
    path = os.path.join(project, "reports", f"gate-{gate['gate']}.json")
    Q.keep_history(path)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(gate, fh, indent=2, ensure_ascii=False)
    return path


def cmd_plan(a):
    spec = load_yaml(os.path.join(a.project, "output-spec.yaml"))
    missing, conflicts, notes = [], [], []
    plan = load_plan(a.project)
    stages = Q.enabled_stages(plan)
    needed = ["asset.name", "target.platform", "budgets.triangles"]
    if "surface" in stages or get(spec, "target.platform") == "web":      # a print or CAD part has no textures
        needed.append("budgets.textures.max_size")
    if get(spec, "asset.category") in (None, ""):
        notes.append("no category preset: the structure analysis and the user decide")
    for f in needed:
        if get(spec, f) in (None, ""):
            missing.append(f)
    cat = get(spec, "asset.category")
    family = None
    if cat:
        p = os.path.join(CATS, f"{cat}.yaml")
        if os.path.exists(p):
            family = load_yaml(p).get("family")
        else:
            conflicts.append(f"no preset production/presets/categories/{cat}.yaml (add one or pick another category)")
    clips = get(spec, "animation.clips") or []
    if family == "creature" or get(spec, "rig.required") is True:
        for f in ("budgets.max_bones", "budgets.max_influences", "asset.real_size_m"):
            if get(spec, f) in (None, ""):
                missing.append(f)
    if family == "static_object" and get(spec, "rig.required") is True:
        conflicts.append("rig.required true but category family is static_object")
    for c in clips:
        st = (c.get("source") or {}).get("type", "none")
        if st == "none":
            notes.append(f"clip '{c.get('name')}' has no source → source request will be sent at the animation stage")
    if get(spec, "target.platform") == "web" and (get(spec, "budgets.max_influences") or 4) > 4:
        conflicts.append("web target but budgets.max_influences > 4 (three.js reads 4)")
    required, skipped, problems = Q.required_gates(plan)
    conflicts += problems
    notes += [f"{g} is skipped: {why}" for g, why in skipped]
    gate = {"gate": "G1", "status": "fail" if (missing or conflicts) else "needs_review",
            "metrics": {"required_fields_missing": missing, "strategy_conflicts": conflicts, "family": family,
                        "route": plan.get("route"), "motion_first": plan.get("motion_first"), "gates_required": required,
                        "qa_agents": Q.required_agents(plan), "plan_fingerprint": Q.plan_fingerprint(plan)},
            "notes": notes + ["user approval required"], "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def cmd_parts(a):
    path = os.path.join(a.project, "working", "parts.json")
    if not os.path.exists(path):
        sys.exit(f"{path} not found")
    try:
        r = parts_spec.validate(parts_spec.load(path))
    except ValueError as exc:
        sys.exit(str(exc))
    gate = {"gate": "G1a", "status": "fail" if r["errors"] else "needs_review",
            "metrics": {"parts": len(r["parts"]), "errors": r["errors"], "unknown": r["unknown"],
                        "parts_sha256": sha256(path)},
            "notes": r["warnings"] + ["user approval required"], "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def cmd_brief(a):
    path = os.path.join(a.project, "working", "brief.json")
    try:
        data = read_json(path)
    except ValueError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")
    if data is None:
        sys.exit(f"{path} not found")
    errors, unknown = Q.brief_problems(data)
    gate = {"gate": "G1b", "status": "fail" if errors else "needs_review",
            "metrics": {"errors": errors, "unknown": unknown, "subject": data.get("subject") if isinstance(data, dict) else None,
                        "brief_sha256": sha256(path)},
            "notes": ["user approval required"], "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def cmd_limits(a):
    path = MR.contract_path(a.project)
    try:
        data = read_json(path)
    except ValueError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")
    if data is None:
        sys.exit(f"{path} not found (template: production/templates/motion-limits.json)")
    errors, notes = MR.contract_problems(data)
    old = read_json(os.path.join(a.project, "reports", "gate-G1d.json"), {})
    if old.get("approved_by") and isinstance(data, dict):
        before = {j["name"]: j["range"] for j in (old.get("metrics") or {}).get("joints") or []}
        now = {j.get("name"): j.get("range") for j in data.get("joints") or [] if isinstance(j, dict)}
        notes += [f"CHANGED since the user approved it: {n} {before.get(n)} -> {now.get(n)}" for n in sorted(set(before) | set(now), key=str) if before.get(n) != now.get(n)]
        gb = (old.get("metrics") or {}).get("budgets") or {}
        gn = {g.get("name"): g.get("budget", 1.5) for g in data.get("groups") or []}
        notes += [f"CHANGED since the user approved it: budget {n} {gb.get(n)} -> {gn.get(n)}" for n in sorted(set(gb) | set(gn), key=str) if gb.get(n) != gn.get(n)]
    good = isinstance(data, dict) and not errors
    gate = {"gate": "G1d", "status": "fail" if errors else "needs_review",
            "metrics": {"errors": errors, "limits_sha256": sha256(path),
                        "joints": [{"name": j["name"], "range": j["range"], "basis": j["basis"]} for j in data["joints"]] if good else [],
                        "budgets": {g["name"]: g.get("budget", 1.5) for g in data.get("groups") or []} if good else {}},
            "notes": notes + ["user approval required"], "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def brief_is_approved(project, name="G1b"):
    """The gate was approved for the brief as it is now."""
    g = read_json(os.path.join(project, "reports", f"gate-{name}.json"), {})
    path = os.path.join(project, "working", "brief.json")
    return bool(g.get("approved_by")) and os.path.exists(path) \
        and (g.get("metrics") or {}).get("brief_sha256") == sha256(path)


def cmd_blockout(a):
    if not brief_is_approved(a.project):
        sys.exit("this version of working/brief.json is not approved (gates.py brief, then approve --gate G1b)")
    options = {}
    for item in a.option:
        key, _, pic = item.partition("=")
        pic = os.path.abspath(os.path.expanduser(pic))
        if not key or key in options or not os.path.isfile(pic):
            sys.exit(f"--option needs a unique name and an existing picture, for example A=/path/a.png (got {item!r})")
        options[key] = {"picture": os.path.relpath(pic, os.path.abspath(a.project)), "sha256": sha256(pic)}
    gate = {"gate": "G1c", "status": "needs_review",
            "metrics": {"options": options, "brief_sha256": sha256(os.path.join(a.project, "working", "brief.json"))},
            "notes": ["the user picks one: approve --gate G1c --choice <name>"],
            "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def cmd_motion(a):
    path = os.path.join(a.project, "working", "motion.json")
    try:
        data = read_json(path)
    except ValueError as exc:
        sys.exit(f"{path} is not valid JSON: {exc}")
    if data is None:
        sys.exit(f"{path} not found (template: production/templates/motion.json)")
    errors, notes = Q.motion_problems(data)
    shown = {}
    for item in a.clip or []:
        name, _, pic = item.partition("=")
        pic = os.path.abspath(os.path.expanduser(pic))
        if not name or name in shown or not os.path.isfile(pic):
            sys.exit(f"--clip needs a unique name and an existing video or picture, for example walk=/path/walk.mp4 (got {item!r})")
        shown[name] = {"preview": os.path.relpath(pic, os.path.abspath(a.project)), "sha256": sha256(pic)}
    names = [c["name"] for c in data["clips"]] if not errors else []
    errors += [f"{n}: no preview to look at (--clip {n}=<video>)" for n in names if n not in shown]
    errors += [f"--clip {n}: not in motion.json" for n in shown if names and n not in names]
    gate = {"gate": "G1e", "status": "fail" if errors else "needs_review",
            "metrics": {"errors": errors, "motion_sha256": sha256(path), "clips": shown},
            "notes": notes + ["user approval required"], "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))


def motion_state(project):
    """What stands between the finished clips and the movement the user approved (motion_first); [] when nothing does."""
    g = read_json(os.path.join(project, "reports", "gate-G1e.json"), {})
    path = os.path.join(project, "working", "motion.json")
    if not g.get("approved_by") or g.get("status") == "fail":
        return ["G1e (movement) is not approved"]
    if not os.path.exists(path) or (g.get("metrics") or {}).get("motion_sha256") != sha256(path):
        return ["working/motion.json changed after the user approved the movement: run gates.py motion and ask again"]
    clips = MR.load_contract(project).get("clips") or [] if os.path.exists(MR.contract_path(project)) else []
    new = sorted({c["name"] for c in clips} - set(g["metrics"]["clips"]))
    return [f"the user never approved the movement of: {', '.join(new)}"] if new else []


def clip_blockers(project, plan, gate):
    out = MR.approval_blockers(project, gate, lambda n: waived(project, n), poses="G4d" in Q.required_gates(plan)[0])
    if gate == "G5" and plan.get("motion_first") is True:
        out += motion_state(project)
        for name in [n for n in Q.required_reports(plan) if n == "flesh-fit"]:
            fit, seen = read_json(Q.result_path(project, name)), read_json(Q.result_path(project, "deform-check"), {})
            if fit is None:
                out.append("flesh-fit is missing: run flesh_sim.py (simulate, then fit)")
            elif MR.same_rig(fit.get("rig_fingerprint"), seen.get("rig_fingerprint")) is not True:
                out.append("flesh-fit is about another version of the skin than deform-check: run deform_check.py again")
            else:
                clips = MR.load_contract(project).get("clips") or [] if os.path.exists(MR.contract_path(project)) else []
                plain = sorted({c["name"] for c in clips} - set(fit.get("clips") or {}))
                if plain:
                    out.append(f"these clips have no skin of their own: {', '.join(plain)}")
    return out


def cmd_approve(a):
    path = os.path.join(a.project, "reports", f"gate-{a.gate}.json")
    gate = read_json(path)
    if gate is None:
        sys.exit(f"{path} not found")
    if gate.get("status") == "fail":
        sys.exit("cannot approve a failing gate; fix the stage, change the spec, or have the user waive it")
    if not a.quote.strip():
        sys.exit("--quote must hold what the user said")
    plan_path = os.path.join(a.project, "plan.yaml")
    if yaml and os.path.exists(plan_path):
        plan = load_plan(a.project)
        blockers = clip_blockers(a.project, plan, a.gate) if Q.skin_bends(plan) else motion_state(a.project) if a.gate == "G5" and plan.get("motion_first") is True else []
    else:
        blockers = MR.approval_blockers(a.project, a.gate, lambda name: waived(a.project, name)) if a.gate == "G4c" else []
    if blockers:
        sys.exit(f"{a.gate} is not ready for approval:\n - " + "\n - ".join(blockers))
    if a.gate == "G1c":
        if a.choice not in gate["metrics"]["options"]:
            sys.exit(f"--choice must be one of {', '.join(gate['metrics']['options'])}")
        gate["choice"] = a.choice
    gate["approved_by"] = "user"
    gate["approved_at"] = datetime.now().astimezone().isoformat()
    gate["approval_quote"] = a.quote.strip()
    if a.note:
        gate["approval_note"] = a.note
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(gate, fh, indent=2, ensure_ascii=False)
    print(json.dumps(gate, indent=2, ensure_ascii=False))


def cmd_waive(a):
    if not a.quote.strip():
        sys.exit("--quote must hold what the user said")
    if a.gate in Q.NOT_WAIVABLE:
        sys.exit(f"{a.gate} cannot be waived")
    path = Q.result_path(a.project, a.gate)
    if not os.path.exists(path):
        sys.exit(f"{path} not found: only a result that exists can be waived")
    data = read_json(path)
    if data.get("status") != "fail" and data.get("verdict") != "FAIL":
        sys.exit(f"{a.gate} is not failing")
    wpath = os.path.join(a.project, "reports", "waivers.json")
    waivers = read_json(wpath, [])
    waivers.append({"gate": a.gate, "result_sha256": sha256(path), "user_quote": a.quote.strip(), "note": a.note,
                    "at": datetime.now().astimezone().isoformat()})
    with open(wpath, "w", encoding="utf-8") as fh:
        json.dump(waivers, fh, indent=2, ensure_ascii=False)
    print(json.dumps(waivers[-1], indent=2, ensure_ascii=False))


def waived(project, name):
    path = Q.result_path(project, name)
    return os.path.exists(path) and any(
        w.get("gate") == name and w.get("user_quote") and w.get("result_sha256") == sha256(path)
        for w in read_json(os.path.join(project, "reports", "waivers.json"), []))


def cmd_id(a):
    gid, files = Q.gate_id(a.project)
    if not files:
        sys.exit("output/ is empty: there is nothing to judge yet")
    print(json.dumps({"gate_id": gid, "files": files}, indent=2, ensure_ascii=False))


def chosen_blockout(project):
    g = read_json(os.path.join(project, "reports", "gate-G1c.json"), {})
    return [g["metrics"]["options"][g["choice"]]["picture"]] if g.get("choice") else []


def cmd_handoff(a):
    gid, files = Q.gate_id(a.project)
    if not files:
        sys.exit("output/ is empty: there is nothing to judge yet")
    plan = load_plan(a.project)
    text = ""
    memory = os.path.join(a.project, "PROJECT.md")
    if os.path.exists(memory):
        with open(memory, encoding="utf-8") as fh:
            text = Q.request_sections(fh.read())
    rounds = Q.failed_rounds(a.project, a.agent)
    rows = gate_rows(a.project, Q.required_gates(plan)[0])
    reports = os.path.join(a.project, "reports")
    order = Q.required_agents(plan)
    earlier = order[:order.index(a.agent)] if a.agent in order else []
    out = {
        "agent": a.agent, "project": os.path.abspath(a.project), "repo": REPO, "route": plan.get("route"),
        "gate_id": gid, "files": files, "round": len(rounds) + 1,
        "judge_against": [os.path.join("input", n) for n in sorted(os.listdir(os.path.join(a.project, "input")))
                          if os.path.isfile(os.path.join(a.project, "input", n)) and n != "MANIFEST.json"]
        + [f for f in ("working/brief.json", "working/parts.json", "working/motion.json", "working/motion-limits.json", "output-spec.yaml") if os.path.exists(os.path.join(a.project, f))]
        + chosen_blockout(a.project),
        "gates": {r["gate"]: r["status"] + (" (approved)" if r["approved"] else "") + (" (waived)" if r["waived"] else "")
                  for r in rows if r["gate"] != "G8"},
        "waivers": read_json(os.path.join(reports, "waivers.json"), []),
        "specialist_verdicts": [f"reports/{n}.json" for n in earlier if os.path.exists(Q.result_path(a.project, n))],
        "missing_specialists": [n for n in earlier if not os.path.exists(Q.result_path(a.project, n))],
        "blockers_of_earlier_rounds": [b for r in rounds for b in r.get("blockers", [])],
        "work_dir": os.path.join(os.path.abspath(reports), "qa-work", a.agent),
        "request": text,
    }
    if len(rounds) >= Q.MAX_FAILED_ROUNDS:
        out["stop"] = f"{len(rounds)} FAIL verdicts: do not judge again before the user has decided how to go on"
    print(json.dumps(out, indent=2, ensure_ascii=False))


def cmd_verdict(a):
    try:
        with open(a.file, encoding="utf-8") as fh:
            v = json.load(fh)
    except (OSError, ValueError) as exc:
        sys.exit(f"cannot read the verdict: {exc}")
    problems = Q.verdict_problems(v, Q.gate_id(a.project)[0])
    if problems:
        sys.exit("verdict refused:\n - " + "\n - ".join(problems))
    path = Q.result_path(a.project, v["agent"])
    Q.keep_history(path)
    v["stored_at"] = datetime.now().astimezone().isoformat()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(v, fh, indent=2, ensure_ascii=False)
    print(json.dumps({"written": path, "verdict": v["verdict"], "gate_id": v["gate_id"]}, indent=2))


def gate_rows(project, required=()):
    rows = []
    found = {}
    for p in glob.glob(os.path.join(glob.escape(os.path.join(project, "reports")), "gate-G*.json")):
        name = Q.current_gate(os.path.basename(p))        # None for history files such as gate-G2.1.json
        if name:
            found[name] = p
    for name in sorted(set(found) | set(required)):
        g = read_json(found[name]) if name in found else {"status": "missing"}
        w = name in found and waived(project, name)
        ok = g.get("status") == "pass" or w or (g.get("status") == "needs_review" and bool(g.get("approved_by")))
        rows.append({"gate": name, "status": g.get("status"), "approved": bool(g.get("approved_by")), "waived": w,
                     "ok": ok, "file": os.path.relpath(found[name], project) if name in found else None})
    return rows


def cmd_summary(a):
    rows = gate_rows(a.project, Q.required_gates(load_plan(a.project))[0])
    print("| Gate | Status | Approved | Waived | OK |\n|------|--------|----------|--------|----|")
    for r in rows:
        print(f"| {r['gate']} | {r['status']} | {'yes' if r['approved'] else '-'} | {'yes' if r['waived'] else '-'} "
              f"| {'yes' if r['ok'] else 'NO'} |")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_final(a):
    man_path = os.path.join(a.project, "input", "MANIFEST.json")
    changed = []
    if os.path.exists(man_path):
        man = json.load(open(man_path, encoding="utf-8"))
        for name, info in man.get("files", {}).items():
            p = os.path.join(a.project, "input", name)
            if not os.path.exists(p) or sha256(p) != info["sha256"]:
                changed.append(name)
    else:
        changed.append("MANIFEST.json missing")
    plan = load_plan(a.project)
    required, skipped, problems = Q.required_gates(plan)
    rows = [r for r in gate_rows(a.project, required) if r["gate"] != "G8"]
    not_ok = [r["gate"] for r in rows if not r["ok"]]
    g1 = read_json(os.path.join(a.project, "reports", "gate-G1.json"), {})
    if g1 and (g1.get("metrics") or {}).get("plan_fingerprint") != Q.plan_fingerprint(plan):
        problems.append("route or stages in plan.yaml are not the ones approved at G1: run gates.py plan and ask again")
    if plan.get("route") == "brief":
        for name in ("G1b", "G1c"):
            if name not in not_ok and not brief_is_approved(a.project, name):
                problems.append(f"working/brief.json changed after {name}: ask the user again")
    gid, files = Q.gate_id(a.project)
    if not files:
        problems.append("output/ is empty")
    for name in ("G6", "G7"):
        g = read_json(os.path.join(a.project, "reports", f"gate-{name}.json"))
        if g and g.get("file_sha256") not in files.values():
            problems.append(f"{name} measured a file that is not in output/ now: run it again")
    for name in Q.SIDE_REPORTS:
        g = read_json(Q.result_path(a.project, name))
        if g and g.get("status") == "fail" and not waived(a.project, name):
            problems.append(f"reports/{name}.json is fail")
    for name in Q.required_reports(plan):
        g = read_json(Q.result_path(a.project, name))
        if g is None:
            problems.append(f"reports/{name}.json is missing: the clips were not measured")
        elif g.get("status") not in ("pass", "fail"):
            problems.append(f"reports/{name}.json is {g.get('status')}")
    for name in ("G4c", "G5"):
        if Q.skin_bends(plan) and name in required and name not in not_ok:
            problems += [f"{name}: {b}" for b in clip_blockers(a.project, plan, name)]
    if plan.get("motion_first") is True and not Q.skin_bends(plan):
        problems += motion_state(a.project)
    verdicts = {}
    for agent in Q.required_agents(plan):
        v = read_json(Q.result_path(a.project, agent))
        verdicts[agent] = v and {k: v.get(k) for k in ("verdict", "gate_id", "mode")}
        if v is None:
            problems.append(f"no verdict from {agent}")
        elif v.get("gate_id") != gid:
            problems.append(f"{agent} judged {v.get('gate_id')}, output/ is now {gid}: judge again")
        elif v.get("verdict") == "FAIL" and not waived(a.project, agent):
            problems.append(f"{agent}: FAIL")
    report = os.path.exists(os.path.join(a.project, "reports", "report.md"))
    gate = {"gate": "G8", "status": "pass" if not (changed or not_ok or problems) and report else "fail",
            "gate_id": gid,
            "metrics": {"input_checksums_ok": not changed, "changed_inputs": changed, "gates_required": required,
                        "gates_not_ok": not_ok, "gates_skipped": dict(skipped), "problems": problems,
                        "verdicts": verdicts, "report_complete": report, "files": files, "gates": rows},
            "at": datetime.now().astimezone().isoformat()}
    print(json.dumps({"written": write_gate(a.project, gate), **gate}, indent=2, ensure_ascii=False))
    return 0 if gate["status"] == "pass" else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    cmds = {"plan": cmd_plan, "parts": cmd_parts, "brief": cmd_brief, "limits": cmd_limits, "motion": cmd_motion, "blockout": cmd_blockout, "id": cmd_id, "handoff": cmd_handoff, "summary": cmd_summary, "final": cmd_final,
            "approve": cmd_approve, "waive": cmd_waive, "verdict": cmd_verdict}
    for name in cmds:
        s = sub.add_parser(name)
        s.add_argument("--project", required=True)
        if name in ("approve", "waive"):
            s.add_argument("--gate", required=True)
            s.add_argument("--quote", required=True, help="what the user said, word for word")
            s.add_argument("--note")
        if name == "approve":
            s.add_argument("--choice", help="G1c: the blockout the user picked")
        if name == "blockout":
            s.add_argument("--option", nargs="+", required=True, metavar="NAME=PICTURE")
        if name == "motion":
            s.add_argument("--clip", nargs="+", metavar="NAME=VIDEO", help="what the user looks at, one per clip")
        if name == "handoff":
            s.add_argument("--agent", required=True, choices=Q.AGENTS)
        if name == "verdict":
            s.add_argument("--file", required=True)
    a = ap.parse_args(argv)
    return cmds[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
