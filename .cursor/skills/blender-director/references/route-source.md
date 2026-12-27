# Route: From an Existing Model

> Reference for: blender-director
> Load when: the user gives a model file to optimise, rig, animate or convert (`route: source`)
> Judged against: **the original**. Nothing may differ that the user did not ask for.

## Steps

| # | Do | Gate | User |
|---|----|------|------|
| 1 | `project_init.py --source <file>`; copy the request word for word into `PROJECT.md` | | |
| 2 | Intake and structure analysis (`asset-intake`, `motion-analysis.md`) | G0 | Answers only what the measurement cannot settle |
| 3 | `plan.yaml` + `output-spec.yaml` → `gates.py plan` | G1 | Approves the plan and the list of gates |
| 4 | Geometry: keep, decimate or retopo, against the source | G2 | |
| 5 | Shared second half (`production-mode.md` §3a) | G3–G8 | |

## What Goes Wrong Here

- **The numbers match and it still looks different.** Surface distance misses lost texture detail, shading and thin parts. Compare pictures too: `qa_shots.py` with `source` puts both models next to each other from the same six directions. Do it after step 4, not only at the end.
- **Thin parts vanish** in decimation and remeshing (ears, straps, whiskers). List them at step 2 and look at each one afterwards.
- **UV-seam splits look like holes.** Weld before judging topology.

## The Model Is Generated (AI) or Scanned

Check it before planning, on the pictures of `qa_shots.py`, and tell the user what you found:

- cut off at the edge, or a side that is missing
- a second body or face, duplicated limbs
- extra pieces stuck to it, loose crumbs, an unwanted base
- texture smeared or light baked in on the side the generator could not see

A mesh with one of the first three is usually faster to generate again than to repair: say so and let the user choose. When it also has to match pictures: `project_init.py --source mesh.glb --pictures front.png side.png`. Then `qa-visual` is required as well, and when it will move, `--motion-first yes|no` holds the user's choice (`motion-first.md`).
