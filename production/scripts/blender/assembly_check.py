"""Assembly check (gate G2a): do the parts of a built model touch, overlap or clear each other as intended?

Topology metrics look at each surface and cannot see that a leg stops 5 cm below the seat. This script measures the
distance between parts and compares sizes, positions and triangles with parts.json. Nothing in the scene is changed.
Guide: .claude/skills/references/parts-list.md

args, with a parts list:
    project_dir   (str)            reads <project_dir>/working/parts.json; writes reports/assembly.json, gate-G2a.json
    parts_file    (str, optional)  another path to the parts list
args, without a parts list (any mesh, also a single joined one):
    objects       (list[str])      mesh objects to check for floating pieces
    contact_tol_m (float)          pieces closer than this count as connected; default 0.1 % of the bbox diagonal
    blender_unit_m (float, 1.0)    metres per Blender unit (0.001 when 1 unit = 1 mm)
common:
    evaluated     (bool, True)     measure with modifiers applied

Parts that run into each other without a listed joint are reported too.
Measured per part: gap to every part it is attached to (smallest surface distance), penetration (deepest point of one part inside the
other; sampled, so it can read a few percent low; needs both closed), size and centre of the world bounding box, floating pieces inside the part. A tolerance or
size left null is recorded, never judged: the gate becomes needs_review. The gate is also needs_review while the
parts list in use was not approved (gate G1a, same file contents).

returns {"ok", "status", "unit", "parts", "assembly", "gate"}; lengths in the unit of parts.json (metres without one)
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

MAX_EDGE_PAIRS = 20_000_000
MAX_SHELLS = 400
MAX_SAMPLES = 20_000
RAYS = [Vector(d).normalized() for d in ((0.5257, 0.7123, 0.4649), (-0.6131, 0.2963, 0.7323), (0.2311, -0.8017, 0.5512))]


def _load(name, *rel):
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
    path = os.path.join(here, *rel, f"{name}.py")
    if os.path.exists(path):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod
    if name in sys.modules:
        return sys.modules[name]
    raise ImportError(f"{name}.py not found")


C = _load("u3d_common")
S = _load("parts_spec", "..", "validation")


class Shape:
    """Triangles in world space (metres) with what the distance queries need."""

    def __init__(self, co, tris):
        self.co, self.tris = co, tris
        used = np.unique(tris)
        self.pts = co[used]
        self.mn, self.mx = self.pts.min(0), self.pts.max(0)
        # work around the shape's own middle: BVHTree is single precision
        self.origin = (self.mn + self.mx) / 2
        self._bvh = None
        e = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
        self.edges, n = np.unique(e, axis=0, return_counts=True)
        self.closed = bool((n % 2 == 0).all())       # welded shells may share an edge (4 faces)

    @property
    def bvh(self):
        if self._bvh is None:
            self._bvh = BVHTree.FromPolygons((self.co - self.origin).tolist(), self.tris.tolist(), all_triangles=True)
        return self._bvh

    @property
    def diag(self):
        return float(np.linalg.norm(self.mx - self.mn))

    def distance(self, p):
        return self.bvh.find_nearest(Vector(p - self.origin))[3]

    def contains(self, p):
        """Winding along three rays, majority vote; shells of one part may overlap each other."""
        votes, step = 0, max(self.diag * 1e-6, 1e-9)
        for d in RAYS:
            o, w = Vector(p - self.origin), 0
            for _ in range(10_000):
                hit, n, _, _ = self.bvh.ray_cast(o, d)
                if hit is None:
                    break
                w += 1 if n.dot(d) > 0 else -1
                o = hit + d * step
            votes += w != 0
        return votes >= 2


def read_shape(ob, evaluated, unit_m, notes):
    vl = bpy.context.view_layer
    if evaluated and vl.objects.get(ob.name) is ob:
        src = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
        me = src.to_mesh()
    else:
        if evaluated and ob.modifiers:
            notes.append(f"{ob.name}: not in the active view layer, measured without modifiers")
        src, me = None, ob.data
    me.calc_loop_triangles()
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", tris)
    if src is not None:
        src.to_mesh_clear()
    mw = np.array(ob.matrix_world)
    co = (co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]) * unit_m
    # weld identical positions: UV-seam splits (GLB) would make a closed part look open
    co, inv = np.unique(co, axis=0, return_inverse=True)
    tris = inv.reshape(-1)[tris.reshape(-1, 3)]
    tris = tris[(tris[:, 0] != tris[:, 1]) & (tris[:, 1] != tris[:, 2]) & (tris[:, 2] != tris[:, 0])]
    return Shape(co, tris) if len(tris) else None


def _box_dist(mn, mx, bmn, bmx):
    return np.linalg.norm(np.maximum(np.maximum(mn - bmx, bmn - mx), 0), axis=-1)


def _segment_dist(p1, q1, p2, q2):
    """Distances between segment pairs (Ericson, Real-Time Collision Detection 5.1.9), row by row."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e = (d1 * d1).sum(1), (d2 * d2).sum(1)
    f, c, b = (d2 * r).sum(1), (d1 * r).sum(1), (d1 * d2).sum(1)
    a, e = np.maximum(a, 1e-30), np.maximum(e, 1e-30)
    den = a * e - b * b
    s = np.where(den > 1e-12 * a * e, np.clip((b * f - c * e) / np.where(den > 0, den, 1), 0, 1), 0.0)
    t = (b * s + f) / e
    s = np.where(t < 0, np.clip(-c / a, 0, 1), np.where(t > 1, np.clip((b - c) / a, 0, 1), s))
    t = np.clip(t, 0, 1)
    return np.linalg.norm(r + d1 * s[:, None] - d2 * t[:, None], axis=1)


