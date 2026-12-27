# Route: From a Description Only

> Reference for: blender-director
> Load when: the user describes what they want and gives neither a model nor a picture (`route: brief`)
> Judged against: **the approved brief and the blockout the user chose**.

Words leave open what a picture would settle. So the user decides twice before any detail work: on the brief, and on a rough shape. From then on there is something to measure against, and the work goes on as in `route-reference.md`.

## Ask First: Movement or Surface?

When the thing will move, one of the open questions of step 2 is always: **make the movement first and then a surface that fits it, or the surface first?** Wording, recommendation and exceptions: `motion-first.md` §1. Record the answer in `plan.yaml → motion_first` (or `--motion-first yes|no`). Yes → after the brief follow `motion-first.md` §2; there the blockout settles proportions only.

## Steps

| # | Do | Gate | User |
|---|----|------|------|
| 1 | `project_init.py --from-brief "<the request, word for word>"` | | |
| 2 | Fill `working/brief.json`; ask **once**, all open questions together, the order of movement and surface among them → `gates.py brief` | G1b | Approves the brief |
| 3 | `plan.yaml` + `output-spec.yaml` → `gates.py plan` | G1 | Approves the plan |
| 4 | Two or three **blockouts** that really differ (proportions, build, character) → `gates.py blockout --option A=… B=…` | G1c | Picks one: `approve --gate G1c --choice A` |
| 5 | Measure the chosen blockout into `working/parts.json` → `gates.py parts` | G1a | Approves the parts list |
| 6 | Continue with `route-reference.md` from step 6; the picture of the chosen blockout is the reference | G2a, G2 | |

## The Brief

| Field | Rule |
|-------|------|
| `size_m` | At least one real size. Propose the usual size of such an object and say that it is a proposal |
| `must_have` | What someone would check when they get the model: countable and visible ("4 legs", "round seat") |
| `must_not` | What the user ruled out. Empty is fine |
| `use` | Where it is seen, and from how far: decides the level of detail |
| `null` | Not decided. Ask; when the user leaves it to you, write your choice and say so when you show the brief |

Do not add wishes the user did not have. A changed brief needs a new approval, and so does the blockout.

## Blockouts

- Simple shapes only, real size, no materials beyond one or two flat colours; 10 to 30 objects are enough.
- Same camera, same light, same scale for all options, with something of known size next to them.
- Differences must be worth a choice. Three versions of the same stool are one option.
- None fits: ask what is missing, change the brief if needed, and make new ones. After the second set, ask the user for a picture of something similar and go on with **route reference**.

## Characters and Animals (`subject: organic`)

Simple shapes say little about a face. Make two or three **pictures** instead (the user's image generator, or a sketch), let the user pick, get a mesh from it (sculpt or AI generator) and start a new project on **route source**: `project_init.py --source mesh.glb --pictures chosen.png --motion-first yes|no`. Take the brief along as the request. Movement first: only the proportions of the picture are needed before the clips are made; get the mesh after the user approved the movement (`motion-first.md`).
