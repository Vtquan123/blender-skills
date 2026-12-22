# Reference Measure (Camera and Colour by Numbers)

> `production/scripts/blender/camera_match.py` and `production/scripts/blender/color_match.py`.
> Both run inside Blender with nothing to install. They support `reference-image-match.md`; they do not replace looking at the picture.

Matching a reference by eye costs rounds. Two things can be measured instead: where the camera stood (and with it where everything is, in metres), and how far each colour is off.

**Which tool:** one box-shaped object photographed on its own → `photo_measure.py` (it snaps marked edges and returns the size, `parts-list.md`). A room, a diorama, a building in its surroundings, or any picture where you know a few points → `camera_match.py`. Outline of one object → `reference_compare.py`; colours → `color_match.py`.

```python
import runpy
S = "<repo>/production/scripts/blender/"
camera = runpy.run_path(S + "camera_match.py")["run"]
color = runpy.run_path(S + "color_match.py")["run"]
```

Pixels are always counted in the reference image from its **top-left** corner, x right, y down.

## 1. Solve the Camera

```python
camera({"mode": "solve", "image": "/abs/ref.png", "apply": "CAM_Room_Hero", "points": [
    {"name": "floor_front_left",  "world": [0, 0, 0],         "px": [146, 645]},
    {"name": "floor_front_right", "world": [5.4, 0, 0],       "px": [1262, 636]},
    {"name": "wall_top_left",     "world": [0, 0, "?wall_h"], "px": [97, 513]},
    ...
]})
```

- Give corners you can place in the world: floor corners, door frames, table tops. Coordinates set the scale, so base them on one size you trust (a door is about 2 m).
- A size you do not know becomes an unknown: `"?wall_h"`. Points with the same name share it, `"-?name"` mirrors it. It is solved together with the camera.
- 4 points are the minimum with a known `lens`. Use **8 or more, at different heights and depths**. Points on one plane barely fix the lens.
- The horizon is kept level. Pass `roll: true` for a tilted picture.
- `apply` creates or updates the camera, sets the render size, and shows the reference behind the camera view. Without it nothing changes.

| Result | Meaning | Do |
|--------|---------|----|
| `rms_px` PASS (≤ 0.4 % of the larger side) | Points and camera agree | Build |
| WARN (≤ 1.2 %) | Usable; read `residuals` | Check the worst points |
| FAIL, or `outliers` listed | Wrong pixel, wrong size, or a reference with inconsistent perspective (common in AI images) | Fix the point. If all are right, accept a compromise and tell the user which part cannot match |
| "lens is poorly determined" | Many lens and distance pairs fit | Add points at other depths, or pass `lens` |
| "may be orthographic / isometric" | Parallel projection; only perspective is solved | Use an ORTHO camera (see the isometric-style skill) |

## 2. Read Positions and Sizes off the Picture

```python
camera({"mode": "locate", "image": "/abs/ref.png", "items": [
    {"name": "sofa_corner", "px": [205, 480], "plane": {"z": 0}},
    {"name": "frame",       "px": [140, 300], "plane": {"x": -5.35}},
    {"name": "lamp",        "base": [610, 420], "top": [604, 260], "z": 0},
]})
```

`plane` gives a point on a floor, table top or wall. `base` + `top` gives the height of something upright; a large `lean` means the two pixels are not on one vertical line. `m_per_px` is the size of one pixel there, which is also the accuracy to expect.

`mode: check` compares known points with an existing camera, for example after someone moved it.

## 3. Compare Colours

Render through the matched camera first, then:

```python
color({"reference": "/abs/ref.png", "render": "/abs/render.png", "board": "/abs/reports/color.png", "patches": [
    {"name": "floor_mid",   "ref": [520, 430], "material": "MAT_Wood_Floor"},
    {"name": "floor_right", "ref": [640, 470], "material": "MAT_Wood_Floor"},
    {"name": "sofa_seat",   "ref": [305, 515], "render": [309, 512], "material": "MAT_Fabric_Sofa"},
]})
```

- Pick flat areas away from edges, shadows and highlights; two or three per material. Use `render` when the same spot sits a few pixels elsewhere.
- `grid: [14, 8]` spreads patches automatically for a quick score. Busy patches are skipped. It cannot suggest materials.
- Grades use CIEDE2000: up to 5 PASS, up to 10 WARN, above FAIL.

Work in this order:

1. **`global`**: exposure (in stops) and tint shared by the whole picture. Fix lights and exposure first, then render again.
2. **`materials`**: what is left per material. Check `suggested`, then run once more with `apply: true`.
3. Stop after three rounds, like every reference task, and report what is still off.

| Message | Meaning |
|---------|---------|
| "its patches disagree by … stops" | One patch is in shadow or the light differs. Not a base colour problem; it is not applied |
| "the base colour is driven by other nodes" | Name the input: `"materials": {"MAT_X": {"node": "Mix", "input": "B"}}` |
| "limited to a sensible base colour" | The light is too weak or too strong there |
| "view transform is AgX" | Display ratios are not base colour factors. Use `strength: 0.5` and repeat, or measure under Standard |

## Limits

- The camera solver knows perspective cameras without lens distortion.
- Colour is compared per patch, not per pixel. It says nothing about texture, shape or missing objects: finish with `visual-match-checklist.md`.
- Field test: the cozy-home diorama (14 points read by hand, two unknown sizes, AI-made reference with inconsistent perspective) solved to 16 px RMS on 1376 px, WARN, with the disagreeing corners on top of the residual list.
- Tests: `production/tests/run_reference_tests.py`.
