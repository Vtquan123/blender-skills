# Local Edit Protocol (Protected Region + Boundary Band)

> `production/scripts/blender/local_edit_guard.py` (`mode: snapshot | verify | cleanup`).
> Adapted from Kiln (arXiv 2611.37349, Sec. 4.2, A.4, D.3).

Edit or re-topologize one part of a finished mesh without touching the rest. Kiln updates only a target region, keeps the protected region fixed, and lets a thin band at the edge of the region adapt so the seam closes.

The paper's numbers show why this matters:
- **Tab. 4:** regenerating the whole mesh and stitching the part back kept only **7.8 %** of interface edges complete, against **99.3 %** for regional editing. 40 industry professionals preferred the regional result 73.6 % of the time.
- **Tab. 9 ablation (Sec. D.3):** a model trained only for whole-mesh synchronous generation (regional masking applied at inference) reached 80.2 % interface completeness, regional asynchronous training without a boundary band 96.1 %, and region plus band 99.3 %.

## When to Use

- Changing one part of an approved asset (a hand, a handle, a roof, a face detail)
- Re-topologizing a messy patch instead of the whole mesh
- Fixing holes, poles, or skinny faces in one area
- Any change requested after an asset passed a gate or user review

Do **not** regenerate, remesh, or decimate the whole object to change one part, then cut and stitch. That breaks the seam and silently changes approved geometry.

## Zones

| Zone | What it is | Allowed |
|------|-----------|---------|
| **Protected** | Faces whose vertices are all outside the edit region | Nothing changes: no move, weld, split, flip, removal, new edge between protected vertices, or new face on protected vertices away from the seam |
| **Boundary band** | `band_rings` edge rings inside the region, next to the protected part | Small moves to blend shape and flow into the protected part |
| **Core** | Rest of the region | Free to rebuild, retopo, sculpt, add or remove geometry |

Use `band_rings: 1` for small edits and hard surface, and `2` for organic blends or large shape changes.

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

1. **Define region.** Assign the vertices to change to vertex group `EDIT_REGION`, or just select them (Object or Edit Mode). The selection is used when the group is missing or empty. Make the region a little larger than the change so the band has room.
2. **Snapshot.** This creates vertex groups `EDIT_PROTECTED` and `EDIT_BAND` and stores the protected geometry in a text block saved with the .blend. The block's name is kept on the object, so renaming the object is safe. A region that covers the whole mesh is refused.
   - If every region vertex ends up in the band, the snapshot warns that the core is empty. This is common on low-density meshes. Grow the region, or use `band_rings: 0` for a pure move of the selected vertices.
   - Cost grows with the protected part. On 14k faces, snapshot takes about 0.4 s, verify about 0.8 s, and the text block is about 3 MB.
   - On 210k faces, snapshot takes about 7 s, verify about 14 s, and the text block is about 50 MB. Run cleanup as soon as verify passes.
3. **Hide protected.** In Edit Mode, hide `EDIT_PROTECTED` so edits cannot reach it. Do not apply whole-object modifiers during the edit.
4. **Edit core.** For a patch retopo, connect new topology to the existing seam vertices. Never add vertices on the seam.
5. **Blend band.** Slide, smooth, or relax `EDIT_BAND` vertices so the transition reads cleanly.
6. **Verify.** `result` must be `PASS`:
   - `protected_verts_moved_or_missing` = 0: every protected coordinate holds the same number of vertices as before, so welds and splits count.
   - `protected_edges_changed` = 0: edges between protected vertices are unchanged.
   - `protected_faces_changed` = 0: same count and winding, so a flip or a duplicate counts.
   - `protected_faces_added` = 0 and `faces_attached_inside_protected` = 0: new faces may use protected vertices only on the seam.
   - `interface_completeness_pct` = 100.
   - `new_nonmanifold_edges` = 0 and `new_nonmanifold_verts` = 0. Ones that existed at snapshot are ignored.
7. **Metrics.** Run `topology_metrics.py` (`topology-metrics.md`) and compare with the pre-edit report. No metric may get worse.
8. **Cleanup.** `mode: cleanup` removes the text block and `EDIT_*` groups before export.

**Interface completeness** follows the paper (Sec. A.4):
- An interface edge has exactly one preserved face and one face touching the region before the edit. Open borders that existed before the edit are not interface edges.
- After the edit, an interface edge is complete when it still has its original preserved face and exactly one other face.
- Editing next to a mesh border, or on half a mesh under a Mirror modifier, therefore verifies cleanly.

On FAIL, `examples` lists up to 20 offending items each: moved vertices, changed or added faces, open interface edges, and new non-manifold edges, as coordinates. Fix those items and verify again. Never mark a local edit done on a FAIL.

`warnings` reports new vertices far outside the region's bounding box: farther than one region diagonal, or four average edge lengths, whichever is larger. This is not a failure. Edits that stretch or grow the shape stay quiet, while stray geometry far away is flagged so you can confirm it was intended.

## Notes

- Matching uses local coordinates rounded to 5 decimals, so vertex indices may change during the edit.
  - A protected vertex counts as moved once its rounded coordinate changes. That happens at movements of up to about 1e-5 units (0.01 mm at 1 unit = 1 m), depending on where it sits.
  - A band vertex moved exactly onto a protected coordinate cannot be told apart from that protected vertex.
- Re-run snapshot after updating the pack: snapshots from an older guard version are refused.
- Mirror modifiers: edit one half, then confirm the mirror seam with `topology_metrics.py` (`evaluated: true`).
- Rigged meshes: protected vertices keep their weights. Re-check band weights with `skin_weights.py mode: check`.
- In a project folder, log the edit and the verify result in `PROJECT.md`'s changelog.
