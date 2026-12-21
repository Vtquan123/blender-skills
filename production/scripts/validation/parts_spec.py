"""parts.json: the measured parts list of a model built from a reference (plain Python, no bpy).

Loaded by gates.py (gate G1a, before any geometry exists) and by blender/assembly_check.py (gate G2a, on the
built model), so both read the same file the same way. Guide: .claude/skills/references/parts-list.md

load(path)     -> dict; ValueError with the reason when the file is not JSON
validate(data) -> {"errors", "warnings", "unknown", "parts", "tol", "size", "triangles_max", "blender_unit_m"}
                  lengths are converted to metres; a value that is null stays None and is listed in "unknown"
"""
import json
import math

UNITS = {"mm": 0.001, "cm": 0.01, "m": 1.0}
JOINTS = ("touch", "overlap", "clearance")
EPS = 1e-6            # metres; float noise, not a tolerance
AXES = "XYZ"


def load(path):
    with open(path, encoding="utf-8") as fh:
        try:
            return json.load(fh)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path} is not valid JSON: {exc}") from None


def is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def box_gap(a, b):
    """Distance between two axis-aligned boxes ((min, max), metres); 0 when they touch or intersect."""
    d = [max(a[0][i] - b[1][i], b[0][i] - a[1][i], 0.0) for i in range(3)]
    return math.sqrt(sum(x * x for x in d))


def box_depth(a, b):
    """Smallest side of the boxes' common volume; negative when they are apart."""
    return min(min(a[1][i], b[1][i]) - max(a[0][i], b[0][i]) for i in range(3))


def part_box(p):
    if None in p["size"] or None in p["center"]:
        return None
    return ([c - s / 2 for c, s in zip(p["center"], p["size"])],
            [c + s / 2 for c, s in zip(p["center"], p["size"])])


def validate(data):
    out = {"errors": [], "warnings": [], "unknown": [], "parts": [], "size": [None] * 3,
           "tol": {"size": None, "position": None, "gap": None}, "triangles_max": None, "blender_unit_m": 1.0}
    err, warn, unknown = out["errors"].append, out["warnings"].append, out["unknown"].append
    if not isinstance(data, dict):
        err("parts.json must be an object")
        return out
    if str(data.get("notes", "")).startswith("EXAMPLE"):
        err("this is still the example from the template: replace every value, then the notes")
    k = UNITS.get(data.get("unit")) if isinstance(data.get("unit"), str) else None
    if k is None:
        err(f"unit must be one of {', '.join(UNITS)} (got {data.get('unit')!r})")
        k = 1.0

    def length(v, where, minimum=None, strict=False):
        """Number in metres, or None when null (unknown) or invalid (an error is recorded)."""
        if v is None:
            unknown(where)
            return None
        if not is_number(v) or (minimum is not None and (v <= minimum if strict else v < minimum)):
            err(f"{where}: expected a number{'' if minimum is None else ' > 0' if strict else ' >= 0'}, got {v!r}")
            return None
        return v * k

    def vec(v, where, minimum=None):
        if v is None:
            unknown(where)
            return [None] * 3
        if not isinstance(v, list) or len(v) != 3:
            err(f"{where}: expected [x, y, z], got {v!r}")
            return [None] * 3
        return [length(x, f"{where}.{AXES[i]}", minimum, True) for i, x in enumerate(v)]

    bu = data.get("blender_unit_m", 1.0)
    if is_number(bu) and bu > 0:
        out["blender_unit_m"] = float(bu)
    else:
        err(f"blender_unit_m: expected a number > 0, got {bu!r}")
    tol = data.get("tolerance") or {}
    if not isinstance(tol, dict):
        err("tolerance must be an object")
        tol = {}
    for key in sorted(set(tol) - set(out["tol"])):
        err(f"tolerance.{key}: unknown key (use {', '.join(out['tol'])})")
    for key in out["tol"]:
        out["tol"][key] = length(tol.get(key), f"tolerance.{key}", 0)
    out["size"] = vec(data.get("size"), "size", 0)
    tris = (data.get("budget") or {}).get("triangles") if isinstance(data.get("budget") or {}, dict) else "?"
    if tris is None:
        unknown("budget.triangles")
    elif isinstance(tris, int) and not isinstance(tris, bool) and tris > 0:
        out["triangles_max"] = tris
    else:
        err(f"budget.triangles: expected a positive integer, got {tris!r}")

    parts = data.get("parts")
    if not isinstance(parts, list) or not parts:
        err("parts must be a non-empty list")
        return out
    ids, objects = {}, {}
    for i, p in enumerate(parts):
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not p["id"]:
            err(f"parts[{i}]: needs a text id")
            continue
        pid = p["id"]
        if pid in ids:
            err(f"{pid}: duplicate id")
            continue
        obj = p.get("object") or pid
        if obj in objects:
            err(f"{pid}: object {obj!r} already belongs to {objects[obj]} (one mesh object per part)")
        objects[obj] = pid
        q = {"id": pid, "object": obj, "size": vec(p.get("size"), f"{pid}.size", 0),
             "center": vec(p.get("center"), f"{pid}.center"), "attach": []}       # first entry = parent
        if "attach" not in p:
            err(f"{pid}: attach is missing (use null only for the root part)")
        given = p.get("attach")
        for a in given if isinstance(given, list) else [] if given is None else [given]:
            if not isinstance(a, dict) or not isinstance(a.get("to"), str) or a.get("joint") not in JOINTS:
                err(f'{pid}.attach: expected {{"to": <part id>, "joint": {" | ".join(JOINTS)}}}, got {a!r}')
                continue
            if a["to"] in [x["to"] for x in q["attach"]]:
                err(f"{pid}.attach: {a['to']} is listed twice")
                continue
            c = {"to": a["to"], "joint": a["joint"], "gap": None, "depth": None}
            if a["joint"] == "clearance":
                c["gap"] = length(a.get("gap"), f"{pid}.attach.gap", 0, True)
            elif a.get("gap") is not None:
                err(f"{pid}.attach.gap is only for joint clearance")
            if a.get("depth") is not None:
                if a["joint"] == "overlap":
                    c["depth"] = length(a["depth"], f"{pid}.attach.depth", 0, True)
                else:
                    err(f"{pid}.attach.depth is only for joint overlap")
            q["attach"].append(c)
        ids[pid] = q
    out["parts"] = list(ids.values())

    for q in out["parts"]:
        for a in (a for a in q["attach"] if a["to"] not in ids):
            err(f"{q['id']}: attached to unknown part {a['to']!r}")
    if out["errors"]:
        return out
    roots = [q["id"] for q in out["parts"] if not q["attach"]]
    if len(roots) != 1:
        err(f"exactly one root part (attach: null) expected, found {len(roots)}: {roots}")
    for q in out["parts"]:
        seen, cur = {q["id"]}, q
        while cur["attach"]:
            cur = ids[cur["attach"][0]["to"]]
            if cur["id"] in seen:
                err(f"{q['id']}: attach chain is a loop and never reaches the root")
                break
            seen.add(cur["id"])
    _check_numbers(out, ids, 1 / k, data["unit"])
    return out


