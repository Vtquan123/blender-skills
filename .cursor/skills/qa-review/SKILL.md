---
name: qa-review
description: Production QA gate for Blender assets using viewport screenshots, validation checklists, naming audits, and ship/no-ship verdicts via MCP.
license: MIT
metadata:
  author: https://github.com/arjun988
  version: "1.3.0"
  domain: blender
  role: specialist
  triggers: QA, quality assurance, review, validation, checklist, screenshot review, ship check, art review, quality gate, gate report
  related-skills: asset-optimization, export-pipeline, blender-director, lookdev, web-export, deformation-prep
---

# QA Review

Screenshot-backed review. Checklist gate. Explicit ship / no-ship.

## When to Use

- Before export or handoff
- After major modeling/lookdev milestones
- Reference-match final compare
- Periodic scene health checks
- Production Mode gates G0–G8 (automated metrics + approvals)

## Automated Gates (Production Mode)

Each stage ends with a gate that compares measured metrics with `output-spec.yaml → acceptance` and writes `reports/gate-<id>.json` (`pass` / `fail` / `needs_review`). Approval gates (G1, G4a, G4c by default) need an explicit user decision recorded in the JSON. Gate list, metrics and producers: `references/production-gates.md`.

## Independent Review (Production Mode, before every delivery)

The verdict that counts at G8 does not come from the builder. Run the QA agents `qa-visual` and `qa-motion` where they apply, then always `qa-adversary`, a reviewer that looks for reasons not to ship and measures the delivered files again: `references/adversarial-review.md`. Outside Production Mode, offer it for hero assets and client work.

## Workflow

```
Gather brief budgets → Screenshot key angles → Run checklists
  → List defects (severity) → Fix or reject → Re-verify → Verdict
```

## Required Screenshots

1. 3/4 hero angle
2. Ortho or profile if proportion-critical
3. Wireframe or poly overview (optional but useful)
4. Material/light beauty
5. Vs reference (if reference task)

Use the MCP viewport screenshot (`get_screenshot_of_area_as_image`, `VIEW_3D`) when connected; frame first with `jump_to_view3d_object_by_name`.

When the user reviews, prefer the review viewer over screenshots: `review_notes.py` publishes the model to a local three.js page where the user clicks and pins notes; each note comes back as Blender data (object, rest/posed point, vertex indices, skin weights, Blender frame, camera) — `references/review-notes.md`. At every visual gate (G4a, G4c, G5, delivery) the agent first checks the model in the viewer itself (surface modes, weights per joint bone, clip frames at key poses and motion-QA marks, close-ups) and records what it finds as `author: "agent"` notes, then asks the user whether to open the viewer for them (`../blender-director/references/production-mode.md` §7a).

## Topology Metrics (every mesh asset)

Run `production/scripts/blender/topology_metrics.py` on each mesh being shipped (in Production Mode: `mesh_metrics.py` with `gate: G2` and `topology: true`); guide `../references/topology-metrics.md`. Pick `profile` from the asset type: `print` (closed by default), `lowpoly`, `deform` (rigged characters and creatures), `hard_surface`, `scan_raw`, or `default`. Pass `watertight: true` for other closed assets. Screenshots show shape; metrics show what screenshots hide (degenerate faces, mixed winding, tiny holes, budget drift).

Grades → severity:
- FAIL on non-manifold edges or vertices, zero-area faces, inconsistent normals, loose elements, or on open boundary / small holes of a watertight asset → **Blocker**
- Exact budget over by > 5 % → **Blocker** if far over, otherwise **Major**
- FAIL on valence irregularity, quad angle outliers, n-gons → **Major**
- Any WARN → **Minor**, or **Note** when the brief explains it (e.g. intended openings on leaf cards or pipes)
- N/A (valence on meshes under 50 faces, quad angles with fewer than 20 quads) or INFO (edge flow under `print` / `scan_raw`) → not a defect

G2 gates only the hard topology metrics (and the soft ones a project sets `*_max` for). The severities above apply to the full topology report, so a G2 pass with a FAIL in its notes (n-gons, say) is still a Major in QA.

