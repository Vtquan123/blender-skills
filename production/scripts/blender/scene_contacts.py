"""Scene contacts — find objects that cut into each other, sit inside each other, or hang in the air.

Screenshots hide these: a crown through a wall, toys above the floor of their basket, a rug under a tray.
Measures only, changes nothing. Guide: `.claude/skills/references/scene-contacts.md`. Lengths are metres
(converted with the scene unit scale).

args:
    objects     (list)   object names or patterns ("SM_Prop_*"); default: every visible mesh object
    exclude     (list)   patterns left out completely (backdrops, collision proxies, helpers)
    allow       (list)   pairs that may intersect: [["SM_Plant_*", "SM_Env_Ground"], ...]; reported, not graded
    anchors     (list)   patterns that need no support (wall lamps, clouds, a hovering drone)
    ground_z    (float)  height of the floor; default: the lowest point of the tested objects
    touch       (float, 0.001)  depth up to which surfaces merely touch
    warn_depth, fail_depth  (float, 0.003, 0.015)  how deep one object may sit in another
    gap         (float, 0.005)  largest distance that still counts as resting on / attached to
    evaluated   (bool, True)    measure with modifiers applied
    max_items   (int, 60)       rows returned per list (the counts are always complete)
    project_dir (str)           write reports/scene-contacts.json with every row

returns: overall PASS / WARN / FAIL, counts, and
    intersections  [{a, b, depth, faces, kind: "cut" | "inside" | "sheet", grade}]  deepest first
    crossings      [{a, b, faces}]  only open surfaces meet (leaf through leaf): no volume, so no depth. INFO
    floating       groups with no chain of contacts to the ground: [{objects, gap_below, below}]
    unsupported    attached to something at the side or above, nothing under them: [{object, drop, below, touches}]
                   normal for lamps, pictures and swings; wrong for things that should stand. INFO, look at them
Depth is how far a point of one object lies inside a closed shell of the other. Closed shells are found
inside every object, so a pot counts even when its leaves are open. "sheet" is a single open surface
(terrain, water, a plane): depth is then the shorter part that passes through it.
"""
from __future__ import annotations

import fnmatch
import importlib.util
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def _load_common():
    f = globals().get("__file__")
    here = os.path.dirname(os.path.abspath(f)) if f else os.getcwd()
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

SAMPLES = 4000          # points tested per object of a pair; more are thinned evenly and noted
WORK = 3e7              # point x triangle products spent on one inside test; more points are thinned
DOWN, UP = Vector((0, 0, -1)), Vector((0, 0, 1))


