# Motion First, Surface Second

> Reference for: blender-director, animation, deformation-prep
> Load when: a model is made from pictures or from words and it will move; the user has to choose the order (`motion_first` in `plan.yaml`)

The usual order (shape → surface → rig → clips) asks a finished surface to survive movements nobody had tried yet. On a cat it failed again and again: stiff clips, folded armpits, ranges cut down to save the skin. Turned round, it worked: the movement was made and approved on bare bones, and the body was then built and bent to fit it.

## 1. Ask the User (always, right after the request)

On `route-reference.md` and `route-brief.md`, before `plan.yaml` is written, in the user's language:

> **Should I make the movement first and then a surface that fits it, or the surface first?**
> - **Movement first:** you approve the movement on a simple figure; then the skin is computed for every frame of it. Best for animals, characters and anything soft with several clips. The skin fits these clips; a new clip has to be computed as well.
> - **Surface first:** you see the finished look early. Best for things that stay still, move in rigid parts, or have to be posed freely.

- Say which one you recommend and why (table). Ask together with the other open questions, not in a round of its own.
- The user already said it in the request, or `PROJECT.md` §3 holds a standing answer: do not ask again, say which order you use.
- It will not move at all (a chair, a house) and the user mentioned no movement: do not ask; say in one sentence that you build the surface directly.
- Whether it moves is unclear (an animal, a character): ask, with "it stays still" as a third answer.
- Never decide it silently. `gates.py plan` fails while a moving model on these routes has `motion_first: null`.

| Subject | Recommend |
|---------|-----------|
| Animal, person, creature, plush, anything with a belly or short thick limbs | Movement first |
| Snake, tentacle, tail, soft plant with real clips | Movement first |
| Character for a game with dozens of clips, mixed at runtime, or free posing by the user | Surface first (free poses are tested with `pose_stress.py`); movement first only for a fixed set of clips |
| Car, robot arm, door, lid: rigid parts | Surface first |

Write the answer down: `project_init.py … --motion-first yes|no` (or the field in `plan.yaml`), and the user's words in `PROJECT.md` §3.

## 2. Steps When the Movement Comes First

| # | Do | Gate | User |
|---|----|------|------|
| 1 | Request, size, brief or pictures as the route says; the question above | G1b (words) | Answers |
| 2 | `plan.yaml` → `gates.py plan` | G1 | Approves |
| 3 | **Proportions only**: bone lengths, joint heights, body width from the pictures or the chosen blockout. Skeleton plus simple shapes; no detail | G1c (words) | Picks the blockout |
| 4 | **Sources** for every clip → `working/motion.json` (§3) | | Gives videos, or agrees to a data set |
| 5 | **Movement** on that skeleton: every clip, all body parts as one chain (§4) | | |
| 6 | Preview video per clip, next to the source where there is one → `gates.py motion --clip walk=… sit=…` | **G1e** | **Approves the movement** |
| 7 | **Surface**: model or sculpt it (or a generated mesh) on the same skeleton in a neutral pose; shape gates of the route | G1a, G2a, G2 | Approves the shape |
| 8 | Bone weights (smooth, at most 4 per point), face shapes, colours; `working/motion-limits.json` lists **every** clip | G3, G4a, G4b, G1d | Approves G1d |
| 9 | **Skin from the movement**: `flesh_sim.py` `simulate`, then `fit` (§5) | | |
| 10 | `deform_check.py` (every frame of every clip) and `motion_qa.py`; fix, repeat | G5 | Approves the clips |
| 11 | Shared second half from `lod` / `export` on (`production-mode.md` §3a) | G6–G8 | |

A changed skeleton after step 6 changes the movement: preview it again. An animal or character whose mesh is generated goes on as `project_init.py --source mesh.glb --pictures … --motion-first yes`; take `working/motion.json`, the previews and the skeleton along and run `gates.py motion` there too.

The free poses (G4c, G4d) are skipped in the open, with that reason in `plan.yaml`: the skin is made for the clips. When the user also wants to pose the model by hand, keep both gates.

## 3. Where the Movement Comes From

In this order: a video from the user → recorded movement of a similar body → a generator (`../../animation/references/reference-driven-motion.md`) → keys by hand. The first two are why the result looks alive; the last two are judged by eye only, and `gates.py motion` says so.

- `rights` is required for videos and data sets. Many movement data sets are for non-commercial use only: tell the user before using one, not after.
- One source rarely shows everything. A side video gives timing and reach; roll, sway and shift of weight can come from recorded movement of a similar animal. Say which part comes from where.
- No source for a clip: say so when showing it.

## 4. Making the Movement

- **Measure the steps, do not guess them.** For every foot read when it lifts and lands, as a part of the cycle, and write it into `steps`. `gates.py motion` prints the order; compare it with the video. A walk with the wrong foot order was noticed by the user at once and by no check.
- **Nothing moves alone.** Hips and shoulders lead, spine, neck, head and tail follow a little later and overshoot. A leg that swings under a still body looks like a toy.
- Reach first, softness second: compare the longest stretch and the deepest crouch with the source.
- Feet on the ground stay there; no joint bends the wrong way; a loop ends where it starts (`motion_qa.py`).
- Show it as a moving picture on simple shapes, side and three-quarter view, beside the source. Never as a row of stills only.

## 5. Skin From the Movement

`production/scripts/blender/flesh_sim.py`, in a Python with `bpy` and `scipy`, never in the Blender the user has open:

```json
{"mode": "simulate", "project_dir": ".../projects/cat", "stiff": ["DEF-head", "DEF-hand.L", "DEF-hand.R"], "floor": 0, "part": [0, 2]}
{"mode": "fit", "project_dir": ".../projects/cat", "shapes": 120, "out": ".../checkpoints/06_skin.blend"}
```

The body is a solid lump that the bones pull along; volume is kept, dents are filled, and the result is stored as shape keys over the normal bone weights, keyed in every clip. It plays in glTF and engines.

- 5 to 20 seconds per frame. Try one hard frame per clip first (`part: [frame, 100000]`), look at it, then start the long run; it can be stopped and resumed.
- **Every clip of the file, also the ones that "only" move the face.** Twelve face clips had been left out because eight body clips were clean; a small crouch in one of them folded the armpits, and the user found it. `fit` refuses a file with such a clip.
- Lids, lips and the inside of the mouth: vertex group, named as `ignore_group` in `motion-limits.json`. They keep their own shapes.
- Parts that press on each other (paw on belly, paw on paw) are not kept apart. `deform_check.py` finds them; correct the clip or the frame.
- Movement mixed from two clips at runtime (a face over a walk) is a new movement: simulate and check the mix, or mix only parts that do not bend the body.
- Shape keys cost memory: check the file size (G7) early; fewer `shapes`, with `miss_max` in `reports/flesh-fit.json` as the price.

## 6. Before the User Sees It

- G5 opens only when `motion-qa`, `deform-check` and `flesh-fit` cover every clip on the same skin, and every clip was approved at G1e.
- Look at the worst frames in plain clay, close up. Thin shadows (whiskers, hair) look like creases: render once without them before hunting a fold.
- Say what was not checked: clips without a source, mixes, poses outside the clips.
