#!/usr/bin/env python3
"""Tests for the gate runner (gates.py, qa_rules.py). Plain Python with PyYAML, no Blender, no assets.

    python3 production/tests/run_gate_tests.py

Every test starts from a project that passes G8 and breaks one thing: G8 must then fail, for that reason.
"""
import contextlib
import copy
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile

import yaml

PROD = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(PROD, "scripts", "validation"))
sys.path.insert(0, os.path.join(PROD, "scripts"))
import gates  # noqa: E402
import project_init  # noqa: E402
import qa_rules as Q  # noqa: E402

RESULTS = []


def ok(name, cond, info=None):
    RESULTS.append((name, bool(cond)))
    if not cond:
        print(f"FAIL {name}: {info}")


def run(*argv):
    """(exit code or message, parsed output)"""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = gates.main(list(argv))
    except SystemExit as exc:
        code = exc.code
    try:
        return code, json.loads(out.getvalue())
    except ValueError:
        return code, out.getvalue()


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))


def edit_plan(p, fn):
    path = os.path.join(p, "plan.yaml")
    plan = yaml.safe_load(open(path, encoding="utf-8"))
    fn(plan)
    write(path, yaml.safe_dump(plan, sort_keys=False))


def verdict(p, agent="qa-adversary", **kw):
    v = {"agent": agent, "verdict": "PASS", "mode": "subagent", "gate_id": Q.gate_id(p)[0], "blockers": [],
         "majors": [], "minors": [], "checked": ["reran the gates"]}
    v.update(kw)
    path = os.path.join(p, "working", "v.json")
    write(path, v)
    return run("verdict", "--project", p, "--file", path)[0]


def measured(p, name="cat.glb"):
    sha = Q.sha256(os.path.join(p, "output", name))
    for g in ("G6", "G7"):
        write(os.path.join(p, "reports", f"gate-{g}.json"), {"gate": g, "status": "pass", "file_sha256": sha})


def project(tmp, name="cat"):
    src = os.path.join(tmp, "cat.glb")
    write(src, "source")
    with contextlib.redirect_stdout(io.StringIO()):
        project_init.main(["--workspace", tmp, "--name", name, "--source", src, "--preset", "web-desktop"])
    p = os.path.join(tmp, "projects", name)
    write(os.path.join(p, "output", "cat.glb"), "result")
    write(os.path.join(p, "reports", "gate-G0.json"), {"gate": "G0", "status": "pass"})
    write(os.path.join(p, "reports", "report.md"), "report")
    run("plan", "--project", p)
    run("approve", "--project", p, "--gate", "G1", "--quote", "ok làm đi")
    measured(p)
    verdict(p)
    return p


def final(p):
    code, out = run("final", "--project", p)
    m = out["metrics"]
    return code == 0 and out["status"] == "pass", " | ".join(m["problems"] + m["gates_not_ok"] + m["changed_inputs"])