def surface_gap(a, b, stop=0.0):
    """Smallest distance between two surfaces → (gap, exact). Stops early once the gap is <= stop."""
    best = np.inf
    for x, y in ((a, b), (b, a)):                       # vertex to face, nearest candidates first
        lower = _box_dist(x.pts, x.pts, y.mn, y.mx)
        for i in np.argsort(lower):
            if lower[i] >= best:
                break
            best = min(best, y.distance(x.pts[i]))
            if best <= stop:
                return best, True
    off = b.origin - a.origin
    moved = BVHTree.FromPolygons((b.co - a.origin).tolist(), b.tris.tolist(), all_triangles=True) \
        if (np.abs(off) <= (a.mx - a.mn + b.mx - b.mn) / 2 + 1e-9).all() else None
    if moved and a.bvh.overlap(moved):                  # surfaces cross
        return 0.0, True
    seg = []                                            # edge to edge
    for x, y in ((a, b), (b, a)):
        p, q = x.co[x.edges[:, 0]], x.co[x.edges[:, 1]]
        near = _box_dist(np.minimum(p, q), np.maximum(p, q), y.mn, y.mx) < best
        seg.append((p[near], q[near]))
    (p1, q1), (p2, q2) = seg
    if len(p1) * len(p2) > MAX_EDGE_PAIRS:
        return best, False                              # dense meshes: vertices are close enough, but say so
    mn2, mx2 = np.minimum(p2, q2), np.maximum(p2, q2)
    for i in range(len(p1)):
        k = _box_dist(np.minimum(p1[i], q1[i]), np.maximum(p1[i], q1[i]), mn2, mx2) < best
        if k.any():
            n = int(k.sum())
            best = min(best, float(_segment_dist(np.repeat(p1[i:i + 1], n, 0), np.repeat(q1[i:i + 1], n, 0),
                                                 p2[k], q2[k]).min()))
            if best <= stop:
                break
    return best, True


def _clip(poly, mn, mx):
    for ax in range(3):
        for lim, sign in ((mn[ax], 1), (mx[ax], -1)):
            out = []
            for i, p in enumerate(poly):
                q = poly[(i + 1) % len(poly)]
                dp, dq = sign * (p[ax] - lim), sign * (q[ax] - lim)
                if dp >= 0:
                    out.append(p)
                if (dp > 0) != (dq > 0) and dp != dq:
                    out.append(p + (q - p) * (dp / (dp - dq)))
            poly = out
            if len(poly) < 3:
                return []
    return poly


