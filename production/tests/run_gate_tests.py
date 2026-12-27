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
import motion_rules as MR  # noqa: E402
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

        # skin and clips: the user is asked only after the measurements are there, clean, and about one version of the rig
        q = copy.deepcopy(plan)
        skip(["G4a", "G4b", "G4c"])(q)
        ok("bending_skin_needs_contract_and_poses", {"G1d", "G4d"} <= set(Q.required_gates(q)[0]), Q.required_gates(q))
        skip(["G4b", "G4c n/a (rigid parts)"])(q)
        ok("rigid_rig_does_not", not {"G1d", "G4d"} & set(Q.required_gates(q)[0]), Q.required_gates(q))

        template = json.load(open(os.path.join(PROD, "templates", "motion-limits.json"), encoding="utf-8"))
        errors, notes = MR.contract_problems(template)
        ok("contract_template_only_lacks_values", len(errors) == 1 and "example" in errors[0], errors)
        good = {**template, "notes": ""}
        ok("contract_ok", MR.contract_problems(good)[0] == [] and any("estimates" in n for n in MR.contract_problems(good)[1]))
        for name, change, want in (
                ("contract_range", {"joints": [{**good["joints"][0], "range": [5, 40]}] + good["joints"][1:]}, "range"),
                ("contract_source", {"joints": [{**good["joints"][0], "source": ""}] + good["joints"][1:]}, "needs source"),
                ("contract_pose_out_of_range", {"poses": [{"name": "x", "set": {"head nod": 90}}]}, "outside its range"),
                ("contract_no_poses", {"poses": []}, "poses is empty"),
                ("contract_few_random", {"random": 5}, "random must be"),
                ("contract_budget", {"groups": [{"name": "g", "joints": ["head nod"], "budget": .3}]}, "budget"),
                ("contract_ignore_reason", {"skins": [{"mesh": "a", "ignore_group": "b"}]}, "ignore_group needs a reason"),
                ("contract_loose_limit", {"thresholds": {"intersections_max": 40}}, "looser than the built-in"),
                ("contract_unknown_limit", {"thresholds": {"foldd": 1}}, "not a known limit")):
            errors = MR.contract_problems({**good, **change})[0]
            ok(name, any(want in e for e in errors), errors)
        ok("empty_threshold_is_built_in", MR.resolve("G4c", {"self_intersections_max": None})[0]["self_intersections_max"] == 0)
        ok("stricter_threshold_is_used", MR.resolve("G4c", {"stretch_max": 1.5})[0]["stretch_max"] == 1.5)
        ok("not_measured_is_broken", MR.broken("stretch_max", None, 2))

        def rigged(p):
            """A project whose rig and clips are measured, clean and approved."""
            edit_plan(p, lambda x: (skip(["G4b", "G4c"])(x), enable("animation")(x)))
            run("plan", "--project", p)
            run("approve", "--project", p, "--gate", "G1", "--quote", "duyệt")
            write(os.path.join(p, MR.CONTRACT), good)
            run("limits", "--project", p)
            run("approve", "--project", p, "--gate", "G1d", "--quote", "duyệt")
            rig = {"rig": "r1", "SM_Cat_Body": "b1"}
            sha = Q.sha256(os.path.join(p, MR.CONTRACT))
            write(rep(p, "gate-G4b.json"), {"gate": "G4b", "status": "pass", "rig_fingerprint": rig})
            write(rep(p, "gate-G4c.json"), {"gate": "G4c", "status": "needs_review", "rig_fingerprint": rig})
            write(rep(p, "gate-G4d.json"), {"gate": "G4d", "status": "pass", "rig_fingerprint": rig, "metrics": {"limits_sha256": sha, "sheet": "s.png"}})
            write(rep(p, "gate-G5.json"), {"gate": "G5", "status": "needs_review"})
            write(rep(p, "motion-qa.json"), {"status": "pass", "rig_fingerprint": rig, "clips": {"idle": {}, "walk": {}}})
            write(rep(p, "deform-check.json"), {"status": "pass", "rig_fingerprint": rig, "metrics": {"clips": {"idle": {}, "walk": {}}}})

        def approve(p, gate):
            code, out = run("approve", "--project", p, "--gate", gate, "--quote", "duyệt")
            return code in (0, None), str(code) + str(out)

        def alter(name, **kw):
            def fn(p):
                d = json.load(open(rep(p, name), encoding="utf-8"))
                d.update(kw)
                write(rep(p, name), d)
            return fn
        p = os.path.join(tmp, "rigged")
        shutil.copytree(base, p)
        rigged(p)
        ok("clean_skin_can_be_approved", approve(p, "G4c")[0], approve(p, "G4c"))
        ok("clean_clips_can_be_approved", approve(p, "G5")[0], approve(p, "G5"))
        verdict(p, "qa-motion")
        verdict(p)
        ok("clean_rig_passes_g8", final(p)[0], final(p))
        for name, gate, fn, want in (
                ("skin_without_pose_test", "G4c", lambda p: os.remove(rep(p, "gate-G4d.json")), "G4d is missing"),
                ("skin_with_failing_poses", "G4c", alter("gate-G4d.json", status="fail"), "G4d (combined poses) is fail"),
                ("skin_without_weights_gate", "G4c", lambda p: os.remove(rep(p, "gate-G4b.json")), "G4b is missing"),
                ("skin_without_pictures", "G4c", alter("gate-G4d.json", metrics={}), "no picture sheet"),
                ("skin_of_another_rig", "G4c", alter("gate-G4b.json", rig_fingerprint={"rig": "r0"}), "another version of the rig"),
                ("skin_report_without_fingerprint", "G4c", alter("gate-G4b.json", rig_fingerprint=None), "another version of the rig"),
                ("limits_changed_afterwards", "G4c", lambda p: write(os.path.join(p, MR.CONTRACT), {**good, "random": 200}), "changed after the user approved"),
                ("limits_never_approved", "G4c", lambda p: os.remove(rep(p, "gate-G1d.json")), "G1d is missing"),
                ("clips_never_measured", "G5", lambda p: os.remove(rep(p, "deform-check.json")), "deform-check is missing"),
                ("clips_measured_before_new_skin", "G5", alter("motion-qa.json", rig_fingerprint={"rig": "r1", "SM_Cat_Body": "b0"}), "another version of the rig"),
                ("clip_left_out", "G5", alter("deform-check.json", metrics={"clips": {"idle": {}}}), "did not measure: walk")):
            p = os.path.join(tmp, "rigged_" + name)
            shutil.copytree(base, p)
            rigged(p)
            before = [approve(p, g)[0] for g in ("G4c", "G5")]
            fn(p)
            done, text = approve(p, gate)
            ok(name, all(before) and not done and want in text, text)
            verdict(p, "qa-motion")
            verdict(p)
            ok(name + "_g8", not final(p)[0], final(p))
        p = os.path.join(tmp, "rigged_narrow")
        shutil.copytree(base, p)
        rigged(p)
        write(os.path.join(p, MR.CONTRACT), {**good, "joints": [{**good["joints"][0], "range": [-20, 20]}] + good["joints"][1:]})
        _, out = run("limits", "--project", p)
        ok("narrowed_range_is_shown_to_the_user", any("CHANGED" in n and "shoulder.L" in n and "32" in n for n in out["notes"]), out["notes"])
        p = os.path.join(tmp, "rigged_waived")
        shutil.copytree(base, p)
        rigged(p)
        alter("gate-G4d.json", status="fail")(p)
        run("waive", "--project", p, "--gate", "G4d", "--quote", "chấp nhận")
        ok("waived_poses_can_be_approved", approve(p, "G4c")[0], approve(p, "G4c"))
        ok("contract_not_waivable", run("waive", "--project", p, "--gate", "G1d", "--quote", "x")[0] not in (0, None))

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

        # motion first: made from pictures or words, it moves -> the user is asked which comes first
        def moving(*argv):
            with contextlib.redirect_stdout(io.StringIO()):
                project_init.main(["--workspace", tmp, "--preset", "web-desktop", *argv])
            return os.path.join(tmp, "projects", argv[1])
        conflicts = lambda p: run("plan", "--project", p)[1]["metrics"]["strategy_conflicts"]
        for name, argv in (("words", ["--from-brief", "a cat"]), ("pictures", ["--from-reference", os.path.join(tmp, "front.png")]),
                           ("generated", ["--source", os.path.join(tmp, "cat.glb"), "--pictures", os.path.join(tmp, "front.png")])):
            p = moving("--name", "mf_" + name, *argv)
            ok(f"no_question_when_still_{name}", not any("motion_first" in c for c in conflicts(p)), conflicts(p))
            edit_plan(p, enable("animation"))
            ok(f"question_when_moving_{name}", any("Ask the user" in c for c in conflicts(p)), conflicts(p))
            edit_plan(p, lambda x: x.update(motion_first=False))
            ok(f"surface_first_is_an_answer_{name}", not any("motion_first" in c for c in conflicts(p)) and "G1e" not in Q.required_gates(gates.load_plan(p))[0])
        p = os.path.join(tmp, "projects", "case.source")
        shutil.copytree(base, p)
        edit_plan(p, enable("animation"))
        ok("existing_model_is_not_asked", not any("motion_first" in c for c in conflicts(p)), conflicts(p))
        try:
            moving("--name", "mf_no", "--source", os.path.join(tmp, "cat.glb"), "--motion-first", "yes")
            ok("motion_first_needs_pictures_or_words", False)
        except SystemExit as exc:
            ok("motion_first_needs_pictures_or_words", "has its surface already" in str(exc), exc)

        p = moving("--name", "mf", "--from-brief", "a cat that walks", "--motion-first", "yes")
        plan = gates.load_plan(p)
        need = Q.required_gates(plan)
        ok("motion_first_plan", plan["motion_first"] is True and {"G1d", "G1e", "G5"} <= set(need[0]) and not {"G4c", "G4d"} & set(need[0]) and not need[2], need)
        ok("motion_first_reports", Q.required_reports(plan) == ["motion-qa", "deform-check", "flesh-fit"])
        ok("motion_first_changes_the_plan", Q.plan_fingerprint(plan) != Q.plan_fingerprint({**plan, "motion_first": False}))
        ok("old_plans_keep_their_fingerprint", Q.plan_fingerprint({**plan, "motion_first": None}) == Q.plan_fingerprint({k: v for k, v in plan.items() if k != "motion_first"}))
        ok("motion_gate_not_skippable", any("G1e cannot be skipped" in x for x in Q.required_gates(
            {**plan, "stages": plan["stages"] + [{"id": "x", "enabled": True, "gate": ["G1e n/a (no time)", "G2"]}]})[2]))
        mj, vid = os.path.join(p, "working", "motion.json"), os.path.join(p, "reports", "walk.mp4")
        write(vid, "video")
        ok("motion_example_refused", run("motion", "--project", p, "--clip", f"walk={vid}")[1]["status"] == "fail")
        example = json.load(open(mj, encoding="utf-8"))
        walk = example["clips"][0]
        motion = {"clips": [{**walk, "name": "walk"}, {"name": "idle", "loop": True, "source": {"type": "keys"}}]}
        write(mj, motion)
        out = run("motion", "--project", p, "--clip", f"walk={vid}")[1]
        ok("every_clip_needs_a_preview", out["status"] == "fail" and any(e.startswith("idle: no preview") for e in out["metrics"]["errors"]), out)
        out = run("motion", "--project", p, "--clip", f"walk={vid}", f"idle={vid}")[1]
        ok("motion_ready", out["status"] == "needs_review", out)
        ok("order_of_steps_is_shown", any("front right → hind left → front left → hind right" in x for x in out["notes"]), out["notes"])
        for name, change, want in (("gait_without_steps", {"steps": None}, "a gait needs steps"), ("video_without_rights", {"source": {"type": "video", "where": "x"}}, "source.rights"),
                                   ("unknown_source", {"source": {"type": "magic"}}, "source.type")):
            ok(name, any(want in e for e in Q.motion_problems({"clips": [{**walk, **change}]})[0]))
        run("approve", "--project", p, "--gate", "G1e", "--quote", "tự nhiên hơn rồi đó")
        write(os.path.join(p, MR.CONTRACT), good)
        run("limits", "--project", p)
        run("approve", "--project", p, "--gate", "G1d", "--quote", "duyệt")
        rig, clips = {"rig": "r1", "SM_Cat_Body": "b1"}, {"idle": {}, "walk": {}}
        write(rep(p, "gate-G5.json"), {"gate": "G5", "status": "needs_review"})
        write(rep(p, "motion-qa.json"), {"status": "pass", "rig_fingerprint": rig, "clips": clips})
        write(rep(p, "deform-check.json"), {"status": "pass", "rig_fingerprint": rig, "metrics": {"clips": clips}})
        write(rep(p, "flesh-fit.json"), {"status": "pass", "rig_fingerprint": rig, "clips": clips})
        done = p
        ok("motion_first_clips_can_be_approved", approve(p, "G5")[0], approve(p, "G5"))
        for name, fn, want in (
                ("skin_was_not_simulated", lambda p: os.remove(rep(p, "flesh-fit.json")), "flesh-fit is missing"),
                ("one_clip_with_plain_skin", alter("flesh-fit.json", clips={"walk": {}}), "no skin of their own: idle"),
                ("simulated_skin_of_another_rig", alter("flesh-fit.json", rig_fingerprint={"rig": "r0"}), "another version of the skin"),
                ("clips_not_measured", lambda p: os.remove(rep(p, "deform-check.json")), "deform-check is missing"),
                ("clips_with_folds", alter("deform-check.json", status="fail"), "deform-check is fail"),
                ("movement_never_approved", lambda p: os.remove(rep(p, "gate-G1e.json")), "G1e (movement) is not approved"),
                ("movement_changed_afterwards", lambda p: write(os.path.join(p, "working", "motion.json"), {"clips": motion["clips"][:1]}), "changed after the user approved the movement"),
                ("clip_added_afterwards", lambda p: write(os.path.join(p, MR.CONTRACT), {**good, "clips": good["clips"] + [{"name": "happy", "loop": False}]}), "never approved the movement of: happy")):
            p = os.path.join(tmp, "projects", "mf_" + name)
            shutil.copytree(done, p)
            fn(p)
            yes, text = approve(p, "G5")
            ok(name, not yes and want in text, text)
            ok(name + "_g8", want in final(p)[1], final(p))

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
