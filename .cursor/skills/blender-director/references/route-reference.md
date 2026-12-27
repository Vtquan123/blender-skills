# Route: From Pictures

> Reference for: blender-director
> Load when: the user gives a photo, drawing or render and no model (`route: reference`)
> Judged against: **the pictures** and at least one real size.

## Can It Be Measured with a Ruler?

| Subject | Way |
|---------|-----|
| Furniture, props, buildings, vehicles, machines | This route |
| Characters, animals, cloth | Make a mesh first: sculpt, or an AI generator the user has access to. Then **route source** with `project_init.py --source mesh.glb --pictures <reference> --motion-first yes\|no`. Ask about the order **before** the mesh is made |
| Mixed (a knight with a sword) | Two projects, or the measurable parts here and the body as source |
| A scene of several objects | This route with `scene: true` |

## Ask First: Movement or Surface?

When the model will move, ask the user before planning: **make the movement first and then a surface that fits it, or the surface first?** Wording, recommendation and exceptions: `motion-first.md` §1. Record the answer with `--motion-first yes|no`. Yes → follow the steps in `motion-first.md` §2; the steps below are for "surface first" and for things that stay still.

## Steps

| # | Do | Gate | User |
|---|----|------|------|
| 1 | `project_init.py --from-reference <pictures>`; request word for word into `PROJECT.md`; one real size (ask if there is none); the question above | | Gives the size, chooses the order |
| 2 | `plan.yaml` + `output-spec.yaml` → `gates.py plan` | G1 | Approves |
| 3 | Reference analysis; camera (`camera_match.py`) or sizes (`photo_measure.py`) | | |
| 4 | `working/parts.json` → `gates.py parts` | G1a | Approves the parts list |
| 5 | **Blockout**: every part as a simple shape in the right place | | Approves the layout |
| 6 | **Geometry**, one part at a time → `assembly_check.py`; scene: `scene_contacts.py`; outline: `reference_compare.py` | G2a, G2 | Approves the shape |
| 7 | **Materials** → `color_match.py` | | Approves |
| 8 | **Light and camera** | | Approves |
| 9 | Shared second half (`production-mode.md` §3a) | G3–G8 | |

Details of each step: `../../references/reference-image-match.md`, `../../references/parts-list.md`, `../../references/reference-measure.md`.

## Lock Each Approved Stage

A later stage must not disturb an earlier one: whoever sets the light does not move the table. After an approval take a snapshot, and prove it after the next stage:

```python
lock = runpy.run_path("<repo>/production/scripts/blender/stage_lock.py")["run"]
lock({"mode": "snapshot", "project_dir": P})                              # the user approved the shape
# ... materials ...
lock({"mode": "verify", "project_dir": P, "allow": ["materials"]})        # pass: only materials changed
```

| After approval of | The next stage may change (`allow`) |
|-------------------|-------------------------------------|
| Blockout | `geometry`, `materials` |
| Geometry | `materials` |
| Materials | `lights`, `camera` |

`fail` names the objects. Undo the change, or go back to that stage on purpose: tell the user, change it, have it approved again, take a new snapshot. A failed lock also fails G8.

## Rounds

At most 3 rounds of fixes per stage, then show the user what is left. After each round check on a new render that every point was really fixed, and that nothing next to it broke.
