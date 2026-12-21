"""Measure a box-shaped object in ONE perspective photo, from marked edges and one real dimension.

The agent looks at the photo and marks straight edges; the script snaps them to the picture, solves the camera and the
size of the box together, and reports each size with its uncertainty. Works for furniture, appliances, cabinets,
buildings, packaging. Not for organic shapes. Guide: .claude/skills/references/parts-list.md → "One perspective photo".

The box: X = width, Y = depth, Z = height. Origin = middle of the base, front face = -Y, up = +Z.
Pixels: x to the right, y down, from the top-left corner of the picture.

args:
    image         (str, required)
    known         (dict, required)  one real size in cm: {"height": 84} | {"width": 60} | {"depth": 53}
    edges         (list, required)  at least 2 along X, 2 along Y and 1 along Z:
                    {"axis": "x", "px": [x0, y0, x1, y1], "y": "front", "z": "bottom"}
                  The two other coordinates say where the edge lies: x = "left" | "right", y = "front" | "back",
                  z = "bottom" | "top", or a number in cm, or null when its position is unknown (a seam, a drawer
                  gap): such an edge still helps with the direction.
                  "left" / "right" as seen when standing in front of the object.
    points        (list, optional)  {"name", "px": [x, y], "plane": "front"}: position on a face, in cm
    circles       (list, optional)  {"name", "px": [[x, y], ...] (5 or more), "plane": "front", "offset": cm in front of
                  the face, default 0}: centre and radius
                  plane: front | back | left | right | top | bottom
    refine        (bool, True)      snap marked edges to the strongest edge in the picture
    search_px     (float, 5)        how far to look for it
    pick_error_px (float, optional) how exact the marked edges are, sets the reported uncertainty. Default: 0.4 % of the
                  object's size in the picture, at least 1 px (real corners are rounded, panels overhang). Raised
                  automatically when the edges do not fit a box that well
    project_dir   (str, optional)   writes reports/photo-measure.json, reports/img/photo-measure.png, working/camera.json

returns {"ok", "size_cm": {"width": {"value", "plus_minus"}, ...}, "reliable", "camera", "points", "circles", "edges",
"notes"}. camera feeds reference_compare.py. reliable is false when a size is uncertain by more than 5 %.
"""
import importlib.util
import math
import os
import sys

import bpy
import numpy as np


def _load(name):
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
    path = os.path.join(here, f"{name}.py")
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
I = _load("image_tools")
AX = {"x": 0, "y": 1, "z": 2}
SIDES = {"x": {"left": -.5, "right": .5}, "y": {"front": -.5, "back": .5}, "z": {"bottom": 0., "top": 1.}}
PLANES = {"front": ("y", "front", -1), "back": ("y", "back", 1), "left": ("x", "left", -1), "right": ("x", "right", 1),
          "top": ("z", "top", 1), "bottom": ("z", "bottom", -1)}
NAMES = ("width", "depth", "height")
SAMPLES = 9


# ------------------------------------------------------------------------------------------------ camera model
def rotation(r):
    """World → camera (x right, y down, z forward) from yaw, pitch, roll."""
    cy, sy, cp, sp, cr, sr = (f(a) for a in r for f in (math.cos, math.sin))
    base = np.array([[cy, sy, 0], [0, 0, -1], [-sy, cy, 0]])        # yaw 0 looks along +Y, at the front
    pitch = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])        # positive looks down
    roll = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    return roll @ pitch @ base


