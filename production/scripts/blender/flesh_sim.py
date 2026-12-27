"""Skin made from the motion: the body is a solid lump of flesh that the bones pull along, frame by frame.

For projects with `motion_first: true` (guide: .claude/skills/blender-director/references/motion-first.md). The clips are
finished and approved first; then this bends the body along with them and stores the result in the file as ordinary shape
keys on top of the ordinary bone weights, so it plays in Blender, glTF and engines without any simulation.

  1. mode "simulate"  every frame of every clip: grid of cells inside the body, tied to the bones, every cell keeps its
                      form and volume as well as it can; then the skin gets the curvature of the rest shape back, and
                      dents sharper than `dent_radius` are filled. One file per frame, so it can be stopped and resumed.
  2. mode "fit"       all frames → `shapes` common shape keys (SKIN_000 ...) + their values, keyed in each clip.
  3. then deform_check.py on every clip: this script does not judge its own result.

"fit" refuses when a frame is missing, when a clip was changed after it was simulated, and when the file holds a clip of
this rig that is not in the list. A clip that was left out keeps the plain skin of the weights and folds: that is how a
user found creases in twelve face clips after eight body clips had been checked and passed.

args:
    mode         (str)          "simulate" | "fit"
    rig          (str)          default: working/motion-limits.json
    skins        (list[dict])   [{"mesh", "ignore_group"}], all meshes of one skin together; default: working/motion-limits.json.
                                Points of ignore_group (lids, lips, inside of the mouth) stay with their weights and own shapes
    clips        (list[str])    default: the clips of working/motion-limits.json
    leave_out    (list[dict])   [{"name", "reason"}]: clips of this rig that need no skin of their own
    project_dir  (str)          frames go to working/flesh/, the report of "fit" to reports/flesh-fit.json
    cell         (float)        cell size in metres; default: size / 70
    stiff        (list[str])    bones that carry a part which keeps its form (head, paws, hooves)
    iterations   (int, 30)
    volume       (float, 1.5)   how hard the volume is kept
    curvature    (float, .06)   how closely the skin follows the flesh; smaller = smoother
    dent_radius  (float)        metres, default size / 150; dents rounder than this stay, 0 = do not fill
    floor        (float)        height of the ground, or null
    part         ([i, n])       simulate only every nth frame starting at i: for several processes
    shapes       (int, 60)      number of shape keys
    smooth       (float, .4)    blur over time in frames, against single-frame pops

Needs scipy, which Blender does not bring along. Run it in a Python with `pip install bpy scipy`, away from the user's open
Blender (5 to 20 s per frame, so a long job):

    python3 production/scripts/blender/flesh_sim.py model.blend args.json      # "fit" saves to args.out

Limits: parts that touch each other (paw on belly) are not kept apart; deform_check reports it. The shapes fit these clips
only. Another pose, or two clips mixed, has to be simulated and checked as a clip of its own.
"""
import glob
import hashlib
import importlib.util
import json
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

try:
    import scipy.sparse as sp
    import scipy.sparse.linalg as sl
    from scipy.ndimage import gaussian_filter1d
except ImportError:
    sp = None


def _load(name):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


M = _load("skin_metrics")
C = M.C
PREFIX = "SKIN_"


# ---------------------------------------------------------------- the rig and its clips
def action_of(name):
    return bpy.data.actions.get(name) or bpy.data.actions.get("AN_" + name)


def moves(act, rig):
    """The action keys bones of this rig."""
    return any(fc.data_path.startswith("pose.bones[") and fc.data_path.split('"')[1] in rig.pose.bones for fc in C.action_fcurves(act))


def bone_matrices(rig, meshes, act, bones):
    """(first frame, matrices (frames, bones, 3, 4) that take a rest point to its place, all in world space)"""
    sc = bpy.context.scene
    for b in rig.pose.bones:
        b.matrix_basis.identity()
    M.assign_action(rig, meshes, act)
    f0, f1 = (int(round(x)) for x in act.frame_range)
    out = []
    for f in range(f0, f1 + 1):
        sc.frame_set(f)
        w = rig.matrix_world
        out.append([np.array(w @ rig.pose.bones[b].matrix @ rig.data.bones[b].matrix_local.inverted() @ w.inverted())[:3] for b in bones])
    return f0, np.array(out)


