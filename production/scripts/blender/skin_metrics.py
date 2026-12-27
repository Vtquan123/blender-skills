"""Measures of a bent skin, shared by pose_stress.py, rom_test.py, deform_check.py and motion_qa.py.

Several meshes are judged as ONE skin (head and body as separate objects): points that lie on each other at rest are
treated as one point, so a fold along the seam, a gap in it, and a chin going into the chest are all seen.

Library, no run(). Load it like u3d_common.py.
"""
import hashlib
import importlib.util
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

FOLD, SHARP = 50.0, 90.0


def load_sibling(name, folder="."):
    """Module of this toolkit by path (Blender has no package for it)."""
    path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), folder, name + ".py"))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


C = load_sibling("u3d_common")
RULES = load_sibling("motion_rules", "../validation")


def _hash(*arrays):
    h = hashlib.sha256()
    for a in arrays:
        h.update(a.encode() if isinstance(a, str) else np.round(np.asarray(a, dtype=np.float64), 5).astype(np.float32).tobytes())
    return h.hexdigest()[:16]


def fingerprint(rig, meshes):
    """{"rig": .., "<mesh>": ..}: changes when bones, shape, weights or shape keys change, not when a pose or clip does."""
    bones = sorted((b for b in rig.data.bones if b.use_deform), key=lambda b: b.name)
    out = {"rig": _hash(*[x for b in bones for x in (b.name, b.parent.name if b.parent else "-", np.array(b.matrix_local))])}
    for ob in meshes:
        me = ob.data
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        names = {g.index: g.name for g in ob.vertex_groups}
        deform = {b.name for b in bones}
        w = [";".join(f"{names[g.group]}:{g.weight:.4f}" for g in sorted(v.groups, key=lambda g: names.get(g.group, ""))
                      if names.get(g.group) in deform and g.weight > 1e-4) for v in me.vertices]
        keys = []
        if me.shape_keys:
            for kb in me.shape_keys.key_blocks:
                k = np.empty(len(me.vertices) * 3)
                kb.data.foreach_get("co", k)
                keys += [kb.name, k]
        out[ob.name] = _hash(co, "|".join(w), str(len(me.polygons)), *keys)
    return out


def assign_action(rig, meshes, act):
    """Play an action on the rig and, where it has a slot for them, on the shape keys of the meshes. Returns the names of
    shape-key blocks that got a slot. Corrective shapes baked into the clip are otherwise missing from the measurement."""
    ad = rig.animation_data or rig.animation_data_create()
    ad.action = act
    slots = list(getattr(act, "slots", []))
    of = lambda kind: [s for s in slots if getattr(s, "target_id_type", None) in (kind, "UNSPECIFIED")]
    if slots:
        own = [s for s in of("OBJECT") if s.identifier[2:] == rig.name] or of("OBJECT")
        ad.action_slot = own[0] if own else slots[0]
    used = []
    key_slots = [s for s in slots if getattr(s, "target_id_type", None) == "KEY"]
    for ob in meshes:
        sk = ob.data.shape_keys
        if not sk or not key_slots:
            continue
        hit = [s for s in key_slots if s.identifier[2:] in (sk.name, ob.name, ob.data.name)]
        if not hit and len(key_slots) == 1 and len([m for m in meshes if m.data.shape_keys]) == 1:
            hit = key_slots
        if hit:
            kad = sk.animation_data or sk.animation_data_create()
            kad.action, kad.action_slot = act, hit[0]
            used.append(sk.name)
    return used


def crossing(co, A, B, eps=1e-6):
    """Which triangle pairs really pass through each other: an edge of one goes through the inside of the other.
    BVHTree.overlap alone also reports neighbours that lie almost in one plane without touching.
    co: points at about unit size; A, B: (n, 3) point numbers."""
    def pierced(E, T):
        out = np.zeros(len(E), dtype=bool)
        v0, e1, e2 = co[T[:, 0]], co[T[:, 1]] - co[T[:, 0]], co[T[:, 2]] - co[T[:, 0]]
        n = np.cross(e1, e2)
        area = np.maximum(np.linalg.norm(n, axis=1), 1e-20)
        for i, j in ((0, 1), (1, 2), (2, 0)):
            p, q = co[E[:, i]], co[E[:, j]]
            dp, dq = ((p - v0) * n).sum(1) / area, ((q - v0) * n).sum(1) / area
            through = (dp * dq < 0) & (np.minimum(np.abs(dp), np.abs(dq)) > eps)
            x = p + (q - p) * (dp / np.where(through, dp - dq, 1.0))[:, None] - v0
            u = (np.cross(x, e2) * n).sum(1) / area ** 2
            v = (np.cross(e1, x) * n).sum(1) / area ** 2
            out |= through & (u > eps) & (v > eps) & (u + v < 1 - eps)
        return out
    return pierced(A, B) | pierced(B, A)