class Model:
    """Parameters: log f, yaw, pitch, roll, camera position (3, in units of the known size), 2 log sizes, principal
    point shift (2), one coordinate per unknown edge position."""

    def __init__(self, shape, edges, known):
        self.h, self.w = shape
        self.long = max(shape)
        self.edges = edges
        self.kname, self.kval = known
        self.k = NAMES.index(self.kname)
        self.free = [i for i in range(3) if i != self.k]
        self.unknown = [(n, a) for n, e in enumerate(edges) for a in AX if a != e["axis"] and e.get(a) is None]

    def sizes(self, p):
        s = np.ones(3)
        s[self.free] = np.exp(p[7:9])
        return s

    def split(self, p):
        return math.exp(p[0]) * self.long, rotation(p[1:4]), p[4:7], self.sizes(p), np.array([self.w, self.h]) / 2 + p[9:11] * self.long

    def project(self, p, X):
        f, R, c, _, pp = self.split(p)
        q = (X - c) @ R.T
        z = np.where(np.abs(q[:, 2:]) < 1e-6, 1e-6, q[:, 2:])
        return q[:, :2] / z * f + pp, q[:, 2]

    def residuals(self, p, obs, sigma):
        """Distance of the marked edges from the projected ones, in units of sigma, plus weak priors."""
        s, out = self.sizes(p), []
        extra = dict(zip(self.unknown, p[11:]))
        A, B = [], []
        for n, e in enumerate(self.edges):
            a = np.zeros(3)
            for ax, i in AX.items():
                if ax != e["axis"]:
                    v = e.get(ax)
                    a[i] = extra[(n, ax)] if v is None else SIDES[ax][v] * s[i] if isinstance(v, str) else v / self.kval
            b = a.copy()
            i = AX[e["axis"]]
            lo, hi = (0, 1) if i == 2 else (-.5, .5)
            a[i], b[i] = lo * s[i], hi * s[i]
            A.append(a); B.append(b)
        pa, za = self.project(p, np.array(A))
        pb, zb = self.project(p, np.array(B))
        d = pb - pa
        nrm = np.stack([-d[:, 1], d[:, 0]], 1) / np.maximum(np.linalg.norm(d, axis=1), 1e-9)[:, None]
        r = ((obs - pa[:, None]) * nrm[:, None]).sum(2) / sigma / math.sqrt(obs.shape[1] / 2)
        bad = (za < .05) | (zb < .05)
        r[bad] = 1e3 * (1 + np.maximum(0, .05 - np.minimum(za, zb))[bad, None])
        prior = [p[9] / .02, p[10] / .02, (p[0] - math.log(1.3)) / 1.0, p[3] / .10]
        return np.concatenate([r.ravel(), prior, p[11:] / 5.0, (p[7:9]) / 1.5])

    def solve(self, p, obs, sigma, steps=60):
        lam, r = 1e-2, self.residuals(p, obs, sigma)
        cost = r @ r
        for _ in range(steps):
            J = np.empty((len(r), len(p)))
            for i in range(len(p)):
                q = p.copy(); q[i] += 1e-6
                J[:, i] = (self.residuals(q, obs, sigma) - r) / 1e-6
            H, g = J.T @ J, J.T @ r
            for _ in range(8):
                try:
                    q = p - np.linalg.solve(H + lam * np.diag(np.diag(H) + 1e-9), g)
                except np.linalg.LinAlgError:
                    lam *= 10
                    continue
                rq = self.residuals(q, obs, sigma)
                if np.isfinite(rq).all() and rq @ rq < cost:
                    gain, p, r, cost, lam = cost - rq @ rq, q, rq, rq @ rq, max(lam / 5, 1e-9)
                    break
                lam *= 5
            else:
                break
            if gain < 1e-9 * (1 + cost):
                break
        return p, cost

    def start(self, obs, sigma):
        """Best of several starting views."""
        best = None
        for f in (1.0, 2.6):
            for yaw in (-60, -30, 0, 30, 60):
                for pitch in (0, 25, 50):
                    R = rotation(np.radians([yaw, pitch, 0]))
                    dist = 2.2 * f
                    c = np.array([0, 0, .5]) - R[2] * dist
                    p = np.concatenate([[math.log(f)], np.radians([yaw, pitch, 0]), c, [0, 0], [0, 0], np.zeros(len(self.unknown))])
                    p[11:] = [.5 if a == "z" else 0. for _, a in self.unknown]
                    q, cost = self.solve(p, obs, sigma, 25)
                    if best is None or cost < best[1]:
                        best = (q, cost)
        return self.solve(best[0], obs, sigma, 100)


