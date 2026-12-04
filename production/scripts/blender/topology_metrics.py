"""Topology metrics with PASS / WARN / FAIL grades — a measured topology gate.

Metric set adapted from how artist-mesh research scores topology (Kiln, arXiv 2611.37349:
non-manifold %, zero-area faces, valence irregularity, small-hole density, quad corner angles
outside 30-150 deg), plus mixed face winding and loose elements. Geometry can match the source
while topology is broken, so topology gets its own numbers. Guide:
`.claude/skills/references/topology-metrics.md`.

args:
    object      (str, required)  mesh object
    budget      (dict, optional) {"tris": N} | {"verts": N} | {"faces": N}: target count
    budget_tol  (float, 0.05)    allowed relative error; over by more -> FAIL, under by more -> WARN
    watertight  (bool, False)    closed / 3D-print assets: any open boundary edge -> FAIL
    evaluated   (bool, True)     measure with modifiers applied (False: the raw cage)
    thresholds  (dict, optional) {metric: [warn_above, fail_above]} overriding DEFAULT_THRESHOLDS
    project_dir (str, optional)  write reports/topology-<object>.json

returns: counts, valence_target, valence_histogram, metrics, grades, budget (when given), overall.
Defaults are starting points, not research values: tune valence and angle gates per project.

Also importable: `measure(obj, ...)` is used by mesh_metrics.py (`topology: true`, gate G2).
"""
from __future__ import annotations

import importlib.util
import math
import os
import sys

import bmesh
import bpy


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

DEFAULT_THRESHOLDS = {
    # metric: (warn_above, fail_above)
    "nonmanifold_edge_pct": (0.0, 0.0),      # any non-manifold edge fails
    "zero_area_faces": (0, 0),               # any degenerate face fails
    "inconsistent_normal_edges": (0, 0),     # mixed face winding fails
    "loose_elements": (0, 0),
    "small_holes_per_1k": (0.0, 0.5),        # warn on any, fail when common
    "valence_irregular_pct": (15.0, 30.0),   # share of interior verts off target valence
    "quad_angle_outlier_pct": (2.0, 5.0),    # quad corners outside 30-150 deg
    "ngon_pct": (0.0, 2.0),
}

SMALL_HOLE_MAX_EDGES = 8
ANGLE_MIN, ANGLE_MAX = 30.0, 150.0


def _boundary_loops(bm):
    """Group boundary edges into connected loops; return list of edge counts."""
    boundary = {e for e in bm.edges if len(e.link_faces) == 1}
    loops = []
    while boundary:
        stack = [boundary.pop()]
        size = 1
        while stack:
            e = stack.pop()
            for v in e.verts:
                for ne in v.link_edges:
                    if ne in boundary:
                        boundary.remove(ne)
                        stack.append(ne)
                        size += 1
        loops.append(size)
    return loops


def _grade(value, warn, fail):
    if value > fail:
        return "FAIL"
    if value > warn:
        return "WARN"
    return "PASS"