class ActionState:
    """Remembers what the rig and the shape keys were playing, and puts it back."""

    def __init__(self, rig, meshes):
        self.rig, self.meshes, self.frame = rig, meshes, bpy.context.scene.frame_current
        self.ids = [rig] + [m.data.shape_keys for m in meshes if m.data.shape_keys]
        self.old = [(i, (i.animation_data.action, getattr(i.animation_data, "action_slot", None)) if i.animation_data else None) for i in self.ids]
        self.pose = {b.name: b.matrix_basis.copy() for b in rig.pose.bones}
        self.keys = {(i.name, k.name): k.value for i in self.ids[1:] for k in i.key_blocks}

    def clear(self):
        for i in self.ids:
            if i.animation_data:
                i.animation_data.action = None

    def restore(self):
        for i, old in self.old:
            if i.animation_data:
                i.animation_data.action = old[0] if old else None
                if old and old[0] and old[1]:
                    i.animation_data.action_slot = old[1]
        for b in self.rig.pose.bones:
            b.matrix_basis = self.pose[b.name]
        for i in self.ids[1:]:
            for k in i.key_blocks:
                k.value = self.keys[(i.name, k.name)]
        bpy.context.scene.frame_set(self.frame)


def rest_positions(rig, meshes):
    """World positions with the armature at rest and every shape key at 0."""
    keys = [(k, k.value, k.mute) for ob in meshes if ob.data.shape_keys for k in ob.data.shape_keys.key_blocks[1:]]
    for k, _, _ in keys:
        k.mute = True
    old = rig.data.pose_position
    rig.data.pose_position = "REST"
    bpy.context.view_layer.update()
    co = positions(meshes)
    rig.data.pose_position = old
    for k, _, m in keys:
        k.mute = m
    bpy.context.view_layer.update()
    return co


def positions(meshes):
    dg = bpy.context.evaluated_depsgraph_get()
    return np.concatenate([C.evaluated_vertex_positions(ob, dg) for ob in meshes])


