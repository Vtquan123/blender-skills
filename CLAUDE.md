# Blender Skills Project

Blender Skills Pack for Cursor and Claude Code with Blender MCP integration.

## Project Structure

```
.claude-plugin/          # plugin.json + marketplace.json
.claude/skills/          # 97 specialist skills + shared references
.claude/agents/          # QA agents: qa-adversary, qa-visual, qa-motion
.cursor/mcp.json         # Blender MCP (Cursor)
production/              # Production Mode toolkit (specs, presets, rigs, Blender/Node scripts)
scripts/                 # check_skills.py, sync-skills.sh/.ps1
docs/BLENDER_MCP_SETUP.md
```

## Agent Instructions

1. For Blender asset tasks, read **blender-director** first for complex work
2. **If user attaches a reference image:** read `references/reference-image-match.md` and complete Reference Analysis before MCP execution
   - Measurable objects (props, buildings, vehicles): approved `working/parts.json` before modelling, `assembly_check.py` after (`references/parts-list.md`)
3. **Check Blender MCP** — if connected, execute via MCP; never narrate UI steps
4. Read MCP tool schemas before calling (see `references/mcp-tools.md`; official Blender MCP tool names, community mapping)
5. Follow universal pipeline in `references/asset-pipeline.md`
6. Validate before export using `references/validation-checklist.md`
7. For reference tasks, also run `references/visual-match-checklist.md`
8. Use naming conventions from `references/naming-conventions.md`
9. **Choose the route first:** existing model → `route-source.md`, pictures → `route-reference.md`, words only → `route-brief.md` (all in `blender-director/references/`); shared rules in `production-mode.md`; scripts live in `production/`
    **From pictures or words, and it will move: ask the user first** whether to make the movement first and then a surface that fits it, or the surface first (`motion-first.md`); record it as `motion_first` in `plan.yaml`
10. **Inside a project folder (`projects/<name>/`):** read its `PROJECT.md` before anything else; respect its constraints; append a changelog entry after every change; keep `working/recipe.json` current (rebuild with `production/scripts/blender/run_recipe.py`)
11. **Topology and local edits:** measure topology with `production/scripts/blender/topology_metrics.py` (`references/topology-metrics.md`); change part of an approved mesh only through `references/local-edit-protocol.md`
12. **Reference and scene checks:** solve the camera and read positions with `production/scripts/blender/camera_match.py`, compare colours with `color_match.py` (`references/reference-measure.md`); on scenes with several objects run `scene_contacts.py` for intersections and floating objects (`references/scene-contacts.md`)
13. **Rigs and clips:** agree on ranges, poses and clips first (`working/motion-limits.json`, `gates.py limits`), then prove the skin on combined poses (`pose_stress.py`) and on every frame of every clip (`deform_check.py`) before the user is asked (`deformation-prep/references/motion-contract.md`). Never narrow a range or loosen a limit to pass
14. **Before delivering a project:** the builder does not judge its own work. Run the QA agents (`.claude/agents/`, at least `qa-adversary`) with the output of `gates.py handoff` and nothing else (`qa-review/references/adversarial-review.md`)

## MCP Setup

Blender must be running with a Blender MCP add-on server on `localhost:9876` — the official Blender Lab **MCP** add-on (Blender 5.1+, Online Access enabled) or the community `blender-mcp` add-on. See `docs/BLENDER_MCP_SETUP.md` and the verified capability map in `docs/BLENDER_MCP_CAPABILITIES.md`.

## Key Files

- `QUICKSTART.md` — Installation
- `SKILLS_GUIDE.md` — Decision trees and workflows
- `README.md` — Overview