def penetration(a, b):
    """Depth of the deepest surface point of one part inside the other; None unless both are closed."""
    mn, mx = np.maximum(a.mn, b.mn), np.minimum(a.mx, b.mx)
    if (mx - mn < 0).any():
        return 0.0
    if not (a.closed and b.closed):
        return None
    step, deepest = max(float(np.linalg.norm(mx - mn)) / 64, 1e-9), 0.0
    for x, y in ((a, b), (b, a)):
        pts = []
        t = x.co[x.tris]
        for tri in t[_box_dist(t.min(1), t.max(1), mn, mx) <= 0]:    # sample only what lies in the common box
            poly = _clip(list(tri), mn, mx)
            for i in range(1, len(poly) - 1):
                o, u, v = poly[0], poly[i] - poly[0], poly[i + 1] - poly[0]
                n = int(min(max(np.ceil(max(np.linalg.norm(u), np.linalg.norm(v)) / step), 1), 64))
                g = np.array([(j / n, k / n) for j in range(n + 1) for k in range(n + 1 - j)])
                pts.append(o + g[:, :1] * u + g[:, 1:] * v)
        if not pts:
            continue
        pts = np.concatenate(pts)
        pts = pts[::max(1, len(pts) // MAX_SAMPLES)]
        depth = np.array([y.distance(p) for p in pts])
        for i in np.argsort(-depth):                    # deepest candidate first: the first one inside is the answer
            if depth[i] <= deepest:
                break
            if y.contains(pts[i]):
                deepest = float(depth[i])
                break
    return deepest


def split_shells(shape):
    """Connected pieces of a (welded) shape."""
    lab, t = np.arange(len(shape.co)), shape.tris
    while True:
        m = lab[t].min(1)
        new = lab.copy()
        for c in range(3):
            np.minimum.at(new, t[:, c], m)
        new = new[new]
        if np.array_equal(new, lab):
            break
        lab = new
    tl = lab[t[:, 0]]
    return [Shape(shape.co, shape.tris[tl == u]) for u in np.unique(tl)]


def floating_groups(shells, tol):
    """Group pieces that touch, cross or contain each other. Returns lists of indices, largest group first."""
    parent = list(range(len(shells)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(shells)):
        for j in range(i + 1, len(shells)):
            a, b = shells[i], shells[j]
            if find(i) == find(j) or _box_dist(a.mn, a.mx, b.mn, b.mx) > tol:
                continue
            if surface_gap(a, b, stop=tol)[0] <= tol or \
                    (a.closed and a.contains(b.pts[0])) or (b.closed and b.contains(a.pts[0])):
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(shells)):
        groups.setdefault(find(i), []).append(i)
    size = {k: sum(len(shells[i].tris) for i in g) for k, g in groups.items()}
    return [groups[k] for k in sorted(groups, key=lambda k: -size[k])]


def _pieces(shape, tol, unit, notes, name):
    """Floating pieces of one mesh: everything not connected to its largest group."""
    shells = split_shells(shape)
    if len(shells) > MAX_SHELLS:
        notes.append(f"{name}: {len(shells)} pieces (limit {MAX_SHELLS}), floating pieces not checked")
        return {"shells": len(shells), "floating": None}
    groups = floating_groups(shells, tol)
    return {"shells": len(shells), "floating": len(groups) - 1, "floating_at": [
        {"center": _r((np.min([shells[i].mn for i in g], 0) + np.max([shells[i].mx for i in g], 0)) / 2 / unit),
         "triangles": int(sum(len(shells[i].tris) for i in g))} for g in groups[1:21]]}


def _r(v, n=4):
    if v is None:
        return None
    return [round(float(x), n) for x in v] if np.ndim(v) else round(float(v), n)


def check_objects(args):
    unit_m = float(args.get("blender_unit_m", 1.0))
    notes, shapes = [], []
    for name in args["objects"]:
        ob = bpy.data.objects.get(name)
        if ob is None or ob.type != "MESH":
            return C.result_error(f"mesh object not found: {name}")
        sh = read_shape(ob, bool(args.get("evaluated", True)), unit_m, notes)
        if sh is None:
            return C.result_error(f"{name} has no faces")
        shapes.append(sh)
    off = np.cumsum([0] + [len(s.co) for s in shapes])
    whole = Shape(np.concatenate([s.co for s in shapes]), np.concatenate([s.tris + o for s, o in zip(shapes, off)]))
    tol = args.get("contact_tol_m")
    tol = whole.diag * 1e-3 if tol is None else float(tol)
    pieces = _pieces(whole, tol, 1.0, notes, "model")
    status = "needs_review" if pieces["floating"] is None else "fail" if pieces["floating"] else "pass"
    return C.result_ok(status=status, unit="m", notes=notes,
                       assembly={**pieces, "contact_tol": _r(tol, 6), "triangles": len(whole.tris),
                                 "size": _r(whole.mx - whole.mn)})


def _approval(project, sha):
    g = C.read_json(os.path.join(project, "reports", "gate-G1a.json"), {}) if project else {}
    return bool(g.get("approved_by")) and (g.get("metrics") or {}).get("parts_sha256") == sha


def run(args: dict) -> dict:
    bpy.context.view_layer.update()
    if args.get("objects"):
        return check_objects(args)
    project = args.get("project_dir")
    path = args.get("parts_file") or (os.path.join(project, "working", "parts.json") if project else None)
    if not path:
        return C.result_error("give project_dir, parts_file or objects")
    if not os.path.exists(path):
        return C.result_error(f"parts list not found: {path}")
    try:
        data = S.load(path)
    except ValueError as exc:
        return C.result_error(str(exc))
    spec = S.validate(data)
    if spec["errors"]:
        return C.result_error("parts.json has errors, fix them first (gates.py parts)", errors=spec["errors"])

    unit, tol = S.UNITS[data["unit"]], spec["tol"]
    notes, unset, rows, shapes = [], [], {}, {}
    for p in spec["parts"]:
        ob = bpy.data.objects.get(p["object"])
        sh = read_shape(ob, bool(args.get("evaluated", True)), spec["blender_unit_m"], notes) \
            if ob is not None and ob.type == "MESH" else None
        rows[p["id"]] = {"object": p["object"], "problems": []}
        if sh is None:
            rows[p["id"]]["problems"].append("missing object" if ob is None else "not a mesh or no faces")
        else:
            shapes[p["id"]] = sh
    if not shapes:
        return C.result_error("none of the parts exists in this file",
                              missing=[p["object"] for p in spec["parts"]])
    mn, mx = np.min([s.mn for s in shapes.values()], 0), np.max([s.mx for s in shapes.values()], 0)
    contact = tol["gap"] if tol["gap"] is not None else float(np.linalg.norm(mx - mn)) * 1e-3
    noise = max(S.EPS, float(np.linalg.norm(mx - mn)) * 2e-6)       # BVHTree is single precision
    contact = max(contact, noise)

    def compare(values, target, limit, key, where, problems):
        """Per axis: measured vs declared. Undecided numbers are listed as unset, not judged."""
        for i, want in enumerate(target):
            if want is None:
                unset.append(f"{where}{key}.{S.AXES[i]}")
            elif limit is not None and abs(values[i] - want) > limit + noise:
                problems.append(f"{key}.{S.AXES[i]} {_r(values[i] / unit)} instead of {_r(want / unit)} {data['unit']}")

    def joint(p, a, sh, other, row):
        """Measure one joint and judge it by its type."""
        depth = penetration(sh, other)
        gap, exact = (0.0, True) if depth and depth > noise else surface_gap(sh, other)
        j = {"to": a["to"], "type": a["joint"], "gap": _r(gap / unit),
             "penetration": _r(None if depth is None else depth / unit)}
        row["joints"].append(j)
        if not exact:
            j["approximate"] = True
            notes.append(f"{p['id']}: dense meshes, gap measured from vertices only (never too small)")
        if depth is None:
            notes.append(f"{p['id']} -> {a['to']}: a part is not closed, penetration not measured")
            if a["joint"] != "overlap" or a["depth"] or gap > noise:
                unset.append(f"{p['id']}.penetration")
        u = data["unit"]
        if a["joint"] == "touch":
            if tol["gap"] is not None and gap > tol["gap"] + noise:
                row["problems"].append(f"floats {_r(gap / unit)} {u} from {a['to']}")
            if tol["gap"] is not None and depth is not None and depth > tol["gap"] + noise:
                row["problems"].append(f"sinks {_r(depth / unit)} {u} into {a['to']}, joint is touch")
        elif a["joint"] == "clearance":
            if depth is not None and depth > noise:
                row["problems"].append(f"sinks {_r(depth / unit)} {u} into {a['to']}, clearance is {_r((a['gap'] or 0) / unit)}")
            elif a["gap"] is None:
                unset.append(f"{p['id']}.attach.gap")
            elif tol["gap"] is not None and abs(gap - a["gap"]) > tol["gap"] + noise:
                row["problems"].append(f"clearance to {a['to']} is {_r(gap / unit)} instead of {_r(a['gap'] / unit)} {u}")
        else:
            if gap > noise and depth is not None:
                row["problems"].append(f"floats {_r(gap / unit)} {u} from {a['to']}, joint is overlap")
            elif depth is not None and depth <= noise:
                row["problems"].append(f"only touches {a['to']}, joint is overlap")
            elif depth is not None and a["depth"] and depth < a["depth"] - (tol["gap"] or 0) - noise:
                row["problems"].append(f"overlaps {a['to']} by {_r(depth / unit)} instead of at least {_r(a['depth'] / unit)} {u}")

    for p in spec["parts"]:
        row, sh = rows[p["id"]], shapes.get(p["id"])
        if sh is None:
            continue
        bad = row["problems"]
        row.update(size=_r((sh.mx - sh.mn) / unit), center=_r((sh.mx + sh.mn) / 2 / unit), triangles=len(sh.tris),
                   closed=sh.closed, **_pieces(sh, contact, unit, notes, p["id"]))
        if row["floating"]:
            bad.append(f"{row['floating']} floating piece(s) inside the part")
        elif row["floating"] is None:
            unset.append(f"{p['id']}.floating")
        compare(sh.mx - sh.mn, p["size"], tol["size"], "size", p["id"] + ".", bad)
        compare((sh.mx + sh.mn) / 2, p["center"], tol["position"], "center", p["id"] + ".", bad)
        row["joints"] = []
        for a in p["attach"]:
            if a["to"] in shapes:
                joint(p, a, sh, shapes[a["to"]], row)

    # every other pair: parts that run into each other although no joint says so
    listed = {frozenset((p["id"], a["to"])) for p in spec["parts"] for a in p["attach"]}
    order, clashes = [p["id"] for p in spec["parts"] if p["id"] in shapes], []
    for i, x in enumerate(order):
        for y in order[i + 1:]:
            a, b = shapes[x], shapes[y]
            if frozenset((x, y)) in listed or (np.minimum(a.mx, b.mx) - np.maximum(a.mn, b.mn)).min() <= noise:
                continue
            depth = penetration(a, b)
            if depth is None:
                if surface_gap(a, b)[0] <= noise:
                    unset.append(f"{x} / {y}.penetration")
            elif depth > noise:
                clashes.append({"parts": [x, y], "penetration": _r(depth / unit)})
                if tol["gap"] is not None and depth > tol["gap"] + noise:
                    rows[x]["problems"].append(f"runs {_r(depth / unit)} {data['unit']} into {y}, no joint is listed")

    total = sum(len(s.tris) for s in shapes.values())
    whole = {"size": _r((mx - mn) / unit), "triangles": total, "unlisted_overlaps": clashes, "problems": []}
    if len(shapes) == len(rows):
        compare(mx - mn, spec["size"], tol["size"], "size", "", whole["problems"])
    if spec["triangles_max"] is None:
        unset.append("budget.triangles")
    elif total > spec["triangles_max"]:
        whole["problems"].append(f"{total} triangles, budget {spec['triangles_max']}")
    unset += [f"tolerance.{k}" for k, v in tol.items() if v is None]
    fails = [f"{pid}: {x}" for pid, r in rows.items() for x in r["problems"]] + whole["problems"]

    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
    approved = _approval(project, sha)
    if not approved:
        notes.append("this version of parts.json is not approved (gates.py parts, then gates.py approve --gate G1a)")
    if unset:
        notes.append("not decided in parts.json or not measurable, recorded only: " + ", ".join(unset))
    status = "fail" if fails else "needs_review" if unset or not approved else "pass"
    joints = [j for r in rows.values() for j in r.get("joints", [])]
    gate = {"gate": "G2a", "status": status,
            "metrics": {"parts": len(rows), "parts_missing": len(rows) - len(shapes), "triangles": total,
                        "size": whole["size"], "unit": data["unit"], "parts_sha256": sha, "parts_approved": approved,
                        "max_touch_gap": max((j["gap"] for j in joints if j["type"] == "touch"), default=None),
                        "unlisted_overlaps": len(clashes),
                        "floating_pieces": sum(r.get("floating") or 0 for r in rows.values())},
            "thresholds": {**{f"tolerance.{k}": _r(None if v is None else v / unit) for k, v in tol.items()},
                           "triangles_max": spec["triangles_max"]},
            "failing": fails, "notes": notes, "at": C.now_iso()}
    out = dict(status=status, unit=data["unit"], parts=rows, assembly=whole, gate=gate)
    if project:
        rep = os.path.join(project, "reports")
        out["written"] = [C.write_json(os.path.join(rep, "assembly.json"), out),
                          C.write_gate(os.path.join(rep, "gate-G2a.json"), gate)]
    return C.result_ok(**out)