class Skin:
    """skins: [{"mesh": name, "ignore_group": vertex group whose faces are left out}]"""

    def __init__(self, rig, skins):
        self.rig = rig
        self.meshes = [bpy.data.objects[s["mesh"]] for s in skins]
        for ob in self.meshes:
            if any(m.type in ("SUBSURF", "MULTIRES", "DECIMATE", "REMESH") and m.show_viewport for m in ob.modifiers):
                raise ValueError(f"{ob.name}: a modifier changes the number of points; hide it in the viewport for the check")
        self.rest = rest_positions(rig, self.meshes)
        self.size = float(np.linalg.norm(self.rest.max(0) - self.rest.min(0)))
        T, off, ignored, total, self.owner = [], 0, 0, 0, []
        for s, ob in zip(skins, self.meshes):
            me = ob.data
            me.calc_loop_triangles()
            t = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
            me.loop_triangles.foreach_get("vertices", t)
            t = t.reshape(-1, 3)
            total += len(t)
            if s.get("ignore_group"):
                g = ob.vertex_groups.get(s["ignore_group"])
                if g is None:
                    raise ValueError(f"{ob.name}: no vertex group {s['ignore_group']}")
                skip = np.array([any(e.group == g.index and e.weight > 0 for e in v.groups) for v in me.vertices])
                keep = ~skip[t].any(1)
                ignored += int((~keep).sum())
                t = t[keep]
            T.append(t + off)
            self.owner += [ob.name] * len(me.vertices)
            off += len(me.vertices)
        self.T = np.concatenate(T)
        self.ignored_pct = round(100.0 * ignored / max(total, 1), 2)
        self._weld()
        W = self.weld[self.T]
        ok = (W[:, 0] != W[:, 1]) & (W[:, 1] != W[:, 2]) & (W[:, 2] != W[:, 0])
        self.T, W = self.T[ok], W[ok]
        self.W = W
        e = np.concatenate([W[:, [0, 1]], W[:, [1, 2]], W[:, [2, 0]]])
        v = np.concatenate([self.T[:, [0, 1]], self.T[:, [1, 2]], self.T[:, [2, 0]]])
        tri = np.tile(np.arange(len(W)), 3)
        key = np.sort(e, 1)
        order = np.lexsort((key[:, 1], key[:, 0]))
        key, tri, v = key[order], tri[order], v[order]
        same = np.all(key[1:] == key[:-1], 1)
        first = np.r_[True, ~same]
        count = np.diff(np.r_[np.nonzero(first)[0], len(key)])
        start = np.nonzero(first)[0][count == 2]
        self.pairs, self.edge = np.stack([tri[start], tri[start + 1]], 1), v[start]
        self.edges = v[first]
        self.angle0 = self._angles(self.rest)
        self.len0 = np.maximum(np.linalg.norm(self.rest[self.edges[:, 0]] - self.rest[self.edges[:, 1]], axis=1), 1e-12)
        self.edge0 = np.linalg.norm(self.rest[self.edge[:, 0]] - self.rest[self.edge[:, 1]], axis=1)
        self.hits0 = set(self._hits(self.rest))

    def _weld(self):
        """Points on open borders that coincide at rest get one number; they must stay together."""
        n = len(self.rest)
        self.weld = np.arange(n)
        e = np.sort(np.concatenate([self.T[:, [0, 1]], self.T[:, [1, 2]], self.T[:, [2, 0]]]), 1)
        u, c = np.unique(e, axis=0, return_counts=True)
        border = np.unique(u[c == 1])
        tree = KDTree(max(len(border), 1))
        for i in border:
            tree.insert(Vector(self.rest[i]), int(i))
        tree.balance()
        seam = []
        for i in border:
            for _, j, _ in tree.find_range(Vector(self.rest[i]), 2e-5 * self.size):
                if j < i:
                    a, b = self.weld[i], self.weld[j]
                    if a != b:
                        self.weld[self.weld == max(a, b)] = min(a, b)
                    seam.append((int(j), int(i)))
        self.seam = np.array(seam, dtype=np.int64).reshape(-1, 2)

    def _angles(self, co):
        n = np.cross(co[self.T[:, 1]] - co[self.T[:, 0]], co[self.T[:, 2]] - co[self.T[:, 0]])
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-20)[:, None]
        self._n = n
        return np.degrees(np.arccos(np.clip((n[self.pairs[:, 0]] * n[self.pairs[:, 1]]).sum(1), -1, 1)))

    def _hits(self, co):
        """Pairs of faces passing through each other; neighbours (shared or welded points) do not count."""
        scale = 1.0 / self.size                                # the BVH uses absolute tolerances: work at unit size
        co = (co - co.mean(0)) * scale
        tree = BVHTree.FromPolygons(co.tolist(), self.T.tolist())
        p = np.array([q for q in tree.overlap(tree) if q[0] < q[1]], dtype=np.int64).reshape(-1, 2)
        if not len(p):
            return []
        shared = (self.W[p[:, 0]][:, :, None] == self.W[p[:, 1]][:, None, :]).any((1, 2))
        p = p[~shared]
        return [tuple(q) for q in p[crossing(co, self.T[p[:, 0]], self.T[p[:, 1]])].tolist()]

    def measure(self, co):
        d = self._angles(co) - self.angle0
        normals = self._n
        fold, sharp = d > FOLD, d > SHARP
        r = np.linalg.norm(co[self.edges[:, 0]] - co[self.edges[:, 1]], axis=1) / self.len0
        new = [h for h in self._hits(co) if h not in self.hits0]
        gap = float(np.linalg.norm(co[self.seam[:, 0]] - co[self.seam[:, 1]], axis=1).max()) if len(self.seam) else 0.0
        i = int(d.argmax())
        a, b = self.edge[i]
        n = normals[self.pairs[i]].sum(0)
        if new and not sharp.any():                            # look at the place where faces pass through each other
            t = new[0][0]
            a, b, n = self.T[t][0], self.T[t][1], normals[t]
        if gap > RULES.LIMITS["skin"]["gap_max"] * self.size:
            a, b = self.seam[np.linalg.norm(co[self.seam[:, 0]] - co[self.seam[:, 1]], axis=1).argmax()]
        m = {"fold_length_max": round(float(self.edge0[fold].sum()) / self.size, 5), "sharp_length_max": round(float(self.edge0[sharp].sum()) / self.size, 5),
             "intersections_max": len(new), "gap_max": round(gap / self.size, 6), "stretch_max": round(float(np.percentile(r, 99.9)), 3),
             "squash_min": round(float(np.percentile(r, 0.1)), 3)}
        info = {"fold_edges": int(fold.sum()), "sharp_edges": int(sharp.sum()), "bend_deg": round(float(d[i]), 1), "mesh": self.owner[a],
                "at_rest_m": [round(float(x), 4) for x in (self.rest[a] + self.rest[b]) / 2], "at_m": [round(float(x), 5) for x in (co[a] + co[b]) / 2],
                "normal": [round(float(x), 3) for x in n / max(np.linalg.norm(n), 1e-12)]}
        return m, info


