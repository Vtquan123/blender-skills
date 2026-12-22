# Scene Contacts (Intersections and Floating Objects)

> `production/scripts/blender/scene_contacts.py`. Measures only; it never moves anything.

A screenshot from one side hides a tree crown inside a wall or a cup 1 cm above the table. Run this on every scene with several objects, before the QA verdict and after moving things.

**Which tool:** `assembly_check.py` checks the parts of **one asset** against the approved `parts.json` (`parts-list.md`). `scene_contacts.py` needs no list and checks **how the objects of a scene stand together**. A scene of assets built from parts gets both.

```python
import runpy
contacts = runpy.run_path("<repo>/production/scripts/blender/scene_contacts.py")["run"]
contacts({"exclude": ["SM_Stage_*", "UCX_*"],
          "allow": [["SM_Plant_*", "SM_Env_*"], ["SM_Env_PathStone_*", "SM_Env_Ground"]],
          "anchors": ["SM_Light_Wall_*"], "project_dir": "/abs/project"})
```

| Arg | Default | Meaning |
|-----|---------|---------|
| `objects` | all visible meshes | Names or patterns to test |
| `exclude` | none | Left out completely: backdrops, collision proxies |
| `allow` | none | Pairs of patterns that are meant to intersect. Still listed, as INFO |
| `anchors` | none | Things that hang by design |
| `ground_z` | lowest point | Height of the floor |
| `touch` / `warn_depth` / `fail_depth` | 1 / 3 / 15 mm | Depth limits, in metres |
| `gap` | 5 mm | Largest distance that counts as resting on something |
| `project_dir` | none | Write the full list to `reports/scene-contacts.json` |

For small objects (jewellery, miniatures) lower the four limits; for terrain and architecture raise them.

## Reading the Result

| List | Meaning | Severity in QA |
|------|---------|----------------|
| `intersections` FAIL | Deeper than `fail_depth` | **Major**, unless it is intended: then add the pair to `allow` and say so |
| `intersections` WARN | A few millimetres | **Minor** or intended contact (cushion on a seat) |
| `floating` | A group with no chain of contacts to the ground | **Major** |
| `unsupported` | Held from the side or above, nothing underneath | Look: right for lamps, pictures and swings, wrong for things that should stand |
| `crossings` | Leaf through leaf: open surfaces without volume | **Note** |

- `kind: inside` means one object is completely swallowed by the other, which no screenshot shows.
- `allow` is a decision, not a way to get a green result. Go through the FAIL list first, fix what is wrong, and only then allow the rest.
- Depth is measured in the closed shells of each object. A pot counts as solid even when its leaves are open; an object without any closed shell can only cut into others.
- Plants, buried stones and wall joints intersect on purpose, so a natural scene starts with many rows. Sorted by depth, the real mistakes are usually near the top.

Limits: surfaces are compared at vertices and cut edges, so a very coarse mesh can hide a little depth. Collection and geometry-nodes instances are not tested (there is a note when some exist). About 7 s for 151 objects with 129k triangles on an M1 Pro.

Tests: `production/tests/run_reference_tests.py`.