class Mesh:
    """World-space triangles of one object."""

    def __init__(self, ob, depsgraph, evaluated):
        src = ob.evaluated_get(depsgraph) if evaluated else ob
        me = src.to_mesh()
        try:
            me.calc_loop_triangles()
            v = np.empty(len(me.vertices) * 3)
            me.vertices.foreach_get("co", v)
            t = np.empty(len(me.loop_triangles) * 3, np.int32)
            me.loop_triangles.foreach_get("vertices", t)
        finally:
            src.to_mesh_clear()
        m = np.array(src.matrix_world)
        self.name = ob.name
        self.tris = t.reshape(-1, 3)
        co = v.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        if np.linalg.det(m[:3, :3]) < 0:                           # mirrored scale turns the faces inside out
            self.tris = self.tris[:, ::-1]
        used = np.unique(self.tris)                                # loose vertices are not surface
        remap = np.zeros(len(co), np.int32)
        remap[used] = np.arange(len(used))
        self.co, self.tris = co[used], remap[self.tris]
        if len(self.tris):
            self.lo, self.hi = self.co.min(0), self.co.max(0)
            self.verts = [Vector(p) for p in self.co]
            self.bvh = BVHTree.FromPolygons(self.verts, self.tris.tolist(), all_triangles=True, epsilon=0.0)
            p0, p1, p2 = (self.co[self.tris[:, i]] for i in range(3))
            nrm = np.cross(p1 - p0, p2 - p0)
            self.up = nrm[:, 2] > 0.5 * np.maximum(np.linalg.norm(nrm, axis=1), 1e-30)
            self._shells()

    def _shells(self):
        """Split into connected shells; the closed ones together form the solid part of the object."""
        n = len(self.co)
        label = np.arange(n)
        while True:                                                # smallest vertex index spreads over each shell
            low = label[self.tris].min(1)
            new = label.copy()
            for k in range(3):
                np.minimum.at(new, self.tris[:, k], low)
            new = new[new]
            if (new == label).all():
                break
            label = new
        e = np.sort(self.tris[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
        e, count = np.unique(e, axis=0, return_counts=True)
        is_open = np.zeros(n, bool)
        is_open[label[e[count % 2 == 1][:, 0]]] = True
        solid = ~is_open[label[self.tris[:, 0]]]
        self.solid, self.corners = None, self.co[self.tris[solid]]
        if solid.all():
            self.solid = self.bvh
        elif solid.any():
            self.solid = BVHTree.FromPolygons(self.verts, self.tris[solid].tolist(), all_triangles=True, epsilon=0.0)
        self.sheet = not solid.any() and len(np.unique(label[self.tris[:, 0]])) == 1

    def inside(self, pts):
        """Generalized winding number of the solid part (sum of solid angles): exact with touching or
        overlapping shells, where counting ray hits goes wrong."""
        out = np.zeros(len(pts), bool)
        step = max(1, int(2e6 / max(len(self.corners), 1)))
        for s in range(0, len(pts), step):
            a, b, c = (self.corners[None, :, i] - pts[s:s + step, None] for i in range(3))
            la, lb, lc = (np.sqrt((v * v).sum(2)) for v in (a, b, c))
            det = (a * np.cross(b, c)).sum(2)
            den = la * lb * lc + (a * b).sum(2) * lc + (b * c).sum(2) * la + (c * a).sum(2) * lb
            out[s:s + step] = np.abs(np.arctan2(det, den).sum(1)) > np.pi          # angle / 2, inside: 2 pi
        return out


def _depth(points, other, least, thinned, name):
    """Deepest of the points inside the solid part of `other`, when deeper than `least`."""
    if other.solid is None or not points:
        return 0.0
    dist = np.array([other.solid.find_nearest(p)[3] or 0.0 for p in points])
    order = np.argsort(-dist)
    order = order[dist[order] > least]
    room = max(200, int(WORK / max(len(other.corners), 1)))
    if len(order) > room:
        thinned.add(name)
        order = order[np.linspace(0, len(order) - 1, room).astype(int)]
    co = np.array([points[i] for i in order]).reshape(-1, 3)
    for s in range(0, len(order), 64):                             # deepest first: the first hit is the answer
        hit = np.nonzero(other.inside(co[s:s + 64]))[0]
        if len(hit):
            return float(dist[order[s + hit[0]]])
    return 0.0


def _through(a, sheet, thinned):
    """How far `a` passes through a single open surface: the shorter of its two sides."""
    side = [0.0, 0.0]
    for i in _thin(np.arange(len(a.verts)), thinned, a.name):
        p = a.verts[i]
        loc, n, _, dist = sheet.bvh.find_nearest(p)
        if loc is None or dist < 1e-12:
            continue
        c = (p - loc).dot(n) / dist
        if abs(c) > 0.7:                                           # beyond the rim there is no side
            side[c < 0] = max(side[c < 0], dist)
    return min(side)


def _thin(idx, notes, name):
    if len(idx) <= SAMPLES:
        return idx
    notes.add(name)
    return idx[np.linspace(0, len(idx) - 1, SAMPLES).astype(int)]


def _candidates(a, b, faces, eps, notes):
    """Points of `a` that may lie in `b`: vertices in the shared box, and the middles of edge spans inside b."""
    lo, hi = np.maximum(a.lo, b.lo) - eps, np.minimum(a.hi, b.hi) + eps
    idx = _thin(np.nonzero(((a.co >= lo) & (a.co <= hi)).all(1))[0], notes, a.name)
    pts = [a.verts[i] for i in idx]
    if b.solid is None:
        return []
    edges = {tuple(sorted((int(t[i]), int(t[(i + 1) % 3])))) for t in a.tris[sorted(faces)[:SAMPLES]] for i in range(3)}
    for i, j in edges:                                             # two bars crossing have no vertex inside
        p, q = a.verts[i], a.verts[j]
        d = q - p
        length = d.length
        if length < eps:
            continue
        d /= length
        cuts, s = [0.0], 0.0
        for _ in range(16):
            loc, _, _, dist = b.solid.ray_cast(p + d * s, d, length - s)
            if loc is None:
                break
            cuts.append(s + dist)
            s += dist + eps
            if s >= length:
                break
        cuts.append(length)
        if len(cuts) > 2:
            pts += [p + d * ((u + v) / 2) for u, v in zip(cuts, cuts[1:]) if v - u > eps]
    return pts


def _near(a, b, gap):
    """Do the surfaces come within `gap` of each other? (vertex to surface, both ways)"""
    for x, y in ((a, b), (b, a)):
        idx = np.nonzero(((x.co >= y.lo - gap) & (x.co <= y.hi + gap)).all(1))[0]
        for i in idx:
            if y.bvh.find_nearest(x.verts[i], gap)[0] is not None:
                return True
    return False


def _pairs(meshes, margin):
    """Pairs whose boxes come within `margin` (sweep along x)."""
    order = sorted(range(len(meshes)), key=lambda i: meshes[i].lo[0])
    active = []
    for i in order:
        m = meshes[i]
        active = [j for j in active if meshes[j].hi[0] + margin >= m.lo[0]]
        for j in active:
            o = meshes[j]
            if (m.lo[1:] <= o.hi[1:] + margin).all() and (o.lo[1:] <= m.hi[1:] + margin).all():
                yield (j, i) if j < i else (i, j)
        active.append(i)


def _drops(meshes, eps, skin, ground):
    """Vertical free distance under every object: (distance, index of what is below, or -1 for the ground)."""
    verts, tris, owner, n = [], [], [], 0
    for k, m in enumerate(meshes):
        verts += m.verts
        tris.append(m.tris + n)
        owner.append(np.full(len(m.tris), k))
        n += len(m.verts)
    bvh = BVHTree.FromPolygons(verts, np.concatenate(tris).tolist(), all_triangles=True, epsilon=0.0)
    owner = np.concatenate(owner)
    best = [(max(0.0, float(m.lo[2]) - ground), -1) for m in meshes]
    for k, m in enumerate(meshes):
        for p in m.verts:
            for d, sign in ((DOWN, 1), (UP, -1)):
                gone = -skin                                       # start just inside, so flush surfaces are seen
                for _ in range(6):
                    loc, normal, face, dist = bvh.ray_cast(p + d * gone, d)
                    if loc is None:
                        break
                    gone += dist
                    other = int(owner[face])
                    # flush with the vertex: its own face, or the back of a neighbour's
                    if gone <= skin and (other == k or normal.dot(d) > 0):
                        gone += eps
                        continue
                    if other != k:
                        upper, lower = (k, other) if sign > 0 else (other, k)
                        if max(gone, 0.0) < best[upper][0]:
                            best[upper] = (max(gone, 0.0), lower)
                    break
    return best


def _match(name, patterns):
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def measure(args):
    sc = bpy.context.scene
    unit = float(sc.unit_settings.scale_length or 1.0) if sc.unit_settings.system != "NONE" else 1.0
    val = {k: float(args.get(k, d)) / unit for k, d in
           (("touch", 0.001), ("warn_depth", 0.003), ("fail_depth", 0.015), ("gap", 0.005))}
    if not 0 <= val["touch"] <= val["warn_depth"] <= val["fail_depth"] or val["gap"] <= 0:
        raise ValueError("need 0 <= touch <= warn_depth <= fail_depth and gap > 0")
    for key in ("objects", "exclude", "anchors"):
        if isinstance(args.get(key), str):
            raise ValueError(f"`{key}` is a list of names or patterns")
    allow = [tuple(p) for p in args.get("allow") or []]
    if any(len(p) != 2 or not all(isinstance(q, str) for q in p) for p in allow):
        raise ValueError('`allow` is a list of pairs: [["SM_A*", "SM_B"]]')
    wanted, exclude, anchors = args.get("objects"), args.get("exclude") or [], args.get("anchors") or []

    if bpy.context.object and bpy.context.object.mode == "EDIT":
        bpy.context.object.update_from_editmode()
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    notes, meshes = [], []
    pool = [o for o in bpy.context.view_layer.objects if o.type == "MESH" and o.visible_get()]
    if wanted:
        for p in wanted:
            if not any(fnmatch.fnmatchcase(o.name, p) for o in pool):
                notes.append(f"no visible mesh matches {p!r}")
    for o in pool:
        if (wanted and not _match(o.name, wanted)) or _match(o.name, exclude):
            continue
        m = Mesh(o, dg, bool(args.get("evaluated", True)))
        if len(m.tris):
            meshes.append(m)
    if not meshes:
        raise ValueError("no visible mesh object to test")
    if any(i.is_instance for i in dg.object_instances):
        notes.append("instances (collection or geometry nodes) are not tested: realize them first")

    ground = float(args["ground_z"]) / unit if args.get("ground_z") is not None else float(min(m.lo[2] for m in meshes))
    size = float(max((m.hi - m.lo).max() for m in meshes))
    eps = max(1e-6, size * 1e-7)
    n = len(meshes)
    link = [set() for _ in range(n)]
    thinned, hits, crossings, allowed, sunk = set(), [], [], 0, {}
    for i, j in _pairs(meshes, val["gap"]):
        a, b = meshes[i], meshes[j]
        ov = a.bvh.overlap(b.bvh)
        depth, kind = 0.0, "cut"
        if ov:
            pa = _candidates(a, b, {p[0] for p in ov}, eps, thinned)
            pb = _candidates(b, a, {p[1] for p in ov}, eps, thinned)
            least = val["touch"] / 2
            depth = max(_depth(pa, b, least, thinned, a.name), _depth(pb, a, least, thinned, b.name))
            if (a.sheet and b.solid) or (b.sheet and a.solid):
                through = _through(b, a, thinned) if a.sheet else _through(a, b, thinned)
                depth, kind = max(depth, through), "sheet"
            if depth <= val["touch"] and a.solid is not a.bvh and b.solid is not b.bvh:
                crossings.append({"a": a.name, "b": b.name, "faces": len(ov)})
            if any(b.up[p[1]] for p in ov):                        # sunk into a face that looks up: carried by it
                sunk.setdefault(i, j)
            if any(a.up[p[0]] for p in ov):
                sunk.setdefault(j, i)
        else:
            for x, y in ((a, b), (b, a)):                          # one object swallowed by the other
                if y.solid and (x.lo >= y.lo).all() and (x.hi <= y.hi).all() and y.inside(x.co[:1])[0]:
                    pts = [x.verts[k] for k in _thin(np.arange(len(x.verts)), thinned, x.name)]
                    depth, kind = _depth(pts, y, 0.0, thinned, x.name), "inside"
        if ov or depth or _near(a, b, val["gap"]):
            link[i].add(j)
            link[j].add(i)
        if depth > val["touch"]:
            ok = any((fnmatch.fnmatchcase(a.name, p) and fnmatch.fnmatchcase(b.name, q))
                     or (fnmatch.fnmatchcase(a.name, q) and fnmatch.fnmatchcase(b.name, p)) for p, q in allow)
            allowed += ok
            grade = ("INFO" if ok else "FAIL" if depth > val["fail_depth"]
                     else "WARN" if depth > val["warn_depth"] else "PASS")
            hits.append({"a": a.name, "b": b.name, "depth": round(depth * unit, 4), "faces": len(ov), "kind": kind,
                         "grade": grade})
    hits.sort(key=lambda h: (h["grade"] == "INFO", -h["depth"]))

    # chains of contact that reach the ground or an anchor
    held = [k for k, m in enumerate(meshes) if m.lo[2] <= ground + val["gap"] or _match(m.name, anchors)]
    seen, stack = set(held), list(held)
    while stack:
        for j in link[stack.pop()]:
            if j not in seen:
                seen.add(j)
                stack.append(j)
    drops = _drops(meshes, eps, max(eps * 4, val["touch"]), ground)
    for k, j in sunk.items():
        drops[k] = (0.0, j)

    def below(k):
        return "ground" if drops[k][1] < 0 else meshes[drops[k][1]].name

    floating, done = [], set()
    for k in range(n):
        if k in seen or k in done:
            continue
        group, stack = {k}, [k]
        while stack:
            for j in link[stack.pop()]:
                if j not in group:
                    group.add(j)
                    stack.append(j)
        done |= group
        outside = [g for g in group if drops[g][1] not in group] or list(group)
        low = min(outside, key=lambda g: drops[g][0])
        floating.append({"objects": sorted(meshes[g].name for g in group),
                         "gap_below": round(drops[low][0] * unit, 4), "below": below(low)})
    floating.sort(key=lambda f: -f["gap_below"])
    unsupported = [{"object": meshes[k].name, "drop": round(drops[k][0] * unit, 4), "below": below(k),
                    "touches": sorted(meshes[j].name for j in link[k])[:6]}
                   for k in sorted(seen) if drops[k][0] > val["gap"] and not _match(meshes[k].name, anchors)
                   and not any(h["grade"] != "INFO" and meshes[k].name in (h["a"], h["b"]) and h["kind"] == "inside" for h in hits)]
    unsupported.sort(key=lambda u: u["drop"])

    if thinned:
        notes.append("dense meshes were sampled, depth may be slightly low: " + ", ".join(sorted(thinned)[:8]))
    fails = sum(h["grade"] == "FAIL" for h in hits)
    warns = sum(h["grade"] == "WARN" for h in hits)
    return {"overall": "FAIL" if fails or floating else "WARN" if warns else "PASS",
            "counts": {"objects": n, "tris": int(sum(len(m.tris) for m in meshes)), "intersections_fail": fails,
                       "intersections_warn": warns, "intersections_allowed": allowed, "crossings": len(crossings),
                       "floating_groups": len(floating), "unsupported": len(unsupported)},
            "limits": {k: round(v * unit, 5) for k, v in val.items()}, "ground_z": round(ground * unit, 4),
            "intersections": hits,
            "crossings": sorted(crossings, key=lambda c: -c["faces"]), "floating": floating, "unsupported": unsupported, "notes": notes}


def run(args: dict) -> dict:
    try:
        rep = measure(args)
        limit = int(args.get("max_items", 60))
    except (ValueError, TypeError) as exc:
        return C.result_error(str(exc))
    if args.get("project_dir"):
        rep["written"] = C.write_json(os.path.join(args["project_dir"], "reports", "scene-contacts.json"), rep)
    for key in ("intersections", "crossings", "floating", "unsupported"):
        if len(rep[key]) > limit:
            rep["notes"].append(f"{key}: showing {limit} of {len(rep[key])}")
            rep[key] = rep[key][:limit]
    return C.result_ok(**rep)