def score(m, limits):
    """How far beyond (or how close to) the limits; > 0 when something is broken. For ranking and for the search."""
    s = 0.0
    for k, lim in limits.items():
        if not RULES.broken(k, m[k], lim):
            continue
        s += 1.0 + (min(m[k], 200) / 20.0 if k == "intersections_max" else min(abs(m[k] - lim) / max(abs(lim), 0.01), 10.0))
    return s


def danger(m):
    """Smooth-ish value to climb for the pose search, also when nothing is broken yet."""
    return m["fold_length_max"] * 20 + m["sharp_length_max"] * 100 + min(m["intersections_max"], 100) * .2 + m["gap_max"] * 500 \
        + max(m["stretch_max"] - 1.5, 0) * .5 + max(.6 - m["squash_min"], 0)


def failing(m, limits):
    return [k for k, lim in limits.items() if RULES.broken(k, m[k], lim)]


# ---------------------------------------------------------------- pictures
def view_directions(meshes, at, n, size):
    """Two directions from which the spot can really be seen: nothing of the skin in between. A picture taken along the
    normal can show a leg or the head in front of the fault. [(direction, free)], best first."""
    dg = bpy.context.evaluated_depsgraph_get()
    v, f = [], []
    for ob in meshes:
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        off = len(v)
        v += [tuple((ob.matrix_world @ p.co - at) / size) for p in me.vertices]
        f += [tuple(i + off for i in p.vertices) for p in me.polygons]
        ev.to_mesh_clear()
    tree = BVHTree.FromPolygons(v, f)
    found = []
    for i in range(160):                                       # even spread over the sphere
        z = 1 - 2 * (i + .5) / 160
        a = math.pi * (1 + 5 ** .5) * i
        d = Vector((math.sqrt(1 - z * z) * math.cos(a), math.sqrt(1 - z * z) * math.sin(a), z))
        start = Vector((0, 0, 0)) + n * .004 + d * .004        # just above the skin
        hit = tree.ray_cast(start, d)[3]
        found.append((min(hit if hit is not None else 3.0, 3.0), d.dot(n), d))
    found.sort(key=lambda q: -(q[0] * 2 + q[1]))
    first = found[0]
    second = max(found, key=lambda q: q[0] * 2 + q[1] - 2.0 * max(q[2].dot(first[2]) - .75, 0) * 4)
    return [(q[2], q[0] >= 3.0) for q in (first, second)]