def digest(*arrays):
    h = hashlib.sha256()
    for a in arrays:
        h.update(np.round(np.asarray(a, float), 5).astype(np.float32).tobytes())
    return h.hexdigest()[:16]


class Body:
    """Rest shape of all skin meshes as one: points that lie on each other at a seam are one point (`weld`)."""

    def __init__(self, rig, skins):
        self.rig, self.meshes = rig, [bpy.data.objects[s["mesh"]] for s in skins]
        for ob in self.meshes:
            if any(m.type == "ARMATURE" and m.use_deform_preserve_volume for m in ob.modifiers):
                raise ValueError(f"{ob.name}: switch off Preserve Volume of the armature modifier; glTF and engines do not have it")
        skin = M.Skin(rig, [{"mesh": k["mesh"]} for k in skins])          # also refuses modifiers that change the point count
        _, first, self.weld = np.unique(skin.weld, return_index=True, return_inverse=True)
        self.weld = self.weld.ravel()
        self.V = skin.rest[first]
        t = self.weld[skin.T]
        self.T = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 2] != t[:, 0])]
        self.size, self.n = skin.size, len(self.V)
        self.bones = [b.name for b in rig.data.bones if b.use_deform]
        ix = {b: i for i, b in enumerate(self.bones)}
        W = []
        for ob in self.meshes:
            names = {g.index: ix.get(g.name) for g in ob.vertex_groups}
            w = np.zeros((len(ob.data.vertices), len(self.bones)))
            for v in ob.data.vertices:
                for g in v.groups:
                    if names.get(g.group) is not None:
                        w[v.index, names[g.group]] = g.weight
            W.append(w)
        W = np.concatenate(W)
        s = W.sum(1)
        if (s < 1e-6).any():
            raise ValueError(f"{int((s < 1e-6).sum())} points have no bone weight")
        self.W = (W / s[:, None])[first]                                   # one per welded point
        keep = []
        for k, ob in zip(skins, self.meshes):
            g = ob.vertex_groups.get(k.get("ignore_group") or "")
            keep.append(np.array([g is not None and any(e.group == g.index and e.weight > 0 for e in v.groups) for v in ob.data.vertices]))
        self.keep = np.bincount(self.weld, np.concatenate(keep), self.n) > 0
        seg = [(rig.matrix_world @ rig.data.bones[b].head_local, rig.matrix_world @ rig.data.bones[b].tail_local) for b in self.bones]
        self.seg = np.array([[list(a), list(b)] for a, b in seg])