If the asset has several parts or loose pieces, run `production/scripts/blender/assembly_check.py`: with `project_dir` when a parts list exists, otherwise with `objects` (`../references/parts-list.md`). A part or piece that floats, or sinks into another where the joint does not allow it → **Blocker**; size or position outside the tolerance → **Major**. Separate pieces that are meant to be loose are not a defect; say so in the verdict.

If the asset was edited after an approval, also run `local_edit_guard.py mode: verify` (`../references/local-edit-protocol.md`). A FAIL there is a **Blocker**: approved geometry changed or the seam is open.

## Scene Contacts (scenes with several objects)

Run `production/scripts/blender/scene_contacts.py`; guide `../references/scene-contacts.md`. It finds objects that cut into each other, sit inside each other, or hang in the air, which screenshots from a few angles hide. It looks at the whole scene; the parts of one asset are checked by `assembly_check.py` above.

- FAIL intersection or `floating` group → **Major**; fix it, or add the pair to `allow` and state why it is intended
- WARN intersection → **Minor** or intended contact
- `unsupported` → look at each: normal for lamps, pictures and swings
- `crossings` (leaf through leaf) → **Note**

## Checklists (load as needed)

- `../references/validation-checklist.md`
- `../references/visual-match-checklist.md` (reference tasks)
- `../references/naming-conventions.md`
- `../references/polycount-budgets.md`
- `../references/topology-metrics.md`

For reference tasks, measure the outline with `reference_compare.py` and have the look judged by someone who did not build it (`../references/reference-image-match.md` → Phase 6). A verdict on your own build is a self-check: say so.

## Defect Severity

| Level | Meaning |
|-------|---------|
| Blocker | Wrong scale, broken normals, fails budget badly |
| Major | Silhouette/readability issues, bad pivots |
| Minor | Naming, minor shading, small gaps |
| Note | Optional polish |

## Verdict Template

```markdown
## QA Verdict: [Asset]

**Result:** SHIP / SHIP WITH NOTES / NO-SHIP
**Budgets:** [tris/textures] vs target (error % when the target is exact)
**Topology:** overall [PASS/WARN/FAIL]; NM% [x], zero-area [n], inconsistent normals [n], holes/1k [x], valence irregular [x%], quad angle outliers [x%]
**Local edit guard:** [PASS/FAIL/not applicable]
**Scene contacts:** [fail / warn / allowed / floating, or not applicable]
**Screenshots:** [listed]
**Blockers:** ...
**Majors:** ...
**Minors:** ...
**Next actions:** ...
```

## Constraints

### MUST DO
- Give explicit verdict
- Attach or capture screenshots for visual claims
- Re-check after fixes before flipping to SHIP
- Include topology metrics in the verdict for every shipped mesh
- Compare metrics before and after fixes; reject a fix that makes another metric worse

### MUST NOT DO
- Give the delivery verdict on your own build, or tell a QA agent what to think of it
- Rubber-stamp without screenshots on visual tasks
- Ignore budget overruns without approval
- SHIP a mesh with a topology Blocker, even if it looks right in screenshots

## Reference Guide

| Topic | Reference | Load When |
|-------|-----------|----------|
| Qa Verdict Template | `references/qa-verdict-template.md` | When needed |
| Screenshot Angles | `references/screenshot-angles.md` | When needed |
| Adversarial review (QA agents) | `references/adversarial-review.md` | Before every delivery |
| Production Gates | `references/production-gates.md` | Production Mode stages |
| Topology metrics | `../references/topology-metrics.md` | Every mesh QA |
| Parts list and assembly check | `../references/parts-list.md` | Asset made of several parts or pieces |
| Scene contacts | `../references/scene-contacts.md` | Scenes with several objects |
| Reference measure (camera, colour) | `../references/reference-measure.md` | Reference-match tasks |
| Local edit protocol | `../references/local-edit-protocol.md` | Asset edited after approval |
| Review notes (local viewer, pinned notes → exact vertices, bones, frame) | `references/review-notes.md` | The user reviews a model or clip; feedback on a spot |
