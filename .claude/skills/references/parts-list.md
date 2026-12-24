# Parts List and Assembly Check

> `working/parts.json` (template `production/templates/parts.json`) → gate **G1a** before modelling (`gates.py parts`) → gate **G2a** on the built model (`production/scripts/blender/assembly_check.py`).
> Load when: building a new model from a reference picture, drawing or dimensions; or checking any assembled model for floating parts.

Topology metrics and screenshots miss a leg that stops 5 cm below the seat: each surface is clean, and from most angles it looks attached. Write the numbers down first, have the user confirm them, then measure the built model against them. A wrong number costs one line here and a rebuild after modelling.

## When to Use

| Model | Do this |
|-------|---------|
| Could be measured with a ruler (furniture, props, buildings, vehicles, mechanical parts, printable assemblies) | Parts list, then one part at a time |
| Has to be sculpted (characters, animals, cloth) | No parts list. Sculpt, or take a generated or scanned mesh through `asset-intake` (Production Mode) |
| Mixed (a character with a sword) | Parts list for the measurable objects only |
| Finished mesh, no parts list | `assembly_check.py` with `objects` — finds floating pieces, also inside one joined mesh |

## References That Can Be Measured

Best: one flat view per file (front, side, top). A perspective picture shows the look, but reading sizes from it by eye is guessing. Either measure it (next section, box-shaped objects only) or ask the user for flat views or the missing dimensions. Prompt they can give an image generator:

```
Orthographic [side] view of [object], exactly side-on, no perspective.
Plain white background, flat colours, no shadows. Same scale as the other views. Nothing cropped.
```

At least one real dimension must come from the user or a product sheet: pictures only give ratios. Check a size the user is unsure about ("about 1 m, I think") against the product sheet or the usual size of such an object before using it, and tell them when it does not fit.

## One Perspective Photo

For box-shaped objects (appliances, cabinets, furniture, buildings, packaging) `production/scripts/blender/photo_measure.py` solves the camera and the sizes from one photo. Not for organic or round objects.

1. Look at the photo at full size and mark straight edges as pixel segments: at least 2 along the width (`x`), 2 along the depth (`y`) and 1 along the height (`z`). More and longer edges give better numbers. State where each edge lies; use `null` for a seam or drawer gap of unknown position.
2. Give one real size.

```python
r = runpy.run_path("<repo>/production/scripts/blender/photo_measure.py")["run"]({
    "image": "<project>/input/photo.png", "project_dir": "<project>", "known": {"height": 84},
    "edges": [{"axis": "x", "px": [125, 76, 495, 43], "y": "front", "z": "top"},
              {"axis": "x", "px": [125, 173, 500, 151], "y": "front", "z": None},
              {"axis": "y", "px": [530, 49, 680, 92], "x": "right", "z": "top"},
              {"axis": "y", "px": [530, 727, 680, 682], "x": "right", "z": 2.0},
              {"axis": "z", "px": [112, 200, 112, 680], "x": "left", "y": "front"}],
    "circles": [{"name": "door", "px": [[...], ...], "plane": "front", "offset": 4}]})
```

3. Open `reports/img/photo-measure.png`: the orange box must lie on the object. If it does not, a mark or its label is wrong.
4. Copy sizes into `parts.json` with a tolerance no smaller than `plus_minus` (about one standard deviation). When `reliable` is false, treat the size as unknown and ask.

Limits: 24 rendered test views (900 x 900 px pictures, marks about 2 px off) gave errors of about 1 cm on a 60 x 54 cm box, at worst 3 cm, all within twice the reported `plus_minus`. Phone photos have not been tested yet. Nearly frontal views, cropped photos (the optical centre moves) and strong lens distortion make it worse. Hidden sides and depth inside the object stay unknown.

## Workflow

```
project_init.py --from-reference → fill parts.json → gates.py parts → user approves (G1a)
  → build one part, compare with the reference → next part → assembly_check.py (G2a) → topology, G2 …
```

