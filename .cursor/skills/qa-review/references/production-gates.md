# Production Gates

> Reference for: qa-review, blender-director
> Load when: running or reviewing gates G0–G8 in Production Mode

Gates turn the QA checklist into measured, repeatable checks. Each gate writes `reports/gate-<id>.json`; the runner is `production/scripts/validation/gates.py`, which compares metrics (produced by the Blender/Node scripts) against `output-spec.yaml → acceptance`.

## Status Values

| Status | Meaning |
|--------|---------|
| `pass` | Every metric with a threshold is within it |
| `fail` | At least one metric breaks a threshold → stage is redone or escalated |
| `needs_review` | Metrics recorded, a human decision is required (approval gates, or metrics without thresholds) |

| `missing` | The plan requires the gate and there is no result (shown by `summary`, fails G8) |

A stage is "done" only when its gate is `pass`, or `needs_review` and the user approved it. An approval holds the user's own words: `gates.py approve --project <dir> --gate G4a --quote "<what the user said>"`. Never write a quote the user did not say.

## Which Gates a Project Needs

`plan.yaml` decides, and the user approves it at G1:

- `route` says what the result is judged against: `source` (G0, G1), `reference` (G1, G1a, G2a), `brief` (G1, G1b, G1c, G1a, G2a).
- Every enabled stage adds the gates it names. Skin that bends (G4c) also needs G1d and G4d; with an animation stage, `motion-qa.json` and `deform-check.json` must exist and pass.
- `approve` refuses G4c and G5 while a measurement behind them is missing, failing, or about another version of the rig (`../../deformation-prep/references/motion-contract.md`). `scene: true` and `compare_pictures: true` (a mesh that has to match pictures) add the `qa-visual` agent.
- `motion_first: true` adds G1d and G1e; G4c and G4d may be skipped with that reason, but G5 then needs `flesh-fit.json` too, for every clip and on the skin that `deform-check` measured. Built from pictures or words with a rig or clips, and `motion_first` empty: G1 fails until the user was asked.
- A gate that makes no sense for the model is skipped in the open, with a reason: `gate: ["G4a n/a (rigid, no skin)", G4b]`. The gates of the route cannot be skipped.
- Changing the route, the strategy or the stages after G1 needs a new `gates.py plan` and a new approval.

## Accepting a Failure

A failing gate cannot be approved. Fix it, or let the user change the spec. When the user accepts it as it is: `gates.py waive --project <dir> --gate G2 --quote "<what the user said>"`. The waiver covers that one result; a new run of the gate is judged again. Works for gates, side reports (`motion-qa`, `deform-check`, `scene-contacts`, `stage-lock`) and QA agents, not for G1, G1a, G1b, G1c, G1d, G1e and G8.

## gate_id: Which Files Were Judged

`gates.py id --project <dir>` prints a checksum over every file in `output/`. G6 and G7 store the checksum of the file they measured. After any change in `output/`, G8 fails until G6, G7 and the QA verdicts are done again. Keep work files out of `output/`. An engine exporter that writes its own `gate-G6.json` includes `file_sha256` of the delivered file.

## Gate → Metrics → Producer