def main():
    tmp = tempfile.mkdtemp(prefix="gates.test.")        # a dot in the path once hid every gate
    base = project(tmp)
    ok("complete_project_passes", final(base)[0], final(base))
    n = [0]

    def broken(name, fn, expect):
        n[0] += 1
        p = os.path.join(tmp, "projects", f"case.v{n[0]}")
        shutil.copytree(base, p)
        fn(p)
        passed, why = final(p)
        ok(name, not passed and expect in why, why or "passed")
        return p

    try:
        rep = lambda p, f: os.path.join(p, "reports", f)
        broken("missing_gate", lambda p: os.remove(rep(p, "gate-G6.json")), "G6")
        broken("failing_gate", lambda p: write(rep(p, "gate-G2.json"), {"gate": "G2", "status": "fail"}), "G2")
        broken("unapproved_review", lambda p: write(rep(p, "gate-G2.json"), {"gate": "G2", "status": "needs_review"}), "G2")
        broken("input_changed", lambda p: write(os.path.join(p, "input", "cat.glb"), "x"), "cat.glb")
        broken("output_empty", lambda p: os.remove(os.path.join(p, "output", "cat.glb")), "output/ is empty")
        broken("no_verdict", lambda p: os.remove(rep(p, "qa-adversary.json")), "no verdict from qa-adversary")
        broken("side_report_fails", lambda p: write(rep(p, "motion-qa.json"), {"status": "fail"}), "motion-qa")
        broken("side_report_folds", lambda p: write(rep(p, "deform-check.json"), {"status": "fail"}), "deform-check")

        def change_output(p):
            write(os.path.join(p, "output", "cat.glb"), "result, edited after QA")
        broken("output_changed_verdict", change_output, "judge again")
        broken("output_changed_g6", change_output, "G6 measured a file")
        broken("extra_deliverable", lambda p: write(os.path.join(p, "output", "extra.glb"), "x"), "judge again")
        broken("verdict_fail", lambda p: verdict(p, verdict="FAIL", blockers=[
            {"what": "ear missing", "where": "head", "evidence": "shot 3"}]), "qa-adversary: FAIL")

        def enable(*ids):
            def fn(plan):
                for s in plan["stages"]:
                    if s["id"] in ids:
                        s["enabled"] = True
            return fn
        broken("plan_changed_after_g1", lambda p: edit_plan(p, enable("surface")), "not the ones approved at G1")
        broken("enabled_stage_needs_gate", lambda p: edit_plan(p, enable("surface")), "G3")
        broken("motion_needs_agent", lambda p: edit_plan(p, enable("animation")), "no verdict from qa-motion")
        broken("scene_needs_agent", lambda p: edit_plan(p, lambda x: x.update(scene=True)), "no verdict from qa-visual")
        broken("route_missing", lambda p: edit_plan(p, lambda x: x.pop("route")), "route must be one of")
        broken("route_reference_needs_parts", lambda p: edit_plan(p, lambda x: x.update(route="reference")), "G1a")

        # skipping a gate: only in the open, with a reason, never one of the route
        def skip(text):
            def fn(plan):
                for s in plan["stages"]:
                    if s["id"] == "rig":
                        s.update(enabled=True, gate=text)
            return fn
        plan = yaml.safe_load(open(os.path.join(base, "plan.yaml")))
        for name, text, want in (("skip_with_reason", ["G4a n/a (rigid)", "G4b"], (["G4b"], [("G4a", "rigid")], 0)),
                                 ("skip_without_reason", "G4a n/a", ([], [("G4a", "")], 1)),
                                 ("stage_without_gate", None, ([], [], 1))):
            q = copy.deepcopy(plan)
            skip(text)(q)
            need, skipped, problems = Q.required_gates(q)
            ok(name, ([g for g in need if g.startswith("G4")], skipped, len(problems)) == want, (need, skipped, problems))
        q = copy.deepcopy(plan)
        q["stages"][0]["gate"] = "G0 n/a (no time)"
        ok("route_gate_not_skippable", Q.required_gates(q)[2] and "G0" in Q.required_gates(q)[0])
        q = yaml.safe_load(open(os.path.join(PROD, "examples", "baseball", "plan.yaml")))
        ok("example_plan_reads", Q.required_gates(q) == (["G0", "G1", "G5", "G6", "G7"], [("G4b", "no skin")], []),
           Q.required_gates(q))

        # approvals and waivers
        p = broken("waivable_failure", lambda p: write(rep(p, "gate-G2.json"), {"gate": "G2", "status": "fail"}), "G2")
        ok("approve_refuses_failure", run("approve", "--project", p, "--gate", "G2", "--quote", "ok")[0] not in (0, None))
        ok("waive_needs_words", run("waive", "--project", p, "--gate", "G2", "--quote", " ")[0] not in (0, None))
        run("waive", "--project", p, "--gate", "G2", "--quote", "kệ, vẫn giao")
        ok("waived_failure_passes", final(p)[0], final(p))
        write(rep(p, "gate-G2.json"), {"gate": "G2", "status": "fail", "again": 1})
        ok("waiver_covers_one_result", not final(p)[0])
        ok("g1_not_waivable", run("waive", "--project", p, "--gate", "G1", "--quote", "x")[0] not in (0, None))
        p = broken("review_then_approved", lambda p: write(rep(p, "gate-G2.json"), {"gate": "G2", "status": "needs_review"}), "G2")
        ok("approve_needs_words", run("approve", "--project", p, "--gate", "G2", "--quote", "")[0] not in (0, None))
        run("approve", "--project", p, "--gate", "G2", "--quote", "ok")
        ok("approved_review_passes", final(p)[0], final(p))
        run("final", "--project", p)
        ok("history_kept", os.path.exists(rep(p, "gate-G8.1.json")) and final(p)[0])

        # the form of a verdict
        hole = {"what": "hole", "where": "back", "evidence": "4 open edges"}
        ok("verdict_other_files", verdict(base, gate_id="0" * 12) not in (0, None))
        ok("verdict_pass_with_blocker", verdict(base, blockers=[hole]) not in (0, None))
        ok("verdict_pass_with_major", verdict(base, majors=[hole]) not in (0, None))
        ok("verdict_fail_without_blocker", verdict(base, verdict="FAIL") not in (0, None))
        ok("verdict_without_evidence", verdict(base, verdict="FAIL", blockers=[{**hole, "evidence": ""}]) not in (0, None))
        ok("verdict_nothing_checked", verdict(base, checked=[]) not in (0, None))
        ok("verdict_self_check_needs_consent", verdict(base, mode="self_check") not in (0, None)
           and verdict(base, mode="self_check", user_quote="tự chấm cũng được") == 0)
        ok("verdict_unknown_agent", verdict(base, agent="qa-me") not in (0, None))
        ok("verdict_notes", verdict(base, verdict="PASS WITH NOTES", majors=[hole]) == 0 and final(base)[0])
        ok("id_matches", run("id", "--project", base)[1]["gate_id"] == Q.gate_id(base)[0])
        ok("id_is_content", Q.gate_id(base)[1] == {"cat.glb": hashlib.sha256(b"result").hexdigest()})

        # what a QA agent gets
        p = os.path.join(tmp, "projects", "handoff")
        shutil.copytree(base, p)
        memory = open(os.path.join(p, "PROJECT.md"), encoding="utf-8").read()
        write(os.path.join(p, "PROJECT.md"), memory.replace("- What it is:", "- A CAT WITH A HAT\n- What it is:")
              .replace("— Project created.", "— I am sure THE HAT IS PERFECT"))
        h = run("handoff", "--project", p, "--agent", "qa-adversary")[1]
        ok("handoff_request", "A CAT WITH A HAT" in h["request"] and "Constraints" in h["request"], h["request"][:300])
        ok("handoff_hides_build_history", "PERFECT" not in json.dumps(h))
        ok("handoff_points_at_files", h["gate_id"] == Q.gate_id(p)[0] and os.path.join("input", "cat.glb") in h["judge_against"])
        for i in range(3):
            ok(f"handoff_round_{i}", h["round"] == i + 1 and "stop" not in h, h["round"])
            verdict(p, verdict="FAIL", blockers=[hole])
            h = run("handoff", "--project", p, "--agent", "qa-adversary")[1]
        ok("handoff_stops_after_three", "stop" in h and len(h["blockers_of_earlier_rounds"]) == 3)
        edit_plan(p, enable("animation"))
        ok("handoff_names_missing_specialist",
           run("handoff", "--project", p, "--agent", "qa-adversary")[1]["missing_specialists"] == ["qa-motion"])

        # route brief: brief -> blockout -> parts, each approved for the version the user saw
        with contextlib.redirect_stdout(io.StringIO()):
            project_init.main(["--workspace", tmp, "--name", "ghe", "--from-brief", "cái ghế nhỏ", "--preset", "web-desktop"])
        p = os.path.join(tmp, "projects", "ghe")
        bj, pic = os.path.join(p, "working", "brief.json"), os.path.join(p, "reports", "a.png")
        plan, brief = yaml.safe_load(open(os.path.join(p, "plan.yaml"))), json.load(open(bj, encoding="utf-8"))
        ok("brief_project", plan["route"] == "brief" and brief["request"] == "cái ghế nhỏ"
           and "cái ghế nhỏ" in open(os.path.join(p, "PROJECT.md"), encoding="utf-8").read())
        ok("brief_gates", Q.required_gates(plan)[0] == ["G1", "G1a", "G1b", "G1c", "G2", "G2a", "G6", "G7"]
           and Q.required_agents(plan) == ["qa-visual", "qa-adversary"], Q.required_gates(plan))
        ok("brief_example_refused", run("brief", "--project", p)[1]["status"] == "fail")
        brief["notes"] = ""
        write(bj, brief)
        write(pic, "png")
        ok("blockout_needs_brief", run("blockout", "--project", p, "--option", f"A={pic}")[0] not in (0, None))
        ok("brief_ready", run("brief", "--project", p)[1]["status"] == "needs_review")
        run("approve", "--project", p, "--gate", "G1b", "--quote", "đúng rồi")
        ok("blockout_recorded", run("blockout", "--project", p, "--option", f"A={pic}")[1]["status"] == "needs_review")
        ok("blockout_choice_checked", run("approve", "--project", p, "--gate", "G1c", "--quote", "B", "--choice", "B")[0] not in (0, None))
        ok("blockout_chosen", run("approve", "--project", p, "--gate", "G1c", "--quote", "lấy A", "--choice", "A")[1]["choice"] == "A")
        write(os.path.join(p, "output", "ghe.glb"), "x")
        ok("handoff_brief", {"working/brief.json", "reports/a.png"}
           <= set(run("handoff", "--project", p, "--agent", "qa-visual")[1]["judge_against"]))
        ok("brief_unchanged", "brief.json changed" not in final(p)[1], final(p))
        write(bj, {**brief, "must_not": []})
        ok("brief_changed", "changed after G1b" in final(p)[1] and "changed after G1c" in final(p)[1], final(p))
        for name, change in (("no_size", {"size_m": [None] * 3}), ("bad_size", {"size_m": [1, -1, 1]}),
                             ("no_must_have", {"must_have": []}), ("no_subject", {"subject": None})):
            ok(f"brief_{name}", len(Q.brief_problems({**brief, **change})[0]) == 1, Q.brief_problems({**brief, **change}))
        ok("brief_partly_unknown", Q.brief_problems({**brief, "size_m": [None, None, .4], "style": None}) == ([], ["style", "size_m"]))

        # a generated mesh that has to match pictures
        write(os.path.join(tmp, "front.png"), "png")
        with contextlib.redirect_stdout(io.StringIO()):
            project_init.main(["--workspace", tmp, "--name", "gen", "--source", os.path.join(tmp, "cat.glb"),
                               "--pictures", os.path.join(tmp, "front.png")])
        plan = yaml.safe_load(open(os.path.join(tmp, "projects", "gen", "plan.yaml")))
        ok("mesh_with_pictures", plan["route"] == "source" and Q.required_agents(plan) == ["qa-visual", "qa-adversary"]
           and os.path.exists(os.path.join(tmp, "projects", "gen", "input", "front.png")))

        # G1 asks for a texture size only where there are textures
        def spec(p, platform):
            path = os.path.join(p, "output-spec.yaml")
            s = yaml.safe_load(open(path))
            s["target"]["platform"], s["budgets"]["textures"]["max_size"] = platform, None
            write(path, yaml.safe_dump(s))
            return run("plan", "--project", p)[1]["metrics"]["required_fields_missing"]
        ok("texture_size_web", spec(base, "web") == ["budgets.textures.max_size"])
        ok("texture_size_print", spec(base, "generic") == [])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [n for n, c in RESULTS if not c]
    print(json.dumps({"passed": len(RESULTS) - len(failed), "failed": failed}))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