# ---------------------------------------------------------------- the surface
class Surface:
    """Smoothing with the curvature of the rest shape, and dents."""

    def __init__(self, V, T, follow, keep=None):
        self.V0, self.T, self.n = V, T, len(V)
        i, j, k = T.T
        rows, cols, vals = [], [], []
        for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):                  # cotangent of the angle at c, for the edge a-b
            u, v = V[a] - V[c], V[b] - V[c]
            cot = (u * v).sum(1) / np.maximum(np.linalg.norm(np.cross(u, v), axis=1), 1e-20)
            cot = np.clip(cot, .02, 20) / 2
            rows += [a, b]
            cols += [b, a]
            vals += [cot, cot]
        A = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(self.n, self.n))
        self.P = sp.diags(1 / np.maximum(np.asarray(A.sum(1)).ravel(), 1e-12)) @ A          # mean of the neighbours
        L = (sp.identity(self.n) - self.P).tocsr()
        self.delta, self.LT = L @ V, L.T.tocsr()
        self.keep = np.zeros(self.n, bool) if keep is None else keep
        self.follow = np.where(self.keep, 1e4, follow)
        self.lu = sl.splu((self.LT @ L + sp.diags(self.follow)).tocsc())
        e = A.tocoo()
        o = np.lexsort((e.col, e.row))
        self.ea, self.eb = e.row[o], e.col[o]
        self.start = np.r_[0, np.nonzero(np.diff(self.ea))[0] + 1]
        self.has = np.unique(self.ea)
        self.dent0 = self.dent(V)

    def smooth(self, V, R):
        """R: rotation of every point against rest"""
        return self.lu.solve(self.follow[:, None] * V + self.LT @ np.einsum("nij,nj->ni", R, self.delta))

    def normals(self, V):
        c = np.cross(V[self.T[:, 1]] - V[self.T[:, 0]], V[self.T[:, 2]] - V[self.T[:, 0]])
        t = self.T.T.ravel()
        o = np.stack([np.bincount(t, np.tile(c[:, k], 3), self.n) for k in range(3)], 1)
        return o / np.maximum(np.linalg.norm(o, axis=1), 1e-20)[:, None]

    def dent(self, V, N=None):
        """1 / radius of the sharpest dent at every point (0 where the skin bulges)"""
        N = self.normals(V) if N is None else N
        e = V[self.eb] - V[self.ea]
        k = ((N[self.eb] - N[self.ea]) * e).sum(1) / np.maximum((e * e).sum(1), 1e-16)
        out = np.zeros(self.n)
        out[self.has] = -np.minimum(np.minimum.reduceat(k, self.start), 0)
        return out

    def fill(self, V, radius, rounds=200):
        """Lift the bottom of every dent sharper than the radius until it is round; the rest of the skin does not move."""
        limit = np.maximum(self.dent0 + .3 / radius, 2. / 3 / radius)
        V = V.copy()
        for _ in range(rounds):
            N = self.normals(V)
            e = np.clip((self.dent(V, N) - limit) * 2 * radius, 0, 1)
            e[self.keep] = 0
            if e.max() < .02:
                break
            for _ in range(3):
                e = np.maximum(e, .88 * (self.P @ e))
            e[self.keep] = 0
            L = self.P @ V - V
            s = (L * N).sum(1)
            V += ((np.maximum(s, .15 * s))[:, None] * N + .35 * (L - s[:, None] * N)) * np.minimum(1.4 * e, .8)[:, None]
        return V


