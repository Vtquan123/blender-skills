# Topology Metrics (Measured Topology Gate)

> `production/scripts/blender/topology_metrics.py` (standalone) or `mesh_metrics.py` with `topology: true` (gate G2).
> Definitions follow Kiln (arXiv 2611.37349, Sec. A.3–A.4); this pack's additions are marked [ext].

Geometry can match the source while topology is still broken (degenerate faces, mixed winding, tiny holes, pole clutter). Measure it with numbers instead of eyeballing a wireframe.

## Run It

Through the MCP (`execute_blender_code`), load the script with runpy so it finds its helpers:

```python
import runpy
topo = runpy.run_path("<repo>/production/scripts/blender/topology_metrics.py")["run"]
print(topo({"object": "SM_Asset", "profile": "print",
            "budget": {"tris": 3000}, "budget_tol": 0.05}))
```

## Pick a Profile for the Kind of Model

Defects that break export, baking, or printing are gated at 0 in every profile: non-manifold edges and vertices, zero-area faces, inconsistent normals, and loose elements. Profiles only change the edge-flow gates (pole density, quad angles, n-gons), which depend on what the mesh is for, and whether the mesh must be closed. **INFO** means the metric is measured and reported but never graded WARN or FAIL.

| `profile` | Use for | Valence WARN / FAIL | Quad angles WARN / FAIL | N-gons WARN / FAIL | `watertight` default |
|-----------|---------|--------------------|------------------------|-------------------|----------------------|
| `default` | General assets | 15 / 30 % | 2 / 5 % | 0 / 2 % | false |
| `print` | 3D-print models of any style | INFO | INFO | INFO | **true** |
| `lowpoly` | Stylized or decimated game low poly, PSX, faceted looks | 35 / 50 % | 5 / 10 % | 0 / 2 % | false |
| `deform` | Characters and creatures to be rigged | 10 / 20 % | 1 / 3 % | 0 / 2 % | false |
| `hard_surface` | Props, vehicles, weapons (poles at corners and bevels) | 25 / 40 % | 2 / 5 % | 0 / 2 % | false |
| `scan_raw` | Raw scans and AI-generated meshes before cleanup | INFO | INFO | INFO | false |

Quad angles are graded N/A when the mesh has fewer than 20 quads, because a handful of quads makes the percentage noise.

- Choose the profile from the brief or the asset type. When in doubt, use `default`.
- Explicit `watertight` and `thresholds` override the profile. The report echoes `profile`, `watertight`, and the effective `thresholds`.
- Calibration:
  - `default` comes from the paper's triangle-mesh Tab. 1 (see below).
  - `print` comes from a field test on 12 finished, printable models: organic decimated animals and dinosaurs, hard-surface low-poly planters and pen holders, and flat reliefs. They scored 10–88 % valence irregularity, up to 31 % n-gons, and up to 33 % quad-angle outliers. None of that affects printing, so `print` grades edge flow INFO.
  - The same test found real defects that `print` still fails on: degenerate triangles in a relief, and holes and non-manifold geometry in raw AI meshes.
  - `lowpoly` reuses the 35/50 % valence gate measured on decimated models. The other profiles are starting points. Tune them per project.

| Arg | Default | Meaning |
|-----|---------|---------|
| `object` | — | Mesh object (Object or Edit Mode) |
| `profile` | `default` | Threshold set for the kind of model: `default`, `print`, `lowpoly`, `deform`, `hard_surface`, `scan_raw` (table above) |
| `budget` | none | Exactly one of `{"tris": N}` / `{"verts": N}` / `{"faces": N}`, N a positive integer: **only when the brief or spec gives an exact target count**. `verts` counts vertices used by faces, like the paper's V_out |
| `budget_tol` | 0.05 | Allowed relative error on that target |
| `watertight` | from profile | Closed / 3D-print assets: open boundary and small holes FAIL. Otherwise small holes are at most WARN (leaf cards, open pipes, planes). `true` for `print`, `false` for the other profiles |
| `evaluated` | true | Measure with modifiers applied; `false` = raw cage. Objects created earlier in the same script are evaluated too; an object the view layer does not evaluate (other scene, excluded or hidden collection) is measured raw, with a note |
| `min_faces_valence` | 50 | Below this face count valence is reported but graded N/A: a 6-face cube has no regular vertex and is still a good low-poly asset |
| `thresholds` | from profile | `{metric: [warn_above, fail_above]}` (warn ≤ fail) or `{metric: fail_above}`, applied on top of the profile; unknown keys are an error |
| `project_dir` | none | Write `reports/topology-<object>.json` |

In Production Mode, pass `topology: true` (or the same args as a dict) to `mesh_metrics.py` with `gate: G2`. There it measures the raw mesh by default (`evaluated: false`), like the other G2 counts. G2 gates non-manifold vertices, zero-area faces, inconsistent normals and loose elements (max 0), open boundary and an exceeded exact budget. It also gates valence, quad angles and small holes when you set their `*_max`, except where the grade is N/A, or for small holes when `watertight` is false. Other topology grades go to the gate's notes; qa-review still grades them. Bad topology args fail the gate as `topology_args` without losing the other results. See `../qa-review/references/production-gates.md`.

