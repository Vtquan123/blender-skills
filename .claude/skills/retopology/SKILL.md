---
name: retopology
description: Production retopology for animation-ready, low-poly, quad-dominant meshes with proper edge loops and efficient polygon flow. Use after sculpting or high-poly modeling before rigging and UV work in Blender via MCP.
license: MIT
metadata:
  author: https://github.com/arjun988
  version: "1.2.0"
  domain: blender
  role: specialist
  triggers: retopo, retopology, edge loop, quad, topology, animation ready, poly reduction, remesh, QuadriFlow, joint loops
  related-skills: character-artist, creature-artist, sculpting, uv-workflow, deformation-prep
---

# Retopology

Clean, purposeful topology for deformation, UVs, and performance. Quad-dominant. Animation-ready.

## When to Use

- After sculpting high-poly characters/creatures
- Before rigging any deforming mesh
- Poly reduction while preserving silhouette
- Fixing topology from boolean or scan cleanup

## Workflow

```
Input Cleanup → High-Poly Reference → Guide Setup → Block Retopo
    → Loop Refinement → Pole Placement → Triangle Cleanup
    → Topology Metrics → Validation → UV Handoff
```

## Input Cleanup

Retopo inherits the defects of its reference: a shrinkwrap target with floaters, holes or noise produces a retopo with the same faults (Kiln, arXiv 2611.37349, reports the same limit: output quality is bounded by the guiding surface). Clean the reference first, especially AI-generated meshes, scans and boolean results:

1. Run `production/scripts/blender/mesh_cleanup.py` on a copy (weld → loose → degenerate → holes → normals); see `../blender-modeler/references/mesh-cleanup.md`. Skip weld for print models (`print: true`).
2. Check `components` in its before/after report; delete small disconnected islands that are not part of the design (floaters).
3. Smooth a noisy guide: duplicate the reference and add a light Smooth / Corrective Smooth (or one Subdivision level, applied) so retopo snaps to form, not to noise or old triangulation.
4. Measure the cleaned reference with `production/scripts/blender/topology_metrics.py` (`profile: scan_raw`) and note blockers before starting.

## Retopology Methods

| Method | Best For | Speed |
|--------|----------|-------|
| Manual (Poly Build tool) | Hero characters | Slow, best quality |
| Shrinkwrap retopo | Creatures, organic | Medium |
| Quad Remesh (voxel) | Quick blockout retopo | Fast, needs cleanup |
| Instant Meshes (external) | Background assets | Fast |
| AutoRemesher (optional extension) | Dense organic sculpts/scans, kitbashed or non-manifold meshes | Fast, even adaptive quads |
| Symmetry retopo | Bilateral characters | Medium |

**Production default:** Manual with shrinkwrap for hero; Quad Remesh + cleanup for background.

**AutoRemesher backend:** `production/scripts/blender/autoremesh.py` calls the AutoRemesher extension's core in a separate process (a crash cannot take Blender down). Check with `mode: "probe"`; if it is not installed, tell the user which release zip to install — never download it yourself. Prefer it over QuadriFlow for dense organic meshes, thin parts (claws, horns: `preserve_thin`), small floating parts (`island_detail`) and meshes QuadriFlow rejects as non-manifold; keep QuadriFlow when X symmetry is required. Budget control: the core's face count is approximate and shape-dependent, so the script re-runs until faces are within ±20% (`fit_target`). When the count stops following the request it switches `adaptivity` between 0 and 1 (leave `adaptivity` unset to allow this). If thin-feature sizing still breaks the budget, it drops `preserve_thin` and warns (`budget_strict: false` keeps it). Check `settings` and `warnings` in the result.

**Automated (Production Mode):** quad base (QuadriFlow, or AutoRemesher with `deform_mesh.py remesher: auto|autoremesher`) at the spec budget → script-enforced joint loops → shrinkwrap → per-joint measurement → user review (gate G4a). Rules and procedure: `../deformation-prep/references/joint-loop-rules.md`. Static assets that only need fewer triangles use decimation + normal bake via `asset-optimization` instead.