# ---------------------------------------------------------------- the flesh
class Flesh:
    def __init__(self, body, cell, stiff, volume):
        V, self.h, self.volume, self.body = body.V, cell, volume, body
        tree = BVHTree.FromPolygons(V.tolist(), body.T.tolist())

        def depth(p):
            q, nrm, tri, d = tree.find_nearest(Vector(p))
            return (d if (Vector(p) - q).dot(nrm) < 0 else -d), tri
        lo = V.min(0) - 1.5 * cell
        dim = np.ceil((V.max(0) - lo) / cell + 1.5).astype(int)
        on = np.zeros(dim, bool)
        for t in body.T:                                                   # cells the skin passes through
            q = V[t]
            k = int(np.ceil(2 * max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[0])) / cell)) + 1
            a, b = (x.ravel() for x in np.meshgrid(np.linspace(0, 1, k + 1), np.linspace(0, 1, k + 1)))
            a, b = a[a + b <= 1.0001], b[a + b <= 1.0001]
            p = q[0] + a[:, None] * (q[1] - q[0]) + b[:, None] * (q[2] - q[0])
            on[tuple(np.floor((p - lo) / cell).astype(int).T)] = True
        for i in np.argwhere(~on):                                         # and the ones inside
            on[tuple(i)] = depth(lo + (i + .5) * cell)[0] > 0
        cells = np.argwhere(on)
        corner = np.array([(a, b, c) for a in (0, 1) for b in (0, 1) for c in (0, 1)])
        all_ = (cells[:, None] + corner[None]).reshape(-1, 3)
        nodes, inv = np.unique(all_, axis=0, return_inverse=True)
        self.X, self.CE = lo + nodes * cell, inv.reshape(-1, 8)
        self.nn = len(self.X)
        num = -np.ones(dim, int)
        num[tuple(cells.T)] = np.arange(len(cells))
        at = np.floor((V - lo) / cell).astype(int)
        fr = (V - lo) / cell - at
        w = np.prod(np.where(corner[None] == 1, fr[:, None], 1 - fr[:, None]), 2)
        self.E = sp.csr_matrix((w.ravel(), (np.repeat(np.arange(body.n), 8), self.CE[num[tuple(at.T)]].ravel())), shape=(body.n, self.nn))
        # ties: flesh close to a bone goes with it, but only with bones that also move the skin next to it, and not near a joint
        near = [depth(p) for p in self.X]
        dp = np.array([d for d, _ in near])
        Wn = body.W[body.T[[t for _, t in near]]].mean(1)
        a, b = body.seg[:, 0], body.seg[:, 1]
        ab = b - a
        ln = np.maximum(np.linalg.norm(ab, axis=1), 1e-9)
        t = np.einsum("nbk,bk->nb", self.X[:, None] - a[None], ab) / ln ** 2
        d = np.linalg.norm(self.X[:, None] - a[None] - np.clip(t, 0, 1)[..., None] * ab[None], axis=2)
        d = np.where(Wn > .05, d, 1e9)
        k = d.argmin(1)
        row = np.arange(self.nn)
        dk, tk = d[row, k], np.clip(t[row, k], 0, 1)
        core = np.clip(1.15 - dk / np.maximum(.5 * (dk + np.maximum(dp, 0)), .6 * cell), 0, 1) * np.clip(np.minimum(tk, 1 - tk) / .2, 0, 1)
        self.A, self.N = core * .16, np.zeros((self.nn, len(body.bones)))
        self.N[row, k] = 1
        if stiff:
            missing = [s for s in stiff if s not in body.bones]
            if missing:
                raise ValueError(f"stiff: no deforming bone {', '.join(missing)}")
            ks = [body.bones.index(s) for s in stiff]
            whole = Wn[:, ks].max(1)
            m = whole > .8
            self.N[m] = 0
            self.N[np.nonzero(m)[0], np.array(ks)[Wn[m][:, ks].argmax(1)]] = 1
            self.A[m] = (whole[m] - .8) / .2 * .9
        if not (self.A > 0).any():
            raise ValueError("no flesh is tied to a bone: the cells are too big, or the bones lie outside the body")
        K = np.eye(8) - 1 / 8
        r = np.repeat(self.CE, 8, 1).ravel()
        c = np.tile(self.CE, (1, 8)).ravel()
        L = sp.csr_matrix((np.tile(K.ravel(), len(self.CE)), (r, c)), shape=(self.nn, self.nn))
        self.lu = sl.splu((L * (1 + volume) + sp.diags(self.A * 4 + 1e-5)).tocsc())
        q = np.maximum(sl.splu((L + sp.diags(self.A * 4 + 1e-6)).tocsc()).solve(self.N * (self.A * 4)[:, None]), 0)
        self.S = q / np.maximum(q.sum(1), 1e-12)[:, None]                  # start of the search: weights that spread through the flesh
        Q = self.X[self.CE]
        self.Q = Q - Q.mean(1, keepdims=True)

    def _gradient(self, x):
        p = x[self.CE]
        return np.einsum("cki,ckj->cij", p - p.mean(1, keepdims=True), self.Q) / (8 * (self.h / 2) ** 2)

    def solve(self, B, iterations, floor):
        """B: matrices of the bones"""
        h1 = np.c_[self.X, np.ones(self.nn)]
        x = np.einsum("nb,bij,nj->ni", self.S, B, h1)
        pull = np.einsum("nb,bij,nj->ni", self.N, B, h1) * (self.A * 4)[:, None]
        old, om = x, 1.
        for k in range(iterations):
            U, s, Vt = np.linalg.svd(self._gradient(x))
            f = np.linalg.det(U) * np.linalg.det(Vt)                       # a cell must not turn inside out
            U[:, :, 2] *= f[:, None]
            s[:, 2] *= f
            t = np.clip(s, .4, 2.4)
            want = np.clip(t.prod(1), .85, 1.12)
            for _ in range(4):
                g = np.stack([t[:, 1] * t[:, 2], t[:, 0] * t[:, 2], t[:, 0] * t[:, 1]], 1)
                t = np.maximum(t - ((t.prod(1) - want) / (g ** 2).sum(1))[:, None] * g, .2)
            G = U @ Vt + self.volume * (U * t[:, None, :]) @ Vt
            f = np.einsum("cij,ckj->cki", G, self.Q)
            b = np.stack([np.bincount(self.CE.ravel(), f[:, :, a].ravel(), self.nn) for a in range(3)], 1)
            y = self.lu.solve(b + pull + 1e-5 * x)
            om = 1. if k < 6 else 2 / (2 - .96 ** 2) if k == 6 else 4 / (4 - .96 ** 2 * om)
            old, x = x, om * (y - old) + old if k >= 6 else y
            if floor is not None:
                x[:, 2] = np.maximum(x[:, 2], floor)
        return x

    def rotations(self, x, surf):
        """How far the flesh under every skin point has turned"""
        F = self._gradient(x).reshape(-1, 9)
        node = np.stack([np.bincount(self.CE.ravel(), np.repeat(F[:, a], 8), self.nn) for a in range(9)], 1)
        f = self.E @ node
        for _ in range(4):
            f = .5 * f + .5 * (surf.P @ f)
        U, _, Vt = np.linalg.svd(f.reshape(-1, 3, 3))
        U[:, :, 2] *= (np.linalg.det(U) * np.linalg.det(Vt))[:, None]
        return U @ Vt


