"""Geometry and surface metrics for gates G2 (geometry) and G3 (surface).

args:
    target        (str, required)  object name of the processed mesh
    source        (str, optional)  object name of the original/source mesh (for silhouette deviation)
    samples       (int, 4000)      vertices sampled for deviation
    uv_resolution (int, 256)       raster size for the UV overlap estimate
    project_dir   (str, optional)  write reports/metrics-<target>.json
    gate          (str, optional)  "G2" or "G3": also write reports/gate-<gate>.json
    thresholds    (dict, optional) for G2: triangles_max (budgets.triangles), silhouette_max_dev
                                   (acceptance.G2.silhouette_max_dev, fraction of the source bbox
                                   diagonal), nonmanifold_edges_max (default 0);
                                   for G3: uv_overlap_max, materials_max (budgets.materials)
    bake          (dict, optional) for G3: the result of bake_maps.py ({"paths": {...}, "empty_maps": [...]})
    topology      (bool|dict, False) also run topology_metrics.py on the target (true, or its args:
                                   profile, watertight, thresholds, budget, budget_tol, evaluated,
                                   min_faces_valence). Measured on the raw mesh by default
                                   (evaluated: false), like the other G2 counts. For G2 this adds
                                   zero_area_faces / inconsistent_normal_edges / nonmanifold_verts /
                                   loose_elements (max 0 by default), valence_irregular_pct /
                                   quad_angle_outlier_pct (checked when *_max is given and the grade
                                   is not N/A), small_holes_per_1k (same, and only when watertight),
                                   open_boundary (watertight) and topology_budget (FAIL when over the
                                   exact budget); other topology WARN/FAIL go to notes. Bad topology
                                   args do not abort the call: the gate fails with topology_args

A threshold left null is not invented: the metric is recorded and the gate becomes
needs_review instead of pass. Empty baked maps always fail G3.

returns: dict with geometry, deviation, uv metrics (+ gate when requested)
"""
from __future__ import annotations

import importlib.util
import os
import sys

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree


def _load_common():
    here = os.path.dirname(os.path.abspath(globals().get("__file__", "")) or ".")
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