## Edge Loop Rules

- Loops follow muscle/deformation direction
- One loop per major form change
- Maintain even edge length in deformation zones
- Redirect loops at poles (minimum 3 edges meeting)
- Hide poles at back of head, armpits, groin

## Pole Management

| Location | Acceptable | Avoid |
|----------|------------|-------|
| Top of head | 3–5 pole | — |
| Inner eye corner | Redirect pole | Pole directly at corner |
| Shoulder | 3-edge pole hidden | Star pattern on deltoid |
| Back of knee | Pole in crease | Pole on front of knee |

## Triangle Policy

- Triangles OK on non-deforming static mesh
- Convert tris to quads on face, joints, fingers
- No n-gons on deforming surfaces
- Tris at hidden areas (scalp under hair, mouth interior)

## Polycount Targets

See `../references/polycount-budgets.md`. Retopo is where budget is enforced.

When the brief gives an **exact** count, measure it with `topology_metrics.py` (`budget: {"faces": N}` for quad retopo, `{"tris": N}` for game assets): over by more than ±5 % fails, under by more than 5 % warns. Report target, actual and error together.

## Partial Retopo

To fix or rebuild one area (a messy shoulder, a hand, a patch from a scan), do not redo the whole mesh. Follow `../references/local-edit-protocol.md`: mark the area `EDIT_REGION`, `local_edit_guard.py mode: snapshot`, retopo the core while connecting to the existing seam vertices, blend the band, then `mode: verify` must PASS.

## Shrinkwrap Retopo Setup

```
1. Duplicate high-poly to reference collection (hidden in render)
2. Create retopo mesh with Poly Build / manual extrude
3. Shrinkwrap modifier → Target: high-poly
4. Snap to face with project individual elements
5. Validate shrinkwrap distance (no intersection)
```

## Validation Checklist

- [ ] Quad-dominant on all deformation areas
- [ ] Edge loops support planned rig joints
- [ ] No non-manifold geometry
- [ ] Silhouette matches high-poly reference
- [ ] Polycount within budget
- [ ] Poles placed at acceptable locations
- [ ] Mesh manifold and watertight (if required)
- [ ] `topology_metrics.py` overall PASS (or WARN with reasons), with `profile: deform` for meshes that will be rigged, `lowpoly` or `print` for low-poly targets: 0 non-manifold edges and vertices, 0 zero-area faces, 0 inconsistent normals, quad corner outliers within gate

## MCP Integration

1. Create retopo mesh object via MCP
2. Apply shrinkwrap modifier via MCP
3. Query face/edge count during retopo; run `production/scripts/blender/topology_metrics.py` at block-out and at final
4. Compare silhouette via MCP render/query
5. Transfer to `COL_Geo_LowPoly` collection

## Constraints

### MUST DO
- Retopo before rigging deforming meshes
- Preserve silhouette vs high-poly reference
- Plan loops for facial expressions (characters)
- Enforce polycount budget
- Validate manifold before UV pass
- Clean the reference (floaters, holes, noise) before shrinkwrapping
- Report topology metrics before handoff

### MUST NOT DO
- Auto-retopo without manual cleanup (hero assets)
- Leave n-gons on deformation surfaces
- Skip validation against reference
- Retopo without knowing rig requirements
- Uniform density (more density at face/hands)
- Redo the whole mesh to fix one area; use the local edit protocol

## Reference Guide

| Topic | Reference | Load When |
|-------|-----------|-----------|
| Facial retopo | `references/facial-retopo.md` | Character faces |
| Game vs cinematic | `references/game-cinematic-topo.md` | Budget decisions |
| Automated deform retopo + joint loop rules | `../deformation-prep/references/joint-loop-rules.md` | Production Mode, existing meshes |
| Topology metrics | `../references/topology-metrics.md` | Validation, before/after compare |
| Local edit protocol | `../references/local-edit-protocol.md` | Partial retopo or fixing one area |