# ---------------------------------------------------------------- modes
def frame_file(folder, clip, f):
    return os.path.join(folder, clip, f"{f:04d}.npy")


def simulate(a, body, clips, folder):
    cell = float(a.get("cell") or body.size / 70)
    settings = {"cell": round(cell, 6), "stiff": sorted(a.get("stiff") or []), "iterations": int(a.get("iterations", 30)), "volume": float(a.get("volume", 1.5)),
                "curvature": float(a.get("curvature", .06)), "dent_radius": float(body.size / 150 if a.get("dent_radius") is None else a["dent_radius"]), "floor": a.get("floor")}
    flesh = Flesh(body, cell, settings["stiff"], settings["volume"])
    surf = Surface(body.V, body.T, settings["curvature"], body.keep)
    shape = digest(body.V, body.W, body.keep)
    part, parts = a.get("part") or (0, 1)
    done, kept = 0, 0
    for name in clips:
        f0, B = bone_matrices(body.rig, body.meshes, action_of(name), body.bones)
        os.makedirs(os.path.join(folder, name), exist_ok=True)
        info = {"motion": digest(B), "shape": shape, "settings": settings, "first": f0, "frames": len(B)}
        note = os.path.join(folder, name, "clip.json")
        if C.read_json(note) != info:                                      # another motion, body or setting: old frames are worthless
            for p in glob.glob(os.path.join(glob.escape(os.path.join(folder, name)), "*.npy")):
                os.remove(p)
            C.write_json(note, info)
        for i in range(part, len(B), parts):
            path = frame_file(folder, name, i)
            if os.path.exists(path):
                kept += 1
                continue
            x = flesh.solve(B[i], settings["iterations"], settings["floor"])
            V, plain = flesh.E @ x, np.einsum("nb,bij,nj->ni", body.W[body.keep], B[i], np.c_[body.V, np.ones(body.n)][body.keep])
            V[body.keep] = plain
            V = surf.smooth(V, flesh.rotations(x, surf))
            V[body.keep] = plain
            if settings["dent_radius"] > 0:
                V = surf.fill(V, settings["dent_radius"])
            if settings["floor"] is not None:
                V[~body.keep, 2] = np.maximum(V[~body.keep, 2], settings["floor"])
            np.save(path + ".tmp.npy", V.astype(np.float32))
            os.replace(path + ".tmp.npy", path)                            # a stopped job leaves no half file
            done += 1
        print(f"flesh_sim: {name} done", flush=True)
    return C.result_ok(mode="simulate", clips=clips, frames_new=done, frames_kept=kept, cells=len(flesh.CE), tied=int((flesh.A > 0).sum()), settings=settings, folder=folder)