# ------------------------------------------------------------------------------------------------ picture edges
def bilinear(g, x, y):
    h, w = g.shape
    x, y = np.clip(x - .5, 0, w - 1.001), np.clip(y - .5, 0, h - 1.001)
    i, j = x.astype(int), y.astype(int)
    u, v = x - i, y - j
    return g[j, i] * (1 - u) * (1 - v) + g[j, i + 1] * u * (1 - v) + g[j + 1, i] * (1 - u) * v + g[j + 1, i + 1] * u * v


def snap(g, px, reach):
    """Fit the marked segment to the strongest gradient beside it → (segment, share of samples used, rms)."""
    a, b = np.array(px[:2], float), np.array(px[2:], float)
    L = np.linalg.norm(b - a)
    d = (b - a) / L
    n = np.array([-d[1], d[0]])
    t = np.linspace(.04, .96, int(np.clip(L / 3, 12, 120))) * L
    o = np.arange(-reach - 1, reach + 1.01, .5)
    P = a + t[:, None, None] * d + o[None, :, None] * n
    v = bilinear(g, P[..., 0], P[..., 1])
    grad = np.abs(v[:, 2:] - v[:, :-2])
    k = (grad * np.exp(-.5 * (o[1:-1] / (.6 * reach)) ** 2)).argmax(1)      # prefer the edge nearest to the mark
    peak = grad[np.arange(len(t)), k]
    ok = (peak > max(.012, .35 * np.median(peak))) & (k > 0) & (k < grad.shape[1] - 1)
    if ok.sum() < 6:
        return px, 0.0, None
    kk = k[ok]
    w = np.stack([grad[ok, kk + j] for j in (-1, 0, 1)], 1)
    s, y = t[ok], (w * np.stack([o[1:-1][kk + j] for j in (-1, 0, 1)], 1)).sum(1) / w.sum(1)
    use = np.ones(len(s), bool)
    c = np.polyfit(s, y, 1)
    for _ in range(6):
        e = np.abs(y - np.polyval(c, s))
        use = e <= max(.5, 2.5 * np.median(e[use]))
        if use.sum() < 6:
            return px, 0.0, None
        c = np.polyfit(s[use], y[use], 1)
    ends = [a + q * d + np.polyval(c, q) * n for q in (0, L)]
    rms = float(np.sqrt(np.mean((y[use] - np.polyval(c, s[use])) ** 2)))
    return [*ends[0], *ends[1]], float(use.sum() / len(t)), rms


def on_plane(model, p, px, plane, offset=0.0):
    """Pixel positions → coordinates on a face, model units."""
    f, R, c, s, pp = model.split(p)
    ax, side, sign = PLANES[plane]
    i = AX[ax]
    d = np.column_stack([(np.asarray(px, float) - pp) / f, np.ones(len(px))]) @ R
    level = SIDES[ax][side] * s[i] + sign * offset
    return c + d * ((level - c[i]) / d[:, i])[:, None]


def fit_circle(X, plane):
    keep = [i for i in range(3) if i != AX[PLANES[plane][0]]]
    q = X[:, keep]
    m = q.mean(0)
    sol = np.linalg.lstsq(np.c_[2 * (q - m), np.ones(len(q))], ((q - m) ** 2).sum(1), rcond=None)[0]
    r = math.sqrt(max(sol[2] + sol[0] ** 2 + sol[1] ** 2, 0))
    ctr = X.mean(0).copy()
    ctr[keep] = m + sol[:2]
    return ctr, r, float(np.sqrt(np.mean((np.linalg.norm(q - ctr[keep], axis=1) - r) ** 2)))


def camera_dict(model, p, unit):
    """Camera in Blender terms (metres) — see reference_compare.py apply_camera()."""
    f, R, c, _, pp = model.split(p)
    return {"width": model.w, "height": model.h, "focal_px": round(f, 3), "principal_px": [round(float(v), 3) for v in pp],
            "location_m": [round(float(v) * unit / 100, 6) for v in c],
            "world_to_camera": [[round(float(v), 9) for v in row] for row in R]}


