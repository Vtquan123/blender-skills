"""Topology metrics with PASS / WARN / FAIL grades — a measured topology gate.

Definitions follow Kiln (arXiv 2611.37349, Sec. A.3–A.4) where the paper defines the metric; the
pack's additions are marked [ext]. Geometry can match the source while topology is broken, so
topology gets its own numbers. Guide: `.claude/skills/references/topology-metrics.md`.

    nonmanifold_edge_pct   edges incident to MORE than two faces, % of all edges (paper NM%)
    nonmanifold_verts      [ext] vertices whose faces form more than one fan (bow-ties, holes or
                           shells touching at a point); wire edges are ignored here (see loose)
    zero_area_faces        paper ZF: area < 1e-12 on the normalized mesh (longest bbox side scaled
                           to 2; the paper evaluates normalized meshes, A.1); [ext] also
                           slivers with area <= 1e-6 * longest_edge^2 (off-axis near-collinear faces
                           that float noise keeps just above zero)
    inconsistent_normal_edges [ext] manifold edges whose two faces wind the same way
    loose_elements         [ext] loose vertices + wire edges (edges with no face)
    small_holes_per_1k     paper SL/1k: isolated components of the boundary-edge graph with 3–8
                           vertices, every vertex of boundary degree 2, per 1,000 faces
    valence_irregular_pct  paper Val. irr.: non-isolated vertices with |valence - 6| >= 2, % ;
                           [ext] quad-dominant meshes use |valence - 4| >= 2
    quad_angle_outlier_pct paper AngOut%: corners of quads outside [30, 150] deg; other faces excluded
    ngon_pct               [ext] faces with more than 4 sides, %

args:
    object       (str, required)  mesh object
    profile      (str, "default") threshold set for the kind of model (see PROFILES):
                                  default | print | lowpoly | deform | hard_surface | scan_raw.
                                  print and scan_raw grade edge-flow metrics (valence, quad angles,
                                  n-gons) INFO: reported, never WARN/FAIL
    budget       (dict, optional) exactly one of {"tris": N} | {"verts": N} | {"faces": N}, N a positive
                                  integer; "verts" counts vertices used by faces, like the paper's V_out
    budget_tol   (float, 0.05)    allowed relative error (paper S5%, Sec. A.4: within 5 %);
                                  [ext] over -> FAIL, under -> WARN (the paper's metric is symmetric)
    watertight   (bool, profile)  closed / 3D-print assets: open boundary and small holes FAIL;
                                  otherwise small holes are at most WARN (leaf cards, open pipes).
                                  Default comes from the profile (true for print, else false)
    evaluated    (bool, True)     measure with modifiers applied (False: the raw cage)
    min_faces_valence (int, 50)   below this many faces valence is reported but graded N/A
                                  (a 6-face cube has no regular vertex and is still a good asset)
    thresholds   (dict, optional) {metric: [warn_above, fail_above]} (warn <= fail) or {metric: fail_above};
                                  applied on top of the profile
    project_dir  (str, optional)  write reports/topology-<object>.json

returns: counts, valence_target, valence_histogram, metrics, grades, budget (when given), notes, overall.
WARN/FAIL numbers are this pack's defaults. The valence gate is calibrated on triangle meshes against
the paper's Tab. 1 (Kiln val. irr. 11.3 %, baselines 19.7–80.4 %); the quad target reuses it
uncalibrated. Tune them per project.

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

DEFAULT_THRESHOLDS = {
    # metric: (warn_above, fail_above)
    "nonmanifold_edge_pct": (0.0, 0.0),
    "nonmanifold_verts": (0, 0),
    "zero_area_faces": (0, 0),
    "inconsistent_normal_edges": (0, 0),
    "loose_elements": (0, 0),
    "small_holes_per_1k": (0.0, 0.0),        # FAIL only when watertight; otherwise capped at WARN
    "valence_irregular_pct": (15.0, 30.0),
    "quad_angle_outlier_pct": (2.0, 5.0),
    "ngon_pct": (0.0, 2.0),
}

# Per-model threshold sets: (overrides of DEFAULT_THRESHOLDS, default for watertight, advisory
# metrics, purpose). Advisory metrics are measured and reported but graded INFO (never WARN/FAIL).
# Defects that break export or printing are gated at 0 in every profile.
FLOW_METRICS = frozenset({"valence_irregular_pct", "quad_angle_outlier_pct", "ngon_pct"})
PROFILES = {
    "default": ({}, False, frozenset(),
                "general assets; valence gate calibrated on Kiln Tab. 1 triangle meshes"),
    "print": ({"valence_irregular_pct": (35.0, 50.0)}, True, FLOW_METRICS,
              "3D-print models: watertight by default; edge flow (poles, quad angles, n-gons) does not "
              "affect printing, so it is advisory. Field test: 12 finished print models (organic "
              "decimated, hard-surface low poly, reliefs) had 10-88 % valence irregularity"),
    "lowpoly": ({"valence_irregular_pct": (35.0, 50.0), "quad_angle_outlier_pct": (5.0, 10.0)}, False,
                frozenset(), "stylized / decimated game low poly, PSX, faceted looks"),
    "deform": ({"valence_irregular_pct": (10.0, 20.0), "quad_angle_outlier_pct": (1.0, 3.0)}, False,
               frozenset(), "characters and creatures to be rigged: clean flow and square quads matter"),
    "hard_surface": ({"valence_irregular_pct": (25.0, 40.0)}, False, frozenset(),
                     "props, vehicles, weapons: poles expected at corners and bevels"),
    "scan_raw": ({"valence_irregular_pct": (30.0, 60.0)}, False, FLOW_METRICS,
                 "raw scans / AI-generated meshes before cleanup: measure defects, not flow"),
}
MIN_QUADS_ANGLE = 20   # fewer quads than this: quad angle outliers are graded N/A (too few corners)

SMALL_LOOP_VERTS = (3, 8)
ANGLE_MIN, ANGLE_MAX = 30.0, 150.0
ZF_NORMALIZED_AREA = 1e-12
SLIVER_RATIO = 1e-6


def _small_loops(bm) -> int:
    """Paper SL: isolated boundary-edge components of 3–8 verts, every vert boundary degree 2."""
    bedges = [e for e in bm.edges if len(e.link_faces) == 1]
    deg = {}
    for e in bedges:
        for v in e.verts:
            deg[v] = deg.get(v, 0) + 1
    seen, count = set(), 0
    for start in deg:
        if start in seen:
            continue
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            v = stack.pop()
            comp.append(v)
            for e in v.link_edges:
                if len(e.link_faces) == 1:
                    o = e.other_vert(v)
                    if o not in seen:
                        seen.add(o)
                        stack.append(o)
        if SMALL_LOOP_VERTS[0] <= len(comp) <= SMALL_LOOP_VERTS[1] and all(deg[v] == 2 for v in comp):
            count += 1
    return count


def _grade(value, warn, fail):
    if value > fail:
        return "FAIL"
    if value > warn:
        return "WARN"
    return "PASS"


def _thresholds(user, profile="default") -> dict:
    if profile not in PROFILES:
        raise ValueError(f"unknown profile '{profile}'; valid: {', '.join(PROFILES)}")
    th = dict(DEFAULT_THRESHOLDS)
    th.update(PROFILES[profile][0])
    for k, v in (user or {}).items():
        if k not in DEFAULT_THRESHOLDS:
            raise ValueError(f"unknown threshold '{k}'; valid: {', '.join(DEFAULT_THRESHOLDS)}")
        if isinstance(v, (int, float)):
            th[k] = (float(v), float(v))
        else:
            w, f = v
            if float(w) > float(f):
                raise ValueError(f"threshold '{k}': warn_above {w} is greater than fail_above {f}")
            th[k] = (float(w), float(f))
    return th


def _bmesh_for(obj, evaluated, notes):
    if obj.mode == "EDIT":
        obj.update_from_editmode()
    bm = bmesh.new()
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()   # also evaluates objects linked in this script
        eo = obj.evaluated_get(dg)
        if eo.as_pointer() != obj.as_pointer():
            me = eo.to_mesh()
            bm.from_mesh(me)
            eo.to_mesh_clear()
            return bm
        notes.append("object is not evaluated in the active view layer (other scene, excluded or "
                     "hidden collection): measured the raw mesh, modifiers ignored")
    bm.from_mesh(obj.data)
    return bm


def _nonmanifold_vert(v) -> bool:
    """Faces around v form more than one fan (connected through edges at v that faces share)."""
    faces = list(v.link_faces)
    if len(faces) < 2:
        return False
    seen, stack = {faces[0]}, [faces[0]]
    while stack:
        f = stack.pop()
        for e in f.edges:
            if v in e.verts:
                for g in e.link_faces:
                    if g not in seen:
                        seen.add(g)
                        stack.append(g)
    return len(seen) != len(faces)


def measure(obj, budget=None, budget_unit="tris", budget_tol=0.05, evaluated=True,
            watertight=None, thresholds=None, min_faces_valence=50, profile="default") -> dict:
    """Topology metrics + PASS/WARN/FAIL grades for one mesh object (see module doc)."""
    th = _thresholds(thresholds, profile)
    if watertight is None:
        watertight = PROFILES[profile][1]
    notes = []
    bm = _bmesh_for(obj, evaluated, notes)

    nv, ne, nf = len(bm.verts), len(bm.edges), len(bm.faces)
    tris = sum(len(f.verts) - 2 for f in bm.faces)
    n_tri = sum(1 for f in bm.faces if len(f.verts) == 3)
    n_quad = sum(1 for f in bm.faces if len(f.verts) == 4)
    n_ngon = nf - n_tri - n_quad

    nm_edges = sum(1 for e in bm.edges if len(e.link_faces) > 2)
    boundary_edges = sum(1 for e in bm.edges if len(e.link_faces) == 1)
    wire_edges = sum(1 for e in bm.edges if not e.link_faces)
    loose_verts = sum(1 for v in bm.verts if not v.link_edges)
    nm_verts = sum(1 for v in bm.verts if _nonmanifold_vert(v))
    face_verts = sum(1 for v in bm.verts if v.link_faces)
    inconsistent = sum(1 for e in bm.edges if len(e.link_faces) == 2 and not e.is_contiguous)

    # Zero-area: paper criterion on the mesh scaled to [-1, 1]^3, plus relative slivers.
    if nv:
        lo = [min(v.co[i] for v in bm.verts) for i in range(3)]
        hi = [max(v.co[i] for v in bm.verts) for i in range(3)]
        extent = max(h - l for h, l in zip(hi, lo)) or 1.0
    else:
        extent = 1.0
    scale2 = (2.0 / extent) ** 2
    zero_area = 0
    for f in bm.faces:
        a = f.calc_area()
        longest = max(e.calc_length() for e in f.edges)
        if a * scale2 < ZF_NORMALIZED_AREA or a <= SLIVER_RATIO * longest * longest:
            zero_area += 1

    # Valence over non-isolated vertices (paper: |d - 6| >= 2).
    quad_dominant = nf > 0 and n_quad / nf >= 0.5
    target_val = 4 if quad_dominant else 6
    active = [v for v in bm.verts if v.link_edges]
    irregular = sum(1 for v in active if abs(len(v.link_edges) - target_val) >= 2)
    val_hist = {}
    for v in active:
        k = len(v.link_edges)
        val_hist[k] = val_hist.get(k, 0) + 1

    small_loops = _small_loops(bm)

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
        "nonmanifold_verts": nm_verts,
        "zero_area_faces": zero_area,
        "inconsistent_normal_edges": inconsistent,
        "loose_elements": loose_verts + wire_edges,
        "small_holes_per_1k": round(1000.0 * small_loops / nf, 3) if nf else 0.0,
        "valence_irregular_pct": round(100.0 * irregular / len(active), 2) if active else 0.0,
        "quad_angle_outlier_pct": round(100.0 * out / corners, 2) if corners else 0.0,
        "ngon_pct": round(100.0 * n_ngon / nf, 2) if nf else 0.0,
    }
    grades = {k: _grade(v, *th[k]) for k, v in m.items()}
    if n_quad < MIN_QUADS_ANGLE:
        grades["quad_angle_outlier_pct"] = "N/A"
        if n_quad:
            notes.append(f"quad angles not graded below {MIN_QUADS_ANGLE} quads ({n_quad} found)")
    if nf < min_faces_valence:
        grades["valence_irregular_pct"] = "N/A"
        notes.append(f"valence not graded below {min_faces_valence} faces")
    if not watertight and grades["small_holes_per_1k"] == "FAIL":
        grades["small_holes_per_1k"] = "WARN"
        notes.append("small open loops found; graded WARN because watertight is false (intended openings?)")
    for k in PROFILES[profile][2]:
        if grades.get(k) not in ("N/A", None):
            grades[k] = "INFO"
    if watertight:
        grades["open_boundary"] = "FAIL" if boundary_edges else "PASS"

    report = {
        "object": obj.name,
        "profile": profile,
        "watertight": bool(watertight),
        "thresholds": {k: list(v) for k, v in th.items()},
        "counts": {"verts": nv, "edges": ne, "faces": nf, "tris": tris,
                   "tri_faces": n_tri, "quad_faces": n_quad, "ngon_faces": n_ngon,
                   "boundary_edges": boundary_edges, "small_loops": small_loops,
                   "nonmanifold_edges": nm_edges, "wire_edges": wire_edges},
        "evaluated": bool(evaluated),
        "valence_target": target_val,
        "valence_histogram": dict(sorted(val_hist.items())),
        "metrics": m,
        "grades": grades,
        "notes": notes,
    }

    if budget:
        actual = {"tris": tris, "verts": face_verts, "faces": nf}[budget_unit]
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


def parse_budget(budget):
    """{"tris": N} -> ("tris", N). Raises ValueError on several units or a non-positive count."""
    if budget is None or budget == {}:
        return None, None
    if not isinstance(budget, dict):
        raise ValueError('budget must be a dict like {"tris": 3000}')
    units = [u for u in ("tris", "verts", "faces") if budget.get(u) is not None]
    extra = set(budget) - {"tris", "verts", "faces"}
    if len(units) != 1 or extra:
        raise ValueError('budget takes exactly one of "tris", "verts", "faces"')
    raw = budget[units[0]]
    if isinstance(raw, bool):
        raise ValueError("budget count must be a positive integer")
    try:
        n = float(raw)
    except (TypeError, ValueError):
        raise ValueError("budget count must be a positive integer") from None
    if n <= 0 or n != int(n):
        raise ValueError("budget count must be a positive integer")
    return units[0], int(n)


def run(args: dict) -> dict:
    ob = bpy.data.objects.get(args.get("object", ""))
    if ob is None or ob.type != "MESH":
        return C.result_error(f"mesh object not found: {args.get('object')}")
    try:
        unit, target = parse_budget(args.get("budget"))
        rep = measure(ob, budget=target, budget_unit=unit or "tris",
                      budget_tol=float(args.get("budget_tol", 0.05)),
                      evaluated=bool(args.get("evaluated", True)),
                      watertight=None if args.get("watertight") is None else bool(args["watertight"]),
                      thresholds=args.get("thresholds"),
                      min_faces_valence=int(args.get("min_faces_valence", 50)),
                      profile=args.get("profile", "default"))
    except (ValueError, TypeError) as exc:
        return C.result_error(str(exc))
    if args.get("project_dir"):
        rep["written"] = C.write_json(
            os.path.join(args["project_dir"], "reports", f"topology-{ob.name}.json"), rep)
    return C.result_ok(**rep)