def key_shapes(act, sk, values, f0):
    """Values of the SKIN_ keys as curves in the slot of this shape-key block; other curves of the slot stay."""
    slot = next((s for s in act.slots if s.target_id_type == "KEY" and s.identifier[2:] == sk.name), None) or act.slots.new(id_type="KEY", name=sk.name)
    layer = act.layers[0] if act.layers else act.layers.new("Layer")
    strip = layer.strips[0] if layer.strips else layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    for fc in [fc for fc in bag.fcurves if fc.data_path.startswith(f'key_blocks["{PREFIX}')]:
        bag.fcurves.remove(fc)
    frames = np.arange(f0, f0 + len(values), dtype=np.float32)
    for k in range(values.shape[1]):
        fc = bag.fcurves.new(f'key_blocks["{PREFIX}{k:03d}"].value')
        fc.keyframe_points.add(len(frames))
        fc.keyframe_points.foreach_set("co", np.stack([frames, values[:, k]], 1).astype(np.float32).ravel())
        fc.keyframe_points.foreach_set("interpolation", np.full(len(frames), 1, np.int32))       # linear
        fc.update()


def fit(a, body, clips, folder):
    problems, data = [], []
    skip = {c["name"]: str(c.get("reason") or "").strip() for c in a.get("leave_out") or []}
    problems += [f"leave_out {n}: needs a reason" for n, r in skip.items() if not r]
    known = {action_of(c).name for c in clips} | set(skip) | {"AN_" + n for n in skip}
    problems += [f"{act.name}: a clip of this rig that was not simulated (add it, delete it, or give a reason in leave_out)"
                 for act in bpy.data.actions if act.name not in known and moves(act, body.rig)]
    shape = digest(body.V, body.W, body.keep)
    for name in clips:
        f0, B = bone_matrices(body.rig, body.meshes, action_of(name), body.bones)
        info = C.read_json(os.path.join(folder, name, "clip.json"))
        lost = [i for i in range(len(B)) if not os.path.exists(frame_file(folder, name, i))]
        if info is None or lost:
            problems.append(f"{name}: {len(lost)} of {len(B)} frames are not simulated")
        elif info["motion"] != digest(B):
            problems.append(f"{name}: the clip was changed after it was simulated")
        elif info["shape"] != shape:
            problems.append(f"{name}: the body or its weights were changed after it was simulated")
        else:
            data.append((name, f0, B))
    if problems:
        return C.result_error("nothing was changed: " + "; ".join(problems), problems=problems)
    # what the plain weights miss, in the space of the rest pose
    blend, D, spans = float(a.get("smooth", .4)), [], []
    h1 = np.c_[body.V, np.ones(body.n)]
    for name, f0, B in data:
        d = np.empty((len(B), body.n, 3), np.float32)
        for i in range(len(B)):
            m = np.einsum("nb,bij->nij", body.W, B[i])
            V = np.load(frame_file(folder, name, i)).astype(float)
            d[i] = np.linalg.solve(m[:, :, :3], (V - np.einsum("nij,nj->ni", m, h1))[..., None])[..., 0]
        loop = float(np.abs(B[0] - B[-1]).max()) < 1e-4 and len(B) > 2
        if blend > 0 and len(B) > 2:
            d = np.concatenate([(q := gaussian_filter1d(d[:-1], blend, axis=0, mode="wrap")), q[:1]]) if loop else gaussian_filter1d(d, blend, axis=0, mode="nearest")
        spans.append((name, f0, len(B)))
        D.append(d)
    D = np.concatenate(D).reshape(sum(s[2] for s in spans), -1)
    k = min(int(a.get("shapes", 60)), len(D))
    w, U = np.linalg.eigh((D @ D.T).astype(float))                         # no mean shape: at rest every key is 0
    U = U[:, ::-1][:, :k]
    base = (U.T @ D).astype(float)
    ln = np.linalg.norm(base, axis=1)
    keep = ln > 1e-6 * max(ln.max(), 1e-12)
    base = base[keep] / ln[keep][:, None]
    val = D @ base.T
    miss = np.linalg.norm((D - val @ base).reshape(len(D), -1, 3), axis=2).max(1)
    top = np.maximum(np.abs(val).max(0), 1e-12)                            # values between -1 and 1
    base, val = base * top[:, None], val / top
    base = base.reshape(len(base), -1, 3)[:, body.weld]                    # back to every mesh point, seams stay together
    off = 0
    for ob in body.meshes:
        n = len(ob.data.vertices)
        if not ob.data.shape_keys:
            ob.shape_key_add(name="Basis")
        for kb in [q for q in ob.data.shape_keys.key_blocks if q.name.startswith(PREFIX)]:
            ob.shape_key_remove(kb)
        turn = np.array(ob.matrix_world.to_3x3().inverted())
        co = np.empty(n * 3)
        ob.data.shape_keys.reference_key.data.foreach_get("co", co)
        for j in range(len(base)):
            kb = ob.shape_key_add(name=f"{PREFIX}{j:03d}", from_mix=False)
            kb.slider_min, kb.slider_max = -1, 1
            kb.data.foreach_set("co", (co.reshape(-1, 3) + base[j, off:off + n] @ turn.T).astype(np.float32).ravel())
            kb.value = 0
        off += n
        i = 0
        for name, f0, c in spans:
            key_shapes(action_of(name), ob.data.shape_keys, val[i:i + c], f0)
            i += c
    report = {"status": "pass", "mode": "fit", "shapes": len(base), "clips": {}, "size_m": round(body.size, 4), "at": C.now_iso(), "left_out": skip,
              "rig_fingerprint": M.fingerprint(body.rig, body.meshes),
              "note": "miss_max = largest distance between the simulated and the stored skin, as a fraction of the size. More shapes make it smaller. Next: deform_check.py"}
    i = 0
    for name, f0, c in spans:
        report["clips"][name] = {"frames": c, "miss_max": round(float(miss[i:i + c].max()) / body.size, 5), "worst_frame": int(f0 + miss[i:i + c].argmax())}
        i += c
    if a.get("project_dir"):
        C.write_json(os.path.join(a["project_dir"], "reports", "flesh-fit.json"), report)
    return C.result_ok(**report)