def _check(args):
    known = args.get("known") or {}
    if len(known) != 1 or next(iter(known)) not in NAMES or not isinstance(next(iter(known.values())), (int, float)) \
            or next(iter(known.values())) <= 0:
        return 'known: give exactly one real size, e.g. {"height": 84}'
    edges = args.get("edges") or []
    for n, e in enumerate(edges):
        if e.get("axis") not in AX or len(e.get("px") or []) != 4:
            return f'edges[{n}]: needs "axis" (x, y or z) and "px": [x0, y0, x1, y1]'
        if math.dist(e["px"][:2], e["px"][2:]) < 10:
            return f"edges[{n}]: shorter than 10 px"
        for a in AX:
            v = e.get(a)
            if a != e["axis"] and isinstance(v, str) and v not in SIDES[a]:
                return f"edges[{n}]: {a} must be one of {', '.join(SIDES[a])}, a number or null"
    count = {a: sum(e["axis"] == a for e in edges) for a in AX}
    if count["x"] < 2 or count["y"] < 2 or count["z"] < 1:
        return f"edges: at least 2 along x, 2 along y and 1 along z are needed, got {count}"
    placed = {a: {e.get(a) for e in edges if e["axis"] != a and e.get(a) is not None} for a in AX}
    for a, name in zip(AX, NAMES):
        if len(placed[a]) < 2:
            return f"edges: the {name} cannot be measured, no edges lie at two different known {a} positions ({', '.join(SIDES[a])})"
    for kind in ("points", "circles"):
        for q in args.get(kind) or []:
            if q.get("plane") not in PLANES:
                return f"{kind}: {q.get('name')}: plane must be one of {', '.join(PLANES)}"
            if kind == "circles" and len(q["px"]) < 5:
                return f"circles: {q.get('name')}: mark at least 5 points"
    return None