def _check_numbers(out, ids, to_unit, unit):
    """Contradictions between the declared numbers, found before anything is modelled.

    A part lies inside its box, so the distance between two boxes is a lower bound for the real gap: a gap here
    is certain, while "boxes touch" does not prove that the parts will."""
    def show(m):
        return f"{round(m * to_unit, 4):g} {unit}"

    def report(value, tol, msg):
        if tol is None:
            if value > EPS:
                out["warnings"].append(msg + " (tolerance not set)")
        elif value > tol + EPS:
            out["errors"].append(msg)

    for q, a in ((q, a) for q in out["parts"] for a in q["attach"]):
        ba, bb = part_box(q), part_box(ids[a["to"]])
        if not (ba and bb):
            continue
        gap, name = box_gap(ba, bb), f"{q['id']} -> {a['to']}"
        if a["joint"] == "clearance":
            if a["gap"] is not None:
                report(gap - a["gap"], out["tol"]["gap"],
                       f"{name}: the numbers leave {show(gap)} between the boxes, clearance is {show(a['gap'])}")
        elif a["joint"] == "touch" or gap > EPS:
            report(gap, out["tol"]["gap"] if a["joint"] == "touch" else 0.0,
                   f"{name}: the numbers leave a {show(gap)} gap, joint is {a['joint']}")
        elif box_depth(ba, bb) < (a["depth"] or 0) - EPS or box_depth(ba, bb) <= EPS:
            out["errors"].append(f"{name}: the boxes share {show(max(box_depth(ba, bb), 0))}, joint is overlap"
                                 + (f" {show(a['depth'])}" if a["depth"] else ""))
    boxes = [part_box(q) for q in out["parts"]]
    if None in boxes:
        return
    for i in range(3):
        if out["size"][i] is None:
            continue
        total = max(b[1][i] for b in boxes) - min(b[0][i] for b in boxes)
        report(abs(total - out["size"][i]), out["tol"]["size"],
               f"size.{AXES[i]} is {show(out['size'][i])} but the parts span {show(total)}")