def run(args: dict) -> dict:
    if sp is None:
        return C.result_error("scipy is missing in this Python. Run the script outside Blender: pip install bpy scipy; python3 flesh_sim.py model.blend args.json")
    if bpy.app.version < (4, 4, 0):
        return C.result_error("Blender 4.4 or newer is needed (actions with slots)")
    project = args.get("project_dir")
    if not project:
        return C.result_error("project_dir is required")
    contract = M.RULES.load_contract(project) if os.path.exists(M.RULES.contract_path(project)) else {}
    rig = bpy.data.objects.get(args.get("rig") or contract.get("rig") or "")
    skins = args.get("skins") or contract.get("skins") or []
    if rig is None or not skins or any(bpy.data.objects.get(s["mesh"]) is None for s in skins):
        return C.result_error("rig and skins required")
    clips = args.get("clips") or [c["name"] for c in contract.get("clips") or []]
    lost = [c for c in clips if action_of(c) is None]
    if not clips or lost:
        return C.result_error(f"clips not found: {', '.join(lost)}" if lost else "no clips given")
    mode = args.get("mode")
    if mode not in ("simulate", "fit"):
        return C.result_error("mode must be simulate or fit")
    state = M.ActionState(rig, [bpy.data.objects[s["mesh"]] for s in skins])
    try:
        state.clear()
        body = Body(rig, skins)
        return (simulate if mode == "simulate" else fit)(args, body, clips, os.path.join(project, "working", "flesh"))
    except ValueError as exc:
        return C.result_error(str(exc))
    finally:
        try:
            state.restore()
        except (KeyError, ReferenceError):                                 # shape keys were replaced by "fit"
            bpy.context.scene.frame_set(state.frame)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    bpy.ops.wm.open_mainfile(filepath=os.path.abspath(sys.argv[1]))
    with open(sys.argv[2], encoding="utf-8") as fh:
        given = json.load(fh)
    res = run(given)
    if res["ok"] and given.get("mode") == "fit":
        if not given.get("out"):
            sys.exit("args.out is missing: name of the new .blend")
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(given["out"]), compress=True)
    print(json.dumps(res, indent=2, default=str))
    sys.exit(0 if res["ok"] else 1)