def run(args: dict) -> dict:
    err = _check(args)
    if err:
        return C.result_error(err)
    if not os.path.exists(os.path.expanduser(args.get("image", ""))):
        return C.result_error(f"image not found: {args.get('image')}")
    try:
        pic = I.load(args["image"])
    except (ValueError, RuntimeError) as exc:
        return C.result_error(str(exc))
    kname, kval = next(iter(args["known"].items()))
    notes, edges, report = [], [dict(e) for e in args["edges"]], []
    gray = pic[..., :3] @ np.array([.299, .587, .114], dtype=np.float32)
    gray = (gray + np.roll(gray, 1, 0) + np.roll(gray, -1, 0) + np.roll(gray, 1, 1) + np.roll(gray, -1, 1)) / 5
    for n, e in enumerate(edges):
        row = {"axis": e["axis"], **{a: e.get(a) for a in AX if a != e["axis"]}, "snapped": 0.0}
        if args.get("refine", True):
            found, share, rms = snap(gray, e["px"], float(args.get("search_px", 5)))
            row["snapped"] = round(share, 2)
            if share < .3:
                notes.append(f"edges[{n}]: no clear edge near the mark, used as marked")
            else:
                e["px"], row["rms_px"] = found, round(rms, 2)
        row["px"] = [round(float(v), 2) for v in e["px"]]
        report.append(row)

    m = Model(gray.shape, edges, (kname, kval))
    t = np.linspace(0, 1, SAMPLES)[:, None]
    line = lambda E: np.array([np.array(q[:2]) + (np.array(q[2:]) - np.array(q[:2])) * t for q in E])
    obs = line([e["px"] for e in edges])
    extent = float(np.linalg.norm(obs.reshape(-1, 2).max(0) - obs.reshape(-1, 2).min(0)))
    sigma = float(args.get("pick_error_px") or max(1.0, .004 * extent))
    p, _ = m.start(obs, sigma)
    fit = m.residuals(p, obs, sigma)[:obs.shape[0] * SAMPLES]
    # two values describe one line; the unknowns are sizes, camera and free edge positions
    sigma *= max(1.0, math.sqrt(float(fit @ fit) / max(2 * len(edges) - 9 - len(m.unknown), 1)))
    misfit = np.abs(m.residuals(p, obs, sigma)[:len(edges) * SAMPLES].reshape(len(edges), -1)).max(1) * sigma * math.sqrt(SAMPLES / 2)
    for row, v in zip(report, misfit):
        row["misfit_px"] = round(float(v), 2)
    for n in np.nonzero(misfit > max(4, 4 * sigma))[0]:
        notes.append(f"edges[{n}] does not fit a box ({misfit[n]:.1f} px off): wrong mark, wrong side, or the edge is not on the box")

    # uncertainty: move the marks and solve again
    rng, runs, features = np.random.default_rng(0), [], []
    pts, circles = args.get("points") or [], args.get("circles") or []

    def measure(q, jitter=0.0):
        out = [on_plane(m, q, [np.array(k["px"]) + rng.normal(0, 1, 2) * jitter], k["plane"], k.get("offset", 0) / kval)[0] for k in pts]
        for k in circles:
            X = on_plane(m, q, np.array(k["px"], float) + rng.normal(0, 1, (len(k["px"]), 2)) * jitter, k["plane"], k.get("offset", 0) / kval)
            ctr, r, e = fit_circle(X, k["plane"])
            out += [ctr, np.array([r, e, 0])]
        return np.array(out).reshape(-1, 3) * kval
    for _ in range(40):
        o = line([np.array(e["px"]) + rng.normal(0, sigma, 4) for e in edges])
        q0 = p.copy(); q0[9:11] += rng.normal(0, .01, 2)
        q, _ = m.solve(q0, o, sigma, 25)
        runs.append(m.sizes(q) * kval)
        features.append(measure(q, sigma))
    runs = np.array(runs)
    spread = (np.percentile(runs, 84, 0) - np.percentile(runs, 16, 0)) / 2
    size = m.sizes(p) * kval
    rel = spread / size
    sizes = {n: {"value": round(float(size[i]), 2), "plus_minus": round(float(spread[i]), 2)} for i, n in enumerate(NAMES)}
    sizes[kname]["given"] = True
    reliable = bool((rel <= .05).all() and (misfit <= max(4, 4 * sigma)).all())
    for i in np.nonzero(rel > .05)[0]:
        notes.append(f"{NAMES[i]} is uncertain by {rel[i]:.0%}: treat it as unknown and ask (nearly frontal view, short or few edges)")

    X, S = measure(p), np.std(np.array(features), 0)
    r2 = lambda v: [round(float(x), 2) for x in v]
    out_p = [{"name": k.get("name"), "plane": k["plane"], "position_cm": r2(X[i]), "plus_minus": r2(S[i])} for i, k in enumerate(pts)]
    out_c = [{"name": k.get("name"), "plane": k["plane"], "center_cm": r2(X[i]), "plus_minus": r2(S[i]), "radius_cm": round(float(X[i + 1][0]), 2),
              "radius_plus_minus": round(float(S[i + 1][0]), 2), "off_circle_cm": round(float(X[i + 1][1]), 2)}
             for i, k in zip(range(len(pts), len(pts) + 2 * len(circles), 2), circles)]
    cam = camera_dict(m, p, kval)
    out = dict(size_cm=sizes, reliable=reliable, edge_error_px=round(sigma, 2), camera=cam, points=out_p, circles=out_c, edges=report, notes=notes)
    if args.get("project_dir"):
        proj = args["project_dir"]
        s = size / kval
        box = [np.array([x, y, z]) * s for x in (-.5, .5) for y in (-.5, .5) for z in (0, 1)]
        px, _ = m.project(p, np.array(box))
        view = pic[..., :3] * .6 + .4 * pic[..., :3].mean()
        for i in range(8):
            for b in (1, 2, 4):
                if not i & b:
                    I.draw_line(view, px[i], px[i | b], (1, .5, 0), 2)
        for e in edges:
            I.draw_line(view, e["px"][:2], e["px"][2:], (0, .8, 1), 1)
        out["written"] = [I.save(os.path.join(proj, "reports", "img", "photo-measure.png"), view),
                          C.write_json(os.path.join(proj, "working", "camera.json"), cam),
                          C.write_json(os.path.join(proj, "reports", "photo-measure.json"), {**out, "image": args["image"], "known": args["known"]})]
    return C.result_ok(**out)