1. **Start:** `python3 production/scripts/project_init.py --workspace <dir> --name stool --from-reference side.png front.png`
2. **Fill `working/parts.json`** (fields below). A number you cannot read is `null`; ask for it, never guess.
3. **Check the numbers:** `python3 production/scripts/validation/gates.py parts --project <project>`. It reports duplicate ids, broken attach chains and contradictions, such as two parts that are said to touch while their boxes are 3 cm apart, or an overall size that differs from the sum of the parts.
4. **Approve:** show the user the list as a table with the open `null` values. After a yes: `gates.py approve --project <project> --gate G1a --quote "<what the user said>"`. The approval holds for that exact file; an edited list must be checked and approved again.
5. **Build one part at a time**, each as its own object with the name from `object`. Keep the code in `working/scripts/` with a `run(args) -> dict` function that reads `parts.json`, and add it to `working/recipe.json` as `"script": "${project}/working/scripts/<name>.py"`, so the model can be rebuilt. Compare it with the reference after each part, at most 3 fix rounds, then show the user what is left.
6. **Measure the assembly** in Blender:

```python
import runpy
r = runpy.run_path("<repo>/production/scripts/blender/assembly_check.py")["run"]({"project_dir": "<project>"})
result = {"status": r.get("status"), "failing": r["gate"]["failing"], "notes": r["gate"]["notes"]} if r["ok"] else r
```

Fix what `failing` lists and measure again. Run it before joining parts into one mesh: afterwards only the `objects` mode works.

## parts.json

| Field | Meaning |
|-------|---------|
| `unit` | `mm`, `cm` or `m`: every length in the file and in the report |
| `blender_unit_m` | Metres per Blender unit: `1.0` (default), or `0.001` when 1 unit = 1 mm (common for 3D printing) |
| `size` | Overall `[x, y, z]` |
| `tolerance.size`, `.position`, `.gap` | Allowed error. `null` = measured but not judged |
| `budget.triangles` | Maximum for the whole model |
| `parts[].id`, `.object` | Unique id; name of the mesh object (default: the id) |
| `parts[].size`, `.center` | World bounding box of the part **as placed** and its middle. Origin = base centre of the model, forward = -Y, up = +Z |
| `parts[].attach` | `null` for the single root part, otherwise `{"to": <id>, "joint": …}`. A part that meets several others (a rail between two legs) gets a list with **every** contact; the first entry is its parent. Parts that run into each other without a listed joint fail, so list hidden overlaps too (two rails that meet inside a leg). A missing contact can only be noticed when it is listed |

| `joint` | Passes when |
|---------|-------------|
| `touch` | Gap and penetration are both within `tolerance.gap` |
| `overlap` | The parts share volume; with `depth`, at least that deep (minus `tolerance.gap`) |
| `clearance` | No penetration, and the smallest distance is `gap` ± `tolerance.gap` (print-in-place and sliding fits) |

`color` and other fields are allowed and not checked.

## Reading the Result

- `fail`: `failing` names the part, the measured value and the declared one. Fix the model. Change the list only when the list is wrong, and have it approved again.
- `needs_review`: nothing is wrong, but a number is `null`, something could not be measured, or this version of the list is not approved. `notes` says which.
- Gap is the exact smallest distance between the surfaces. On very dense pairs it is measured from vertices only and marked `approximate`.
- Penetration needs closed parts (UV-seam splits are fine) and is sampled, so it can read a few percent low.
- `clearance` uses the smallest distance anywhere between the two parts. A pin resting on the bottom of its hole therefore measures 0; pose it lifted for the check.
- `floating pieces`: disconnected bits inside one part. Without a parts list, pieces closer than 0.1 % of the bounding-box diagonal count as connected (`contact_tol_m` changes it).

G2a does not judge the look. `reference_compare.py` measures the outline against the reference (`reference-image-match.md` Phase 6). Silhouette, proportions inside a part, materials and lighting still go through `reference-image-match.md` and `visual-match-checklist.md`.