def measure(obj, budget=None, budget_unit="tris", budget_tol=0.05, evaluated=True,
            watertight=False, thresholds=None) -> dict:
    """Topology metrics + PASS/WARN/FAIL grades for one mesh object (see module doc)."""
    th = dict(DEFAULT_THRESHOLDS)
    for k, v in (thresholds or {}).items():
        th[k] = tuple(v)

    bm = bmesh.new()
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()
        eo = obj.evaluated_get(dg)
        me = eo.to_mesh()
        bm.from_mesh(me)
        eo.to_mesh_clear()
    else:
        bm.from_mesh(obj.data)
    bm.verts.ensure_lookup_table()

    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    tris = sum(len(f.verts) - 2 for f in bm.faces)
    n_tri = sum(1 for f in bm.faces if len(f.verts) == 3)
    n_quad = sum(1 for f in bm.faces if len(f.verts) == 4)
    n_ngon = nf - n_tri - n_quad

    # Non-manifold edges: wire (0 faces) or >2 faces. Boundary edges counted apart.
    nm_edges = sum(1 for e in bm.edges if len(e.link_faces) == 0 or len(e.link_faces) > 2)
    boundary_edges = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    inconsistent = sum(1 for e in bm.edges
                       if len(e.link_faces) == 2 and not e.is_contiguous)
    loose_verts = sum(1 for v in bm.verts if not v.link_edges)
    wire_edges = sum(1 for e in bm.edges if not e.link_faces)

    # Zero-area faces, relative to object size.
    if nv:
        xs = [v.co.x for v in bm.verts]; ys = [v.co.y for v in bm.verts]; zs = [v.co.z for v in bm.verts]
        diag = math.dist((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))) or 1.0
    else:
        diag = 1.0
    area_eps = (diag * 1e-6) ** 2
    zero_area = sum(1 for f in bm.faces if f.calc_area() <= area_eps)

    # Valence irregularity on interior vertices.
    quad_dominant = nf > 0 and n_quad / nf >= 0.5
    target_val = 4 if quad_dominant else 6
    interior = [v for v in bm.verts
                if v.link_edges and all(len(e.link_faces) == 2 for e in v.link_edges)]
    irregular = [v for v in interior if len(v.link_edges) != target_val]
    val_hist = {}
    for v in interior:
        k = len(v.link_edges)
        val_hist[k] = val_hist.get(k, 0) + 1

    # Holes.
    loops = _boundary_loops(bm)
    small_holes = sum(1 for n in loops if n <= SMALL_HOLE_MAX_EDGES)

    # Quad corner angles.
    corners = out = 0
    for f in bm.faces:
        if len(f.verts) != 4:
            continue
        for loop in f.loops:
            corners += 1
            a = math.degrees(loop.calc_angle())
            if a < ANGLE_MIN or a > ANGLE_MAX:
                out += 1

    bm.free()

    m = {
        "nonmanifold_edge_pct": round(100.0 * nm_edges / ne, 3) if ne else 0.0,
        "zero_area_faces": zero_area,
        "inconsistent_normal_edges": inconsistent,
        "loose_elements": loose_verts + wire_edges,
        "small_holes_per_1k": round(1000.0 * small_holes / nf, 3) if nf else 0.0,
        "valence_irregular_pct": round(100.0 * len(irregular) / len(interior), 2) if interior else 0.0,
        "quad_angle_outlier_pct": round(100.0 * out / corners, 2) if corners else 0.0,
        "ngon_pct": round(100.0 * n_ngon / nf, 2) if nf else 0.0,
    }
    grades = {k: _grade(v, *th[k]) for k, v in m.items()}
    if not n_quad:
        grades["quad_angle_outlier_pct"] = "N/A"
    if watertight:
        grades["open_boundary"] = "FAIL" if boundary_edges else "PASS"

    report = {
        "object": obj.name,
        "counts": {"verts": nv, "edges": ne, "faces": nf, "tris": tris,
                   "tri_faces": n_tri, "quad_faces": n_quad, "ngon_faces": n_ngon,
                   "boundary_edges": boundary_edges, "boundary_loops": len(loops)},
        "valence_target": target_val,
        "valence_histogram": dict(sorted(val_hist.items())),
        "metrics": m,
        "grades": grades,
    }

    if budget:
        actual = {"tris": tris, "verts": nv, "faces": nf}[budget_unit]
        err = (actual - budget) / budget
        report["budget"] = {
            "unit": budget_unit, "target": budget, "actual": actual,
            "rel_error_pct": round(100.0 * err, 2),
            "tolerance_pct": round(100.0 * budget_tol, 2),
            "grade": "PASS" if abs(err) <= budget_tol
                     else ("FAIL" if err > budget_tol else "WARN"),
        }
        grades["budget"] = report["budget"]["grade"]

    vals = list(grades.values())
    report["overall"] = ("FAIL" if "FAIL" in vals
                         else "WARN" if "WARN" in vals else "PASS")
    return report


def run(args: dict) -> dict:
    ob = bpy.data.objects.get(args.get("object", ""))
    if ob is None or ob.type != "MESH":
        return C.result_error(f"mesh object not found: {args.get('object')}")
    budget = args.get("budget") or {}
    unit = next((u for u in ("tris", "verts", "faces") if budget.get(u)), None)
    rep = measure(ob, budget=budget.get(unit) if unit else None, budget_unit=unit or "tris",
                  budget_tol=float(args.get("budget_tol", 0.05)),
                  evaluated=bool(args.get("evaluated", True)),
                  watertight=bool(args.get("watertight", False)),
                  thresholds=args.get("thresholds"))
    if args.get("project_dir"):
        rep["written"] = C.write_json(
            os.path.join(args["project_dir"], "reports", f"topology-{ob.name}.json"), rep)
    return C.result_ok(**rep)
