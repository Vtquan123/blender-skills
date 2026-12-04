# Topology Metrics (Measured Topology Gate)

> `production/scripts/blender/topology_metrics.py` (standalone) or `mesh_metrics.py` with `topology: true` (gate G2).
> Metric set adapted from how artist-mesh research scores topology (Kiln, arXiv 2611.37349).

Geometry can match the source while topology is still broken (degenerate faces, mixed winding, tiny holes, pole clutter). Measure it with numbers instead of eyeballing a wireframe.

## Run It

Through the MCP (`execute_blender_code`):

```python
import runpy
topo = runpy.run_path("<repo>/production/scripts/blender/topology_metrics.py")["run"]
print(topo({"object": "SM_Asset", "watertight": False,
            "budget": {"tris": 3000}, "budget_tol": 0.05}))
```

| Arg | Default | Meaning |
|-----|---------|---------|
| `object` | — | Mesh object |
| `budget` | none | `{"tris": N}` / `{"verts": N}` / `{"faces": N}`: **only when the brief or spec gives an exact target count** |
| `budget_tol` | 0.05 | Allowed relative error on that target |
| `watertight` | false | Closed / 3D-print assets: any open boundary edge fails |
| `evaluated` | true | Measure with modifiers applied; `false` = raw cage |
| `thresholds` | defaults below | `{metric: [warn_above, fail_above]}` per project |
| `project_dir` | none | Write `reports/topology-<object>.json` |

In Production Mode, pass `topology: true` (or the same args as a dict) to `mesh_metrics.py` with `gate: G2`: see `../qa-review/references/production-gates.md`.

## Metrics and Default Grades

| Metric | Meaning | WARN above | FAIL above |
|--------|---------|-----------|-----------|
| `nonmanifold_edge_pct` | Edges with 0 or > 2 faces, % of all edges | 0 | 0 |
| `zero_area_faces` | Degenerate faces (area ≈ 0 relative to object size) | 0 | 0 |
| `inconsistent_normal_edges` | Shared edges where neighbouring faces wind opposite ways | 0 | 0 |
| `loose_elements` | Loose vertices + wire edges | 0 | 0 |
| `small_holes_per_1k` | Open boundary loops of ≤ 8 edges per 1,000 faces | 0 | 0.5 |
| `valence_irregular_pct` | Interior vertices with valence ≠ 4 (quad-dominant) or ≠ 6 (tri-dominant) | 15 % | 30 % |
| `quad_angle_outlier_pct` | Quad corners outside 30°–150° | 2 % | 5 % |
| `ngon_pct` | Faces with > 4 sides | 0 % | 2 % |
| `budget` | Relative error vs the exact target | under by > tol | over by > tol |

The 30°–150° corner range and the metric families come from the paper; the WARN/FAIL numbers are starting defaults for this pack, not research values. Tighten valence for hero deforming meshes; loosen it for hard-surface props where poles sit at corners.

## Reading the Results

- FAIL on non-manifold, zero-area faces, inconsistent normals, loose elements, or open boundary on a watertight asset → **Blocker** (breaks export, baking, booleans, printing).
- High `valence_irregular_pct` → check `valence_histogram`: many 3s and 5s means messy flow; 6+ on a quad mesh means stars.
- High `quad_angle_outlier_pct` → skinny or folded quads; they shade and deform badly.
- `small_holes_per_1k` > 0 on a closed asset → select non-manifold in Edit Mode to find them, or run `mesh_cleanup.py` with the `holes` step.
- Passing numbers do not prove good edge flow for rigging: joint loops are still checked by `joint_analysis.py` (gate G4a).

## Exact Budget Targets

Tier budgets stay soft (`../blender-modeler/references/mesh-cleanup.md`). When the brief or spec sets an **exact** count (a marketplace limit, an engine slot, a client number):

- Over by more than `budget_tol` (default ±5 %) → FAIL.
- Under by more than `budget_tol` → WARN: spare budget; confirm the silhouette does not need it.
- Report `target`, `actual` and `rel_error_pct` together.
- `autoremesh.py` lands within ±20 % (`fit_target`); bring the result to the exact target afterwards (guarded decimate in `mesh_cleanup.py`, or loop removal/addition by hand) and measure again.

## Compare Before / After

Run the report before and after any cleanup, retopo, decimate, or local edit. Accept a fix only when the targeted metric improves and no other metric gets worse.
