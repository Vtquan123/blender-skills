# Local Edit Protocol (Protected Region + Boundary Band)

> `production/scripts/blender/local_edit_guard.py` (`mode: snapshot | verify | cleanup`).
> Adapted from Kiln (arXiv 2611.37349).

Edit or re-topologize one part of a finished mesh without touching the rest. Kiln updates only a target region, keeps everything outside it fixed, and lets a thin band at the edge of the region adapt so the seam closes. In its ablation the region-plus-band recipe kept the seam almost fully intact (99.3 % interface completeness), against about 80 % when the whole mesh was updated at once and 96 % with a region but no band.

## When to Use

- Changing one part of an approved asset (a hand, a handle, a roof, a face detail)
- Re-topologizing a messy patch instead of the whole mesh
- Fixing holes, poles, or skinny faces in one area
- Any change requested after an asset passed a gate or user review

Do **not** regenerate, remesh, or decimate the whole object to change one part, then cut and stitch. That breaks the seam and silently changes approved geometry.

## Zones

| Zone | What it is | Allowed |
|------|-----------|---------|
| **Protected** | Everything outside the edit region | Nothing moves; no faces added or removed |
| **Boundary band** | `band_rings` edge rings inside the region, next to the protected part | Small moves to blend shape and flow into the protected part |
| **Core** | Rest of the region | Free to rebuild, retopo, sculpt, add or remove geometry |

`band_rings: 1` for small edits and hard surface, `2` for organic blends or large shape changes.

## Workflow

```
Define region → snapshot → hide protected → edit core → blend band
  → verify → topology metrics → cleanup before export
```

```python
import runpy
guard = runpy.run_path("<repo>/production/scripts/blender/local_edit_guard.py")["run"]
guard({"object": "SM_Asset", "mode": "snapshot", "band_rings": 1})
# ... edit ...
guard({"object": "SM_Asset", "mode": "verify", "project_dir": "<project>"})
```

1. **Define region.** Assign the vertices to change to vertex group `EDIT_REGION` (or select them; the selection is used when the group is missing). Make it a little larger than the change so the band has room.
2. **Snapshot.** Creates vertex groups `EDIT_PROTECTED` and `EDIT_BAND` and stores the protected geometry in text block `EDIT_GUARD_<object>`, saved with the .blend.
3. **Hide protected.** In Edit Mode, hide `EDIT_PROTECTED` so edits cannot reach it. Do not apply whole-object modifiers during the edit.
4. **Edit core.** For a patch retopo, connect new topology to the existing seam vertices; never add vertices on the seam.
5. **Blend band.** Slide, smooth or relax `EDIT_BAND` vertices so the transition reads cleanly.
6. **Verify.** `result` must be `PASS`: `protected_verts_moved_or_missing` = 0, `protected_faces_changed` = 0, `interface_completeness_pct` = 100, `nonmanifold_edges_total` = 0.
7. **Metrics.** Run `topology_metrics.py` (`topology-metrics.md`) and compare with the pre-edit report: no metric may get worse.
8. **Cleanup.** `mode: cleanup` removes the text block and `EDIT_*` groups before export.

On FAIL: restore moved protected vertices or close the open seam edges listed, then verify again. Never mark a local edit done on a FAIL.

## Notes

- Matching uses local coordinates rounded to 1e-5 (0.01 mm at 1 unit = 1 m), so vertex indices may change.
- Mirror modifiers: edit one half, then confirm the mirror seam with `topology_metrics.py`.
- Rigged meshes: protected vertices keep their weights; re-check band weights (`skin_weights.py mode: check`).
- In a project folder, log the edit and the verify result in `PROJECT.md`'s changelog.
