# Motion Contract and Combined-Pose Test

> Reference for: deformation-prep, animation, qa-review
> Load when: planning a rig whose skin bends (gate G1d), testing it (gate G4d), or explaining why G4c or G5 cannot be approved

## Why

Rigs failed at the user's eyes with all gates green, for the same reasons each time:

| What happened | What stops it now |
|---------------|-------------------|
| 46 faces passed through each other at the elbow; the threshold was empty, so G4c said "nothing failing" | An empty threshold means the built-in limit (`motion_rules.py`) |
| Every joint was fine alone; the legs folded in the walk | G4d bends many joints at once, on named, random and searched poses |
| Ranges were narrowed after a failed test, then the test passed | The ranges are approved first (G1d); a change needs a new approval and is shown as `CHANGED` |
| A clip was missing or skipped, and nobody noticed | `deform_check.py` fails on a missing clip; G5 and G8 need the report |
| The skin was changed after it had been measured | Reports carry `rig_fingerprint`; other versions are refused |
| Head and body were checked apart; the neck stood open by 9.7 mm | All meshes in `skins` are one skin, with their seams |

## 1. Write the Contract Before the Rig (G1d)

`working/motion-limits.json`, template `production/templates/motion-limits.json`:

| Field | Meaning |
|-------|---------|
| `skins` | Every mesh that bends. Meshes that share a seam go in one list. `ignore_group` leaves out faces with a test of their own (mouth, lids) and needs a `reason` |
| `joints` | Control, `axis`, `space` (`local` bone axes or `rig` axes), `channel` (`rot` degrees, `loc` metres), `range` around 0 |
| `basis` | `source` or `measured` (with `source`: link, video, picture), `user`, or `estimate`. Estimates are listed to the user |
| `groups` | Joints that work together. `budget` = length of the vector of angle/limit: 1 = one joint at its end, 1.5 = a hard but natural effort. Choose it from what the animal does, not from what the skin can take |
| `poses` | Poses the clips will need: longest step, crouch, landing, head down to the side. At least one that uses several joints |
| `clips` | Names and `loop`; the clip checks must cover all of them |
| `hook` | Script with `after_pose(rig, project_dir, **args)` for corrective shapes that follow the pose. A hook that changes controls must say so in `limits_joints` |
| `thresholds` | Only where they differ from the built-in limits. Looser needs `{"value", "reason"}` |

Run `gates.py limits --project <dir>`, show the user the ranges and every note in plain words, then `approve --gate G1d`.

**Never narrow a range, lower a budget or loosen a limit to make a test pass.** Fix the skin. If the range really was wrong, change it, run `limits` again, and tell the user what changed and why, with the failing picture.

## 2. Combined Poses (G4d)

```python
run({"project_dir": ".../projects/cat"})        # production/scripts/blender/pose_stress.py
```

| Kind | Poses |
|------|-------|
| ends | Every joint at both ends and half way |
| poses | The named poses |
| random | At least 100 whole-body poses inside ranges and budgets. The seed comes from the contract |
| hunt | Starts from the worst four and moves the joints towards worse skin |

| Measure (every pose) | Built-in limit |
|----------------------|----------------|
| `fold_length_max` — edges bent > 50° more than at rest, summed, ÷ size | 0.02 |
| `sharp_length_max` — the same for > 90° | 0 |
| `intersections_max` — faces through each other that are apart at rest | 0 |
| `gap_max` — opening of a seam ÷ size | 0.0005 |
| `stretch_max` / `squash_min` — edge length ÷ rest, 99.9th / 0.1th percentile | 2.5 / 0.2 |

One bad pose fails the gate. `reports/stress-sheet.png` shows the worst places close up in plain clay, straight on and from the side; `pose-stress.json` lists the 20 worst poses with the joint values, so each can be set again. About a minute for a 24k-triangle skin; run it in a background Blender when the MCP call has a time limit.

A reviewer runs it with another `seed` and `out`, which leaves the gate alone.

## 3. What the User Is Asked, and When

`gates.py approve` refuses G4c until G1d is approved and unchanged, G4b and G4d passed (or are waived), a sheet exists, and all of them measured the same rig and skin. It refuses G5 until `motion-qa.json` and `deform-check.json` passed for every clip of the contract on that same skin. Do not show a rig or a clip as finished before that. After two rounds of fixes that still fail, stop and tell the user: what fails, the picture, the options.

## Movement First

With `motion_first: true` (`../../blender-director/references/motion-first.md`) the ranges come from the approved clips (`basis: measured`), `clips` lists every clip of the file, and the skin is made by `flesh_sim.py` for exactly these clips. G4c and G4d are then skipped in the open, unless the user wants to pose the model freely.

## 4. Fixing a Failure

| Worst place | First look at |
|-------------|---------------|
| Armpit, groin, belly | Pivot height, width of the weight blend, root of the limb sliding with the lift (`limb-junctions.md`) |
| Elbow, knee, hock on short legs | Lift the paw partly by the shoulder or hip control, not by the elbow alone |
| Throat, nape | Share of the neck in a head turn; the neck may sink a few millimetres when the head nods |
| Inside of a curled tail | Angle per joint: one angle on a Rigify tail control bends every joint after it |
| Everywhere, although weights are smooth | Four influences are not enough: corrective shapes (`limb-junctions.md → Corrective Shapes`) |

## Limits of This Test

It sees folds, gaps, collisions and stretch. It does not see whether a motion looks natural, a volume that shrinks smoothly, eyes, mouth and other faces in `ignore_group`, or a wrong range in the contract. Those stay with the pictures, `qa-motion` and the user.