| Gate | Metrics written to `reports/gate-<id>.json` | Thresholds read from `output-spec.yaml` | Produced by |
|------|------------------------------------------------|----------------------------------------|-------------|
| G0 | import_ok, triangles, components_raw/welded, boundary_edges_welded, missing_images | — (issues listed in `input-spec.yaml`) | `production/scripts/blender/intake.py` |
| G1 | required_fields_missing, strategy_conflicts | required spec fields | `production/scripts/validation/gates.py plan` |
| G1a | parts, errors, unknown, parts_sha256 | — (contradictions inside `working/parts.json`) | `production/scripts/validation/gates.py parts` |
| G1b | errors, unknown, subject, brief_sha256 | — (`working/brief.json`) | `production/scripts/validation/gates.py brief` — `../../blender-director/references/route-brief.md` |
| G1c | options (picture, checksum), choice, brief_sha256 | — (the user picks) | `production/scripts/validation/gates.py blockout` |
| G1d | errors, limits_sha256, joints (range, basis), budgets; notes list estimates and changes since the last approval | — (`working/motion-limits.json`) | `production/scripts/validation/gates.py limits` — `../../deformation-prep/references/motion-contract.md` |
| G1e | errors, motion_sha256, clips (preview, checksum); notes list the order of the steps, rights, clips without a source | — (`working/motion.json`) | `production/scripts/validation/gates.py motion` — `../../blender-director/references/motion-first.md` |
| G2a | parts_missing, triangles, size, max_touch_gap, floating_pieces, parts_approved (+ per-part joint, size, centre in `assembly.json`) | `working/parts.json` → `tolerance`, `budget.triangles`, joint types | `production/scripts/blender/assembly_check.py` — `../../references/parts-list.md` |
| G2 | triangles, nonmanifold_edges, transforms_applied, components, silhouette_max_ratio / p95_m / max_m | `budgets.triangles` → `triangles_max`, `acceptance.G2.silhouette_max_dev` (fraction of source bbox diagonal) | `production/scripts/blender/mesh_metrics.py` (`gate: G2`, with `source`) |
| G2 + `topology` | zero_area_faces, inconsistent_normal_edges, nonmanifold_verts, loose_elements (max 0 by default); valence_irregular_pct, quad_angle_outlier_pct (checked when `*_max` given and the grade is not N/A); small_holes_per_1k (same, and only with `watertight: true`); open_boundary when `watertight: true`; topology_budget when an exact `budget` is exceeded; topology_args when the topology args are invalid; other topology WARN/FAIL listed in notes (qa-review grades them). Measured on the raw mesh like the other G2 counts unless `evaluated: true` | `acceptance.G2.*_max` | `mesh_metrics.py` with `topology: true` (or `topology_metrics.py` args) — `../../references/topology-metrics.md` |
| G3 | uv_layers, uv_overlap_ratio, uv_coverage, materials, maps_present, maps_empty | `acceptance.G3.uv_overlap_max`, `budgets.materials` → `materials_max`; empty maps always fail | `production/scripts/blender/mesh_metrics.py` (`gate: G3`, with the `bake_maps.py` result as `bake`) |
| G4a | joints_checked, joints_failing (+ per-joint rings, tri_ratio, poles in `joint-report.json`) | joint rules from the category preset | `production/scripts/blender/joint_analysis.py` |
| G4b | unweighted_verts, max_influences_found, verts_over_max_influences, unnormalized_verts | `budgets.max_influences` | `production/scripts/blender/skin_weights.py` (`mode: check`) |
| G4c | per-joint volume_loss, pinch, stretch_max, self_intersections, worst_frame | `acceptance.G4c.*`, else built in | `production/scripts/blender/rom_test.py` |
| G4d | poses, failing, per kind (ends, poses, random, hunt): fold and sharp length, intersections, gap, stretch, squash; sheet | `motion-limits.json → thresholds`, else built in | `production/scripts/blender/pose_stress.py` |
| G5 | clips (duration, loop seam, foot slide), missing; similarity to source is a user decision | `acceptance.G5.*`, else built in | `production/scripts/blender/anim_check.py` |
| G6 | validator_errors, validator_warnings, extensions_used, animation_count, skin_count, total_triangles | `acceptance.G6.validator_errors_max` | `production/scripts/node/validate_gltf.mjs` |
| G7 | bytes, file_size_mb, draw_calls, triangles, textures, load_ms, clips, max_vertex_dev_m, rest_match_max_m, page_errors | `acceptance.G7.*` | `production/scripts/validation/runtime_check.mjs` |
| G8 | input_checksums_ok, gates_required, gates_not_ok, gates_skipped, problems, verdicts, gate_id, report_complete | — | `production/scripts/validation/gates.py final` (exit code 1 when it fails) |

A threshold left `null` in the spec is never filled in by the agent: the metric is recorded and the gate is `needs_review`, so the user decides. Exception: G4c, G4d, G5 and the skin report have built-in limits (`production/scripts/validation/motion_rules.py`), because folded or crossing skin is a fault in every project.

## Review Rules

- Visual gates (G2 silhouette, G3 bake, G4a, G4c, G4d, G5) attach screenshots or sheets; no visual claim without an image.
- Never relax a threshold to make a gate pass; ask the user to change the spec instead and record it.
- Re-run the gate after every fix; the scripts keep the previous gate JSON as `gate-<id>.<n>.json`.

The delivery verdict comes from the QA agents (`adversarial-review.md`): `reports/qa-<agent>.json`. The classic verdict (`qa-verdict-template.md`) stays for work outside Production Mode.
