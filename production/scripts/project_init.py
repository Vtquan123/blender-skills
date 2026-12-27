#!/usr/bin/env python3
"""Create a Production Mode project workspace (runs with plain Python 3.9+, outside Blender).

    python3 production/scripts/project_init.py --workspace ~/3d-production-workspace \
        --name calico_cat --source /path/to/calicocat_3d.glb [--preset web-desktop] [--category cat]

Model built from a reference instead of an existing file (parts list, gates G1a and G2a):

    python3 production/scripts/project_init.py --workspace ~/3d-production-workspace --name stool \
        --from-reference side.png front.png [--preset ...]

copies the pictures into input/, adds working/parts.json (example to replace) and turns the intake stage off.

Model built from a description only (brief, gates G1b and G1c, then the parts list):

    python3 production/scripts/project_init.py --workspace ~/3d-production-workspace --name stool \
        --from-brief "a small wooden stool for the kitchen of my game" [--preset ...]

A generated or sculpted mesh that has to match pictures: --source mesh.glb --pictures front.png side.png
(route source, and qa-visual compares with the pictures).

Made from pictures or words and it moves: ask the user which comes first, then add --motion-first yes (the movement, then a
surface made for it: working/motion.json, gate G1e) or --motion-first no. Guide: blender-director/references/motion-first.md

Creates projects/<name>/{input,working,output,textures,reports,checkpoints}, PROJECT.md (project memory, read
first by the agent) and working/recipe.json (rebuild steps), COPIES the source into
input/ (the original is never moved or modified), records its SHA-256, and writes:
  output-spec.yaml   (template, with preset/category values merged when given and PyYAML is available)
  plan.yaml          (template)
  state.json         (empty stage table)
Existing projects are never overwritten; re-running only fills in missing files.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TPL = os.path.join(REPO, "production", "templates")
PRESETS = os.path.join(REPO, "production", "presets")
SUBDIRS = ("input", "working", "output", "textures", "reports", "checkpoints", os.path.join("input", "motion"))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def deep_merge(base, extra):
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--name", required=True)
    kind = ap.add_mutually_exclusive_group(required=True)
    kind.add_argument("--source", help="existing model file")
    kind.add_argument("--from-reference", nargs="+", metavar="IMAGE", help="build from these reference pictures")
    kind.add_argument("--from-brief", metavar="REQUEST", help="build from words: what the user asked for, word for word")
    ap.add_argument("--pictures", nargs="+", default=[], metavar="IMAGE", help="with --source: what it has to look like")
    ap.add_argument("--motion-first", choices=("yes", "no"), help="the user's answer: movement first, or surface first")
    ap.add_argument("--preset", help="web-mobile | web-desktop | web-hero (file in production/presets)")
    ap.add_argument("--category", help="file in production/presets/categories")
    a = ap.parse_args(argv)

    sources = [os.path.abspath(os.path.expanduser(p)) for p in ([a.source] if a.source else a.from_reference or []) + a.pictures]
    for src in sources:
        if not os.path.isfile(src):
            sys.exit(f"source not found: {src}")
    if a.pictures and not a.source:
        sys.exit("--pictures goes with --source; use --from-reference to build from pictures")
    if a.motion_first and a.source and not a.pictures:
        sys.exit("--motion-first is for models made from pictures or words; an existing model has its surface already")
    names = [os.path.basename(s) for s in sources]
    if len(set(names)) != len(names):
        sys.exit(f"input files need different file names: {names}")
    proj = os.path.join(os.path.abspath(os.path.expanduser(a.workspace)), "projects", a.name)
    for d in SUBDIRS:
        os.makedirs(os.path.join(proj, d), exist_ok=True)

    manifest_path = os.path.join(proj, "input", "MANIFEST.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {"files": {}}
    for src in sources:
        dst = os.path.join(proj, "input", os.path.basename(src))
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
        src_hash, dst_hash = sha256(src), sha256(dst)
        if src_hash != dst_hash:
            sys.exit(f"input/{os.path.basename(src)} exists but differs from the source; refusing to continue")
        manifest["files"][os.path.basename(dst)] = {"sha256": dst_hash, "bytes": os.path.getsize(dst),
                                                    "copied_from": src, "copied_at": datetime.now().isoformat()}
    json.dump(manifest, open(manifest_path, "w"), indent=2)

    spec_path = os.path.join(proj, "output-spec.yaml")
    if not os.path.exists(spec_path):
        text = open(os.path.join(TPL, "output-spec.yaml")).read()
        merged_note = ""
        if a.preset or a.category:
            try:
                import yaml  # optional
                spec = yaml.safe_load(text)
                if a.preset:
                    p = yaml.safe_load(open(os.path.join(PRESETS, f"{a.preset}.yaml")))
                    p.pop("preset", None)
                    deep_merge(spec, p)
                if a.category:
                    spec["asset"]["category"] = a.category
                spec["asset"]["name"] = a.name
                text = ("# Output Specification for %s — generated from template + preset %s; edit freely.\n"
                        % (a.name, a.preset or "-")) + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)
            except ImportError:
                merged_note = "PyYAML not installed: template copied unchanged; copy preset values by hand"
        open(spec_path, "w").write(text)
        if merged_note:
            print(merged_note)

    plan_path = os.path.join(proj, "plan.yaml")
    if not os.path.exists(plan_path):
        text = open(os.path.join(TPL, "plan.yaml")).read()
        if a.from_reference:
            text = text.replace("route: source   ", "route: reference")
            text = text.replace("{id: intake,    enabled: true, ", "{id: intake,    enabled: false,")
            text = text.replace("{id: geometry,  enabled: false, skill: null,               gate: G2, ",
                                "{id: geometry,  enabled: true,  skill: null,               gate: [G1a, G2a, G2],")
        if a.from_brief:
            text = text.replace("route: source", "route: brief ")
            text = text.replace("{id: intake,    enabled: true, ", "{id: intake,    enabled: false,")
            text = text.replace("{id: geometry,  enabled: false, skill: null,               gate: G2, ",
                                "{id: geometry,  enabled: true,  skill: null,               gate: [G1b, G1c, G1a, G2a, G2],")
        if a.pictures:
            text = text.replace("scene: false", "compare_pictures: true    # input/ holds pictures the result has to match\nscene: false", 1)
        if a.motion_first:
            text = text.replace("motion_first: null ", f"motion_first: {'true' if a.motion_first == 'yes' else 'false'} ", 1)
        if a.motion_first == "yes":
            why = "n/a (motion first: the skin is made for the clips, each frame is measured)"
            text = text.replace("{id: rig,       enabled: false,", "{id: rig,       enabled: true, ").replace("gate: [G4a, G4b, G4c],", f'gate: [G4a, G4b, "G4c {why}", "G4d {why}"],')
            text = text.replace("{id: animation, enabled: false,", "{id: animation, enabled: true, ")
        open(plan_path, "w").write(text)
    motion_path = os.path.join(proj, "working", "motion.json")
    if a.motion_first == "yes" and not os.path.exists(motion_path):
        shutil.copy2(os.path.join(TPL, "motion.json"), motion_path)
    brief_path = os.path.join(proj, "working", "brief.json")
    if a.from_brief and not os.path.exists(brief_path):
        brief = json.load(open(os.path.join(TPL, "brief.json"), encoding="utf-8"))
        brief.update(asset=a.name, request=a.from_brief)
        with open(brief_path, "w", encoding="utf-8") as fh:
            json.dump(brief, fh, indent=2, ensure_ascii=False)
    parts_path = os.path.join(proj, "working", "parts.json")
    if (a.from_reference or a.from_brief) and not os.path.exists(parts_path):
        text = open(os.path.join(TPL, "parts.json")).read()       # text, to keep one line per part
        text = text.replace('"asset": "stool"', f'"asset": {json.dumps(a.name)}')
        text = text.replace('"references": []', f'"references": {json.dumps([f"input/{n}" for n in names])}')
        open(parts_path, "w").write(text)

    # project memory (read first by the agent) and the rebuild recipe
    pm = os.path.join(proj, "PROJECT.md")
    if not os.path.exists(pm):
        t = open(os.path.join(TPL, "PROJECT.md")).read()
        if a.from_brief:
            t = t.replace("`input/{{source}}` (SHA-256 in `input/MANIFEST.json`, never modified)", "words (`working/brief.json`)")
            t = t.replace("_(what the user asked for, copied from the chat; the QA agents judge against this)_", f'"{a.from_brief}"')
        t = (t.replace("{{name}}", a.name).replace("{{source}}", "`, `input/".join(names))
              .replace("{{created}}", datetime.now().strftime("%Y-%m-%d")))
        open(pm, "w").write(t)
    rc = os.path.join(proj, "working", "recipe.json")
    if not os.path.exists(rc):
        shutil.copy2(os.path.join(TPL, "recipe.json"), rc)
    os.makedirs(os.path.join(proj, "working", "scripts"), exist_ok=True)

    state_path = os.path.join(proj, "state.json")
    if not os.path.exists(state_path):
        json.dump({"schema": 1, "project": a.name, "mode": "ANALYZE", "stages": {},
                   "last_good_checkpoint": None, "created_at": datetime.now().isoformat()},
                  open(state_path, "w"), indent=2)

    done = {"ok": True, "project_dir": proj}
    if a.source:
        first = manifest["files"][names[0]]
        done.update(input=os.path.join(proj, "input", names[0]), sha256=first["sha256"])
    elif a.from_brief:
        done.update(brief=brief_path, parts=parts_path)
    else:
        done.update(input=[os.path.join(proj, "input", n) for n in names], parts=parts_path)
    print(json.dumps(done, indent=2))


if __name__ == "__main__":
    main()
