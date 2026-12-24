# Adversarial Review (QA Agents)

> Reference for: qa-review, blender-director
> Load when: a Production Mode project is ready to deliver (before gate G8), or the user asks for an independent review

Scripts measure, agents judge. An agent that built something rates it too well, so the last word before delivery belongs to a reviewer that has not seen the build and looks for reasons **not** to ship.

## The Agents

| Agent | Runs when | Judges |
|-------|-----------|--------|
| `qa-visual` | route `reference` or `brief`, or `scene: true` | Shape, proportions, missing parts, colour, light, contacts |
| `qa-motion` | The rig or animation stage is enabled | Skin, joints, foot contact, loops, clips |
| `qa-adversary` | **Always**, last | Measures the delivered files again, checks the specialists, the request and the claims; gives the final verdict |

Instructions: `.claude/agents/qa-adversary.md`, `.claude/agents/qa-visual.md`, `.claude/agents/qa-motion.md`. `gates.py plan` lists the agents a project needs (`qa_agents`), and G8 fails without their verdicts.

A static asset from an existing model needs only `qa-adversary`. There is no agent per gate: a script counts triangles faster and more reliably.

## How to Run One

1. Finish the gates and `reports/report.md`. Nothing in `output/` changes from here on.
2. Print the INPUT: `python3 production/scripts/validation/gates.py handoff --project <dir> --agent qa-adversary`. It holds the request, the files, the gate states, the `gate_id` and earlier blockers. It leaves out status, decisions and changelog.
3. Start the agent with **the INPUT and nothing else**. No summary of the build, no "this is fine because…", no list of what you already know is weak.
   - **Claude Code**: the agent `qa-adversary` (from the plugin: `blender-skills:qa-adversary`). New agent, not a fork; wait for the result.
   - **Client with agents but without these files** (chat, Cursor): a new general agent; prompt = the full text of the agent file + the INPUT.
   - **No agents**: a fresh session with the same two texts; `mode: fresh_session`.
   - **Neither**: ask the user whether a self-check is enough. `mode: self_check` needs their words in `user_quote`, and the report calls it a self-check.
4. The agent stores its verdict (`reports/qa-<agent>.json`). Run `gates.py final`.

Order: the specialists first (they can run side by side when Blender is not shared), then `qa-adversary`. In one Blender, run them one after another.

## After the Verdict

- **FAIL**: check each blocker yourself, reviewers misread pictures too. Fix what is right. A finding you believe is wrong goes to the user with the evidence of both sides; never argue the agent into another verdict and never edit its file.
- Any fix changes `output/` and with it the `gate_id`: run G6 and G7 again, then the agents again as **new** agents.
- **Three FAIL verdicts** (the first and two rounds of fixes) → stop. `handoff` says so. Show the user what is left and let them choose: change the request, fix by hand, or accept it.
- Accepting it: `gates.py waive --project <dir> --gate qa-adversary --quote "<what the user said>"`.
- **PASS WITH NOTES**: show the majors to the user before delivering.

## Limits

- G8 proves that a verdict exists, is complete and is about these files. It cannot prove who wrote it. The user stays the last judge.
- Reviewers that look at pictures miss defects that people see, and are weak on texture and colour. That is why they measure first, and why a PASS does not replace the user's approval.
- An agent costs time and tokens. One round per delivery is the normal case; run extra rounds in between only for difficult assets.