def _load_topology():
    f = globals().get("__file__")
    here = os.path.dirname(os.path.abspath(f)) if f else os.getcwd()
    path = os.path.join(here, "topology_metrics.py")
    if os.path.exists(path):
        spec = importlib.util.spec_from_file_location("u3d_topology_metrics", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["u3d_topology_metrics"] = mod
        spec.loader.exec_module(mod)
        return mod
    if "u3d_topology_metrics" in sys.modules:
        return sys.modules["u3d_topology_metrics"]
    raise ImportError("topology_metrics.py not found next to mesh_metrics.py: run mesh_metrics.py "
                      "with runpy.run_path(<repo>/production/scripts/blender/mesh_metrics.py)")


def _bvh_world(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    me = ev.to_mesh()
    mw = ob.matrix_world
    verts = [mw @ v.co for v in me.vertices]
    polys = [tuple(p.vertices) for p in me.polygons]
    ev.to_mesh_clear()
    return BVHTree.FromPolygons(verts, polys)


def silhouette_deviation(target, source, samples=4000) -> dict:
    """Two-way surface distance (target→source and source→target) on sampled vertices, in metres
    and as a fraction of the source bbox diagonal."""
    bt, bs = _bvh_world(target), _bvh_world(source)
    pt = C.evaluated_vertex_positions(target)
    ps = C.evaluated_vertex_positions(source)
    rng = np.random.default_rng(0)

    def dists(points, tree):
        idx = rng.choice(len(points), size=min(samples, len(points)), replace=False)
        out = []
        for p in points[idx]:
            hit = tree.find_nearest(p)
            out.append(hit[3] if hit[0] is not None else np.nan)
        return np.array(out)

    d1, d2 = dists(pt, bs), dists(ps, bt)
    mn, mx = C.world_bbox([source])
    diag = float(np.linalg.norm(np.array(mx) - np.array(mn))) or 1.0
    both = np.concatenate([d1, d2])
    return {"max_m": float(np.nanmax(both)), "mean_m": float(np.nanmean(both)),
            "p95_m": float(np.nanpercentile(both, 95)), "max_ratio": float(np.nanmax(both) / diag),
            "bbox_diag_m": diag}


def uv_overlap(ob, res=256) -> dict:
    me = ob.data
    if not me.uv_layers:
        return {"uv_layers": 0}
    me.calc_loop_triangles()
    uv = np.empty(len(me.loops) * 2)
    me.uv_layers.active.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", tris)
    tris = tris.reshape(-1, 3)
    grid = np.zeros((res, res), dtype=np.int32)
    outside = 0
    for t in tris:
        a, b, c = uv[t[0]] * res, uv[t[1]] * res, uv[t[2]] * res
        lo = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
        hi = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
        if (lo < 0).any() or (hi > res).any():
            outside += 1
        lo = np.clip(lo, 0, res - 1)
        hi = np.clip(hi, 0, res)
        if hi[0] <= lo[0] or hi[1] <= lo[1]:
            continue
        xs, ys = np.meshgrid(np.arange(lo[0], hi[0]) + 0.5, np.arange(lo[1], hi[1]) + 0.5)
        p = np.stack([xs.ravel(), ys.ravel()], 1)
        v0, v1, v2 = c - a, b - a, p - a
        d00, d01, d11 = v0 @ v0, v0 @ v1, v1 @ v1
        d20, d21 = v2 @ v0, v2 @ v1
        den = d00 * d11 - d01 * d01
        if abs(den) < 1e-12:
            continue
        v = (d11 * d20 - d01 * d21) / den
        w = (d00 * d21 - d01 * d20) / den
        inside = (v >= 0) & (w >= 0) & (v + w <= 1)
        grid[p[inside, 1].astype(int), p[inside, 0].astype(int)] += 1
    used = (grid > 0).sum()
    return {"uv_layers": len(me.uv_layers), "coverage": float(used / grid.size),
            "overlap_ratio": float((grid > 1).sum() / max(1, used)), "tris_outside_0_1": int(outside),
            "resolution": res}


def run(args: dict) -> dict:
    tgt = bpy.data.objects.get(args.get("target", ""))
    if tgt is None or tgt.type != "MESH":
        return C.result_error(f"target mesh not found: {args.get('target')}")
    out = {"geometry": C.mesh_stats(tgt),
           "transforms_applied": all(abs(s - 1) < 1e-5 for s in tgt.scale)
           and all(abs(r) < 1e-6 for r in tgt.rotation_euler)}
    src_name = args.get("source")
    if src_name:
        src = bpy.data.objects.get(src_name)
        if src is None:
            return C.result_error(f"source mesh not found: {src_name}")
        out["silhouette"] = silhouette_deviation(tgt, src, int(args.get("samples", 4000)))
    out["uv"] = uv_overlap(tgt, int(args.get("uv_resolution", 256)))
    if args.get("topology"):
        topo_args = args["topology"] if isinstance(args["topology"], dict) else {}
        try:
            T = _load_topology()
            unit, target = T.parse_budget(topo_args.get("budget"))
            out["topology"] = T.measure(
                tgt, budget=target, budget_unit=unit or "tris",
                budget_tol=float(topo_args.get("budget_tol", 0.05)),
                evaluated=bool(topo_args.get("evaluated", False)),
                watertight=None if topo_args.get("watertight") is None else bool(topo_args["watertight"]),
                thresholds=topo_args.get("thresholds"),
                min_faces_valence=int(topo_args.get("min_faces_valence", 50)),
                profile=topo_args.get("profile", "default"))
        except (ImportError, ValueError, TypeError) as exc:
            out["topology"] = {"error": str(exc)}
    if args.get("project_dir"):
        out["written"] = C.write_json(os.path.join(args["project_dir"], "reports", f"metrics-{tgt.name}.json"), out)
    if args.get("gate"):
        gate = make_gate(str(args["gate"]).upper(), out, args.get("thresholds") or {}, args.get("bake"))
        if gate is None:
            return C.result_error(f"unknown gate {args['gate']}; use G2 or G3")
        if args.get("project_dir"):
            C.write_json(os.path.join(args["project_dir"], "reports", f"gate-{gate['gate']}.json"), gate)
        out["gate"] = gate
    return C.result_ok(**out)


def _check(metrics, th, key_metric, key_th, fails, unset):
    lim = th.get(key_th)
    if lim is None:
        unset.append(key_th)
    elif metrics.get(key_metric) is not None and metrics[key_metric] > lim:
        fails.append(key_metric)


def make_gate(gid: str, out: dict, th: dict, bake) -> dict | None:
    g = out["geometry"]
    fails, unset, notes = [], [], []
    if gid == "G2":
        sil = out.get("silhouette") or {}
        m = {"triangles": g["triangles"], "nonmanifold_edges": g["nonmanifold_edges"],
             "transforms_applied": out["transforms_applied"], "components": g["components"],
             "silhouette_max_ratio": sil.get("max_ratio"), "silhouette_p95_m": sil.get("p95_m"),
             "silhouette_max_m": sil.get("max_m")}
        th = {"nonmanifold_edges_max": 0, **th}
        _check(m, th, "triangles", "triangles_max", fails, unset)
        _check(m, th, "nonmanifold_edges", "nonmanifold_edges_max", fails, unset)
        if not m["transforms_applied"]:
            fails.append("transforms_applied")
        topo = out.get("topology")
        if topo and "error" in topo:
            fails.append("topology_args")
            notes.append(f"topology not measured: {topo['error']}")
        elif topo:
            tm, tg = topo["metrics"], topo["grades"]
            hard = ("zero_area_faces", "inconsistent_normal_edges", "nonmanifold_verts", "loose_elements")
            soft = ("small_holes_per_1k", "valence_irregular_pct", "quad_angle_outlier_pct")
            for k in hard + soft:
                m[k] = tm[k]
            th = {**{k + "_max": 0 for k in hard}, **th}
            for k in hard:
                _check(m, th, k, k + "_max", fails, unset)
            watertight = "open_boundary" in tg
            gated_soft = set()
            for k in soft:
                if th.get(k + "_max") is None:
                    continue
                if tg.get(k) in ("N/A", "INFO"):
                    notes.append(f"{k} not graded ({tg.get(k)}): {k}_max skipped")
                elif k == "small_holes_per_1k" and not watertight:
                    notes.append("small_holes_per_1k_max skipped: topology.watertight is false")
                else:
                    _check(m, th, k, k + "_max", fails, unset)
                    gated_soft.add(k)
            if tg.get("open_boundary") == "FAIL":
                fails.append("open_boundary")
            if "budget" in topo:
                m["topology_budget_error_pct"] = topo["budget"]["rel_error_pct"]
                if topo["budget"]["grade"] == "FAIL":
                    fails.append("topology_budget")
                elif topo["budget"]["grade"] == "WARN":
                    notes.append("topology budget: under the exact target by more than the tolerance")
            gated = set(hard) | {"open_boundary", "budget"} | gated_soft | {k for k in soft if tg.get(k) in ("N/A", "INFO")}
            other = sorted(k for k, g in tg.items() if g in ("WARN", "FAIL") and k not in gated)
            if other:
                notes.append("topology grades outside G2 thresholds: "
                             + ", ".join(f"{k}={tg[k]}" for k in other))
        if not sil:
            notes.append("no source given: silhouette deviation not measured")
            unset.append("silhouette_max_dev")
        else:
            _check(m, th, "silhouette_max_ratio", "silhouette_max_dev", fails, unset)
    elif gid == "G3":
        uv = out.get("uv") or {}
        bake = bake or {}
        maps = sorted((bake.get("paths") or {}).keys())
        empty = list(bake.get("empty_maps") or [])
        m = {"uv_layers": uv.get("uv_layers"), "uv_overlap_ratio": uv.get("overlap_ratio"),
             "uv_coverage": uv.get("coverage"), "uv_tris_outside_0_1": uv.get("tris_outside_0_1"),
             "materials": len([x for x in g["materials"] if x]), "maps_present": maps, "maps_empty": empty}
        if not uv.get("uv_layers"):
            fails.append("uv_layers")
        _check(m, th, "uv_overlap_ratio", "uv_overlap_max", fails, unset)
        _check(m, th, "materials", "materials_max", fails, unset)
        if empty:
            fails.append("maps_empty")
        if not maps:
            notes.append("no bake result given: maps not checked")
    else:
        return None
    status = "fail" if fails else ("needs_review" if unset else "pass")
    if unset:
        notes.append("thresholds not set in output-spec (not assumed): " + ", ".join(sorted(set(unset))))
    return {"gate": gid, "status": status, "metrics": m, "thresholds": th, "failing": fails,
            "notes": notes, "at": C.now_iso()}