## Metrics, Definitions and Default Grades

| Metric | Definition | WARN above | FAIL above |
|--------|-----------|-----------|-----------|
| `nonmanifold_edge_pct` | Paper NM%: edges with **more than two** faces, % of all edges | 0 | 0 |
| `nonmanifold_verts` | [ext] Vertices whose faces form more than one fan: bow-ties, shells or holes touching at a point. Wire edges are ignored here (they count as loose) | 0 | 0 |
| `zero_area_faces` | Paper ZF: area < 1e-12 on the normalized mesh (this pack scales the longest bounding-box side to 2; the paper evaluates normalized meshes, A.1, without restating the frame in A.3); [ext] also slivers with area ≤ 1e-6 × longest edge² (aspect ratio above about 5·10⁵ : 1, off-axis near-collinear faces that float noise keeps just above zero) | 0 | 0 |
| `inconsistent_normal_edges` | [ext] Manifold edges whose two faces wind the same way | 0 | 0 |
| `loose_elements` | [ext] Loose vertices + wire edges (edges without faces) | 0 | 0 |
| `small_holes_per_1k` | Paper SL/1k: isolated boundary components of 3–8 vertices, every vertex on exactly two boundary edges, per 1,000 faces | 0 | 0 (watertight only) |
| `valence_irregular_pct` | Paper Val. irr.: non-isolated vertices with \|valence − 6\| ≥ 2; [ext] quad-dominant meshes use \|valence − 4\| ≥ 2 | 15 % | 30 % |
| `quad_angle_outlier_pct` | Paper AngOut%: quad corners outside [30°, 150°]; triangles and n-gons excluded | 2 % | 5 % |
| `ngon_pct` | [ext] Faces with more than 4 sides | 0 % | 2 % |
| `budget` | Relative error vs the exact target (paper S5%, Sec. A.4: within 5 %, symmetric); [ext] grading is asymmetric | under by > tol | over by > tol |

The WARN/FAIL numbers above are the `default` profile. Its valence gate is calibrated on triangle meshes against the paper's Tab. 1: Kiln scores 11.3 % (PASS), TreeMeshGPT and DeepMesh 19.7–22.4 % (WARN), FastMesh 80.4 % (FAIL). The quad target (|d − 4| ≥ 2) reuses the same numbers without calibration. Tighten valence for hero deforming meshes and loosen it for hard-surface props where poles sit at corners.

Holes that share a vertex are not "small loops" under the paper's definition (their shared vertex sits on four boundary edges). They show up as `nonmanifold_verts`, so they are still caught.

**Cross-checking with Blender:** Select → Select All by Trait → Non Manifold matches `counts.nonmanifold_edges` (with only Multiple Faces ticked) and `counts.boundary_edges` (with only Boundaries ticked). Its Vertices option selects more than `nonmanifold_verts` does, because it also selects every vertex on a non-manifold edge. This pack counts those through `nonmanifold_edge_pct` instead. On a real AI-generated mesh, Blender selected 19 vertices where `nonmanifold_verts` was 1, and the 15 non-manifold edges and 50 boundary edges matched exactly.

## Reading the Results

- FAIL on non-manifold edges or vertices, zero-area faces, inconsistent normals, loose elements, or open boundary on a watertight asset → **Blocker**: these break export, baking, booleans, and 3D printing.
- High `valence_irregular_pct` → check `valence_histogram`: many 3s and 5s on a tri mesh, or 2s and 6+ on a quad mesh, mean messy flow or stars.
- High `quad_angle_outlier_pct` → skinny or folded quads that shade and deform badly.
- `small_holes_per_1k` WARN on an open asset → confirm the openings are intended; on a closed asset, set `watertight: true` and fix them (select non-manifold in Edit Mode, or `mesh_cleanup.py` with the `holes` step).
- Read `notes`: valence skipped on tiny meshes, small holes capped at WARN, modifiers ignored.
- Passing numbers do not prove good edge flow for rigging. Joint loops are still checked by `joint_analysis.py` (gate G4a).

## Exact Budget Targets

Tier budgets stay soft (`../blender-modeler/references/mesh-cleanup.md`). When the brief or spec sets an **exact** count (a marketplace limit, an engine slot, a client number):

- Over by more than `budget_tol` (default ±5 %) → FAIL. In G2 this appears as `topology_budget`.
- Under by more than `budget_tol` → WARN: spare budget; confirm the silhouette does not need it.
- Report `target`, `actual` and `rel_error_pct` together.
- `autoremesh.py` lands within ±20 % (`fit_target`). Bring the result to the exact target afterwards (guarded decimate in `mesh_cleanup.py`, or loop removal/addition by hand) and measure again.

## Compare Before / After

Run the report before and after any cleanup, retopo, decimate, or local edit. Accept a fix only when the targeted metric improves and no other metric gets worse.