def sheet(path, shots, size, meshes, columns=4, px=360):
    """shots: [{"label", "info" (from measure), "pose": function that sets the pose}]. Two pictures per shot: straight at the
    spot, and from the side of it. The spot is where the numbers are worst, so a fault cannot hide outside the frame."""
    import tempfile
    IT = load_sibling("image_tools")
    main = bpy.context.scene
    r, keep = main.render, {}
    for owner, names in ((r, ("engine", "resolution_x", "resolution_y", "resolution_percentage", "filepath", "film_transparent", "use_compositing", "use_sequencer")),
                         (r.image_settings, ("file_format", "color_mode")), (main, ("camera", "world"))):
        keep.update({(owner, n): getattr(owner, n) for n in names if hasattr(owner, n)})
    hidden = {o: o.hide_render for o in main.objects}
    cam = bpy.data.objects.new("U3D_sheet_cam", bpy.data.cameras.new("U3D_sheet_cam"))
    sun = bpy.data.objects.new("U3D_sheet_sun", bpy.data.lights.new("U3D_sheet_sun", "SUN"))
    world = bpy.data.worlds.new("U3D_sheet_world")
    clay = bpy.data.materials.new("U3D_sheet_clay")            # one plain material: colours and textures hide creases
    layer = bpy.context.view_layer
    old_clay = layer.material_override
    tiles, labels, hidden_spots = [], [], 0
    try:
        for x in (world, clay):
            if not x.node_tree:
                x.use_nodes = True
        clay.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (.62, .55, .5, 1)
        world.node_tree.nodes["Background"].inputs[0].default_value = (.35, .36, .38, 1)
        for o in (cam, sun):
            main.collection.objects.link(o)
        shown = {m.name for m in meshes}
        for o in main.objects:
            if o not in (cam, sun):
                o.hide_render = o.name not in shown and not (o.type == "MESH" and not o.hide_render and o.find_armature() is not None)
        main.camera, main.world = cam, world
        layer.material_override = clay
        cam.data.type, cam.data.clip_start, cam.data.clip_end = "ORTHO", size * .001, size * 20
        sun.data.energy, sun.data.angle = 3.0, .1
        r.engine = "CYCLES"
        main.cycles.samples, main.cycles.use_denoising = 12, True
        r.resolution_x = r.resolution_y = px
        r.resolution_percentage, r.film_transparent = 100, False
        r.image_settings.file_format, r.image_settings.color_mode = "PNG", "RGB"
        tmp = tempfile.mkdtemp()
        for s in shots:
            s["pose"]()
            bpy.context.view_layer.update()
            at, n = Vector(s["info"]["at_m"]), Vector(s["info"]["normal"])
            n = n if n.length > .5 else Vector((1, -1, .3)).normalized()
            for k, (d, free) in enumerate(view_directions(meshes, at, n, size)):
                up = Vector((0, 0, 1)) if abs(d.z) < .95 else Vector((0, 1, 0))
                side = d.cross(up).normalized()
                cam.data.ortho_scale = size * (.42 if k else .28)
                cam.location = at + d * size * 3
                hidden_spots += k == 0 and not free
                cam.data.clip_start = size * (.001 if free else 2.97)      # a hidden spot is shown cut open
                sun.data.use_shadow = free                                 # the cut-open inside gets no light otherwise: black picture
                cam.rotation_mode = "QUATERNION"
                cam.rotation_quaternion = (-d).to_track_quat("-Z", "Y")
                sun.rotation_mode = "QUATERNION"
                sun.rotation_quaternion = (-(d + side * .7 + up * .5)).to_track_quat("-Z", "Y")
                r.filepath = os.path.join(tmp, f"{len(tiles)}.png")
                bpy.ops.render.render(write_still=True)
                tile = IT.load(r.filepath)[..., :3]
                yy, xx = np.ogrid[:px, :px]                    # a ring marks the spot
                ring = np.abs(np.hypot(yy - px / 2, xx - px / 2) - px * (.13 if k else .19)) < 1.2
                tile[ring] = (.85, .15, .1)
                tiles.append(tile)
            labels.append(s["label"])
        h = w = px
        rows = []
        for i in range(0, len(tiles), columns):
            row = tiles[i:i + columns] + [np.ones((h, w, 3), np.float32)] * (columns - len(tiles[i:i + columns]))
            rows.append(np.concatenate([np.pad(t[2:-2, 2:-2], ((2, 2), (2, 2), (0, 0)), constant_values=1) for t in row], 1))
        IT.save(path, np.concatenate(rows, 0))
    finally:
        for (owner, n), v in keep.items():
            setattr(owner, n, v)
        for o, v in hidden.items():
            o.hide_render = v
        for o in (cam, sun):
            data = o.data
            bpy.data.objects.remove(o, do_unlink=True)
            (bpy.data.cameras if isinstance(data, bpy.types.Camera) else bpy.data.lights).remove(data)
        layer.material_override = old_clay
        bpy.data.worlds.remove(world)
        bpy.data.materials.remove(clay)
    return {"path": path, "hidden_spots": int(hidden_spots), "order": labels, "layout": f"two pictures per entry, {columns // 2} entries per row, left to right"}
