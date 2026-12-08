# Blender Forge MCP

An MCP server and Blender add-on that let an AI assistant build, inspect, rig, animate, check and export scenes in a
**live Blender session**: safely, with real visual feedback, and with honest error messages.

It was designed from failures seen while using a stock Blender MCP on a real build (a room scene, a rigged tree):
scenes silently vanishing, half-applied scripts, API-version crashes, and no way to *see* the result. Version 2 adds the
typed tool surface a production pipeline needs (objects, materials, node graphs, modifiers, animation, rigging, lighting,
import/export with UE5/Unity presets, mesh QA, reference comparison, render jobs).

```
 MCP client (Claude)  ──stdio──▶  blender-forge-mcp (Python)  ──TCP 127.0.0.1:9877──▶  Forge Bridge add-on (in Blender)
   tools, resources, prompts       validation, formatting, jobs, reconnect,             socket thread → job queue
   progress, elicitation           epoch tracking, multi-instance                       main-thread pump (bpy.app.timers)
```

Blender's API is not thread-safe, so socket threads never touch `bpy`: they enqueue work that a `bpy.app.timers`
callback runs on the main thread. `ping` is answered on the socket thread, so "Blender is busy" is distinguishable from
"Blender is gone". Long renders are **jobs** time-sliced by the same pump, so they report progress and can be cancelled.

## What is in it

| | |
|---|---|
| **58 MCP tools** | 19 core, 12 build, 9 animation/scene, 18 pipeline. Typed, validated, every wrong guess returns the valid choices. |
| **107 bridge commands** | The add-on side; the tools above are thin, documented wrappers. |
| **10 resources** | `blender://session`, `scene/tree`, `scene/report`, `render/settings`, `checkpoints`, `helpers`, `api-notes`, `materials`, and templates `object/{name}`, `api/{type_name}` (with name completion). |
| **5 prompts** | `build_from_reference`, `optimize_for_ue5`, `rig_and_animate`, `turntable_render`, `scene_audit`. |
| **Progress + cancel** | Render jobs stream progress; cancelling the tool call cancels the Blender job. |
| **Confirmation** | Dangerous runs and scene resets ask the human (MCP elicitation) when the client supports it, with an explicit-parameter fallback. |
| **Multi-instance** | `blender_instances` scans ports 9877–9886; `blender_connect` switches. |
| **Toolsets** | `--toolsets core,build` (or `BLENDER_FORGE_TOOLSETS`) loads only some groups to save context tokens. |

## Why it is better — each design choice answers an observed flaw

| Observed flaw | What Forge does |
|---|---|
| Blender silently went back to the default scene mid-session | Every response carries `session_id` + `epoch` (bumped on any file load/reset). A change becomes an explicit **session_warnings** entry. |
| A script failed halfway and left a half-built rig | `blender_execute` is **transactional**: undo step before, verified rollback on error, structured error with line, source line and stdout. Typed tools are all-or-nothing too (a modifier with one bad setting is not left behind). |
| Blender 5.x removed `action.fcurves`, `use_auto_smooth`; engine ids changed | **API-drift layer**: pre-flight lint, hints on failures, and live introspection (`blender_api_search`, `api_check`, `describe_rna`, `node_sockets`) that ask the running Blender. Dynamic enums (colour-management views, engines) are probed, so errors list the *real* choices. |
| Only UI screenshots; no way to check composition | `blender_render_views` (auto-framed multi-angle, no lights needed), `render_preview`, and **`blender_compare_reference`**: render vs. reference with a score, per-region hints ("render is too dark here") and a side-by-side/diff image. |
| Parameters silently ignored (a `size` that did nothing) | Unknown parameters are reported as `ignored_params`; `size` is honoured for every primitive. |
| A render that is silently black (no light, no world) | `render_final`, animation and turntable jobs warn about it. |
| "Delete everything" had no safety net | Static scan blocks shell/network/file-delete/session-reset unless `allow_dangerous=true`; mass deletion takes an automatic **checkpoint**; `blender_new_scene` checkpoints first and asks the user. |
| Opaque timeouts | Per-request timeouts; `blender_health` works while Blender is busy. |

## Install

### 1. Blender add-on (Blender 4.2+, developed against 5.2)
`python build.py` → `dist/blender_forge_bridge-2.0.0.zip`. In Blender: *Edit ▸ Preferences ▸ Get Extensions ▸ ⌄ ▸ Install
from Disk…* and pick the zip. Open the 3D Viewport sidebar (**N**) → **Forge** tab → **Start Server** (port **9877**, so it can
run next to a stock Blender MCP on 9876). Optional: set a **Token** in the add-on preferences.

### 2. MCP server
```
pip install ./server          # or: uv tool install ./server
```
Claude Desktop (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "blender-forge": {
      "command": "python",
      "args": ["-m", "blender_forge_mcp"],
      "env": { "BLENDER_FORGE_PORT": "9877", "BLENDER_FORGE_TOKEN": "" }
    }
  }
}
```
Env vars: `BLENDER_FORGE_HOST` (127.0.0.1), `BLENDER_FORGE_PORT` (9877), `BLENDER_FORGE_TOKEN`, `BLENDER_FORGE_TIMEOUT` (120 s),
`BLENDER_FORGE_TOOLSETS` (e.g. `core,build`).

### 3. Verify
Ask the assistant to run **`blender_selftest`**: ~25 checks in a throwaway scene inside Blender (helpers, execute + rollback,
introspection, renders, checkpoints, and every typed command family). A checkpoint of your file is taken first.

### Headless / CI
`blender -b file.blend --python tools/forge_headless.py -- --port 9877` serves the same bridge without a UI, or use the `bpy`
module directly. The test suite does exactly this.

## Usage

### Every session
1. **Open Blender**, press **N** in the 3D Viewport → **Forge** tab → **Start Server** (skip if it already says running).
2. **Open your MCP client** (e.g. Claude Desktop). It launches `blender_forge_mcp` itself, so there is nothing to start by hand.
3. Ask: *"Run blender_session_info."* A reply with the Blender version and scene means everything is connected.

When you are done, just close the client; stopping the server in Blender is optional.

### Example prompts
| Goal | Say something like |
|---|---|
| Look around | "Show me the scene tree." / "What is selected and what are its dimensions?" |
| Build | "Create a low-poly tree: trunk, three foliage cones, flat shading, in a collection called Tree." |
| From a reference image | "Block out this layout and match the camera angle: (attach the image)." (the assistant renders, runs `blender_compare_reference`, and fixes the worst region) |
| Materials | "Give the road a dark wet asphalt material and the canopy a rusty metal one." |
| Rig and animate | "Rig the tree and add a looping wind sway." (`armature_create`, `rig`, `animation` presets) |
| Lighting and world | "Set up a moonlit night: blue world, dim sun, warm lamps." |
| Quality check | "Validate this asset for UE5 and fix what you can." (`asset_validate` / `asset_fix`) |
| Export | "Export the selection as FBX with the ue5 preset to `D:\exports\tree.fbx`." |
| Render | "Render a 120-frame turntable at 1280x720." (a job: progress is shown, and it can be cancelled) |
| Audit | "Run a scene report and a file audit and list problems." |

The server also offers ready-made **prompts** (`build_from_reference`, `optimize_for_ue5`, `rig_and_animate`,
`turntable_render`, `scene_audit`) in clients that support MCP prompts.

### Good habits
- **Start from `blender_session_info`.** Every response carries a `session_id` and `epoch`; if Blender was reloaded or reset,
  a `session_warnings` entry says so, so the assistant does not keep building on a vanished scene.
- **Checkpoint before big changes** ("take a checkpoint"), and use `blender_undo` or restore a checkpoint if you dislike a result.
  Restoring reopens the checkpoint file, so use `blender_save` with a path to keep the work.
- **Save your own work** (`Ctrl+S` or "save to `D:\project\scene.blend`"). A new unsaved scene is lost if Blender closes.
- **Long jobs** (renders, turntables) run in the background; ask "what is the status of the job?" or cancel it.
- **Several Blender windows?** Start the server in each (it picks the next free port from 9877 to 9886). Ask the assistant to run
  `blender_instances`, then `blender_connect`.
- **Save context tokens** with `--toolsets core,build` (or the `BLENDER_FORGE_TOOLSETS` variable) when you only need part of the tool surface.
- **Dangerous operations** (shell, network, file deletion, scene reset) are refused unless explicitly allowed, and the client asks you to confirm.

### Troubleshooting
| Symptom | Fix |
|---|---|
| `blender-forge` tools do not appear in the client | Check the `mcpServers` block is valid JSON at the top level of the config, then fully quit and reopen the client (tray icon on Windows). |
| "No module named blender_forge_mcp" | Run `pip install ./server` with the **same Python** the config's `command` uses. If `python` is not on PATH, put the full path to `python.exe` in `command`. |
| "Cannot connect to Blender" | In Blender, press N → Forge and make sure the server is started, and that the port matches `BLENDER_FORGE_PORT` (default 9877). |
| A call times out | Ask for `blender_health`: it answers even when Blender is busy (for example mid-render). Raise `BLENDER_FORGE_TIMEOUT` for very long operations. |
| "AuthFailed" | The token in the add-on preferences must equal `BLENDER_FORGE_TOKEN` (or both empty). |
| Port already in use | Close the other Blender session or change the port in both the add-on panel and the config. |
| `session_warnings` mentions a changed epoch | The file was loaded or reset. Re-run `blender_session_info` and re-check the scene before continuing. |
| A render is black | The scene has no light or world: the render result warns about it. Ask for a `light_rig` and a `world`. |
| Something looks wrong after an edit | `blender_undo`, or restore a checkpoint. |

## Tools

**Core** — `blender_session_info`, `blender_health`, `blender_execute`, `blender_scene_tree`, `blender_inspect_object`,
`blender_list_data`, `blender_purge_orphans`, `blender_api_check`, `blender_describe_rna`, `blender_node_sockets`,
`blender_api_notes`, `blender_helpers_doc`, `blender_render_preview`, `blender_render_views`, `blender_viewport_capture`,
`blender_selftest`, `blender_checkpoint`, `blender_undo`, `blender_save`.

**Build** — `blender_object_create` (15 kinds), `object_transform`, `object_edit` (delete/duplicate/parent/origin/apply/join/
visibility/select/shade), `find_objects`, `collection`, `batch_rename` (dry-run default), `properties` (validated RNA get/set),
`material_create` (PBR + textures, Non-Color for data maps), `material` (13 procedural presets, edit, assign, cleanup merges
`.001` duplicates), `node_tree` (shader/world/compositor/geometry get/edit/create), `geonodes_assign`, `modifier`
(add/list/edit/remove/apply/move, friendly names, atomic).

**Animation, rigging, scene** — `animation` (timeline, keyframes, interpolation, cycles, looping `sway/spin/bob/pulse` presets with
bone-chain lag), `armature_create` (from a bone spec), `rig` (auto-weight bind, pose, constraints), `scene`, `render_settings`,
`world` (colour/sky/HDRI/gradient), `camera` (set, auto-frame), `light_rig` (three-point/studio/softbox/sun-sky, idempotent),
`viewport`.

**Pipeline** — `export` (fbx/glb/gltf/obj/usd/stl/ply; `ue5`/`unity`/`web` presets; unsupported options are reported, never lost),
`import`, `blend_file` (inspect/append another .blend), `asset_validate` + `asset_fix` (scale, duplicates, loose geometry, normals,
UVs, budgets, names), `mesh` (stats/edit/from_data/unwrap incl. lightmap channel/scatter), `image_palette`, `compare_reference`,
`render_final`, `render_animation` and `turntable` (image sequences, progress, cancel, resume), `job`, `scene_report`, `file_audit`,
`api_search`, `instances`, `connect`, `new_scene`.

## Layout
```
addon/blender_forge_bridge/   Blender add-on
  core/        pure Python: protocol, threaded server + main-thread pump, jobs, safety scan, API-drift notes
  commands/    session, execute, introspect, render, objects, materials, nodes, modifiers, animation, rigging,
               scene, io, assets, reference, renderjobs, audit, selftest
  helpers.py   the `h` library     cmdutil.py  lookups with suggestions, validated RNA access     headless.py
server/blender_forge_mcp/     MCP server: app (plumbing), server (core tools), tools_build, tools_anim, tools_pipeline, resources
tests/                        190 tests (see below)
build.py                      builds dist/blender_forge_bridge-<ver>.zip
```

## Tests
`pip install -e "./server[test]" bpy numpy && pytest`. The Blender-dependent tests run the **real add-on on the real `bpy`
module** in a subprocess (bridge → commands → Blender), and `test_mcp_live.py` drives the MCP tools through that same bridge; no
mocks stand in for Blender. Without `bpy` installed those tests skip and a fake-bridge suite still covers protocol,
concurrency, the client and the MCP layer.

## Security model
The bridge binds to **127.0.0.1 only**; set a token to stop other local processes from using it. Code runs with the user's
privileges inside Blender (as with any add-on), but shell/network/file-deletion/session-reset operations are refused unless the
caller explicitly sets `allow_dangerous=true` (and the human confirms, where the client supports it). The scan is a guardrail
against mistakes, not a sandbox against a hostile script. Export/import/render tools write only to paths you give them (or the
temp folder).

## Known limits (read these)
- **Live GUI testing so far:** add-on install, server start, the self-test, viewport capture and the MCP tools were exercised in one real session (Blender 5.2.3 on Windows, Claude Desktop). Other Blender versions and platforms are untested; the 4.2+ target is from the manifest, not from testing.
- The headless `bpy` build ships EEVEE only: Cycles paths (samples, denoise, device) are written defensively but were not rendered in tests.
- Rollback uses Blender's undo stack: it covers scene/data changes, not side effects outside Blender (files written, preferences).
- Restoring a checkpoint reopens the checkpoint file; use `blender_save` with a path to keep the work.
- Rendering blocks Blender's main thread for the duration of one frame; animation jobs yield between frames, so cancel takes effect
  at frame boundaries.
- **Not included (yet):** physics/cloth/fluid simulation and baking, grease pencil, sculpt tools, the video sequencer, texture painting.
  `blender_execute` reaches all of these; there are just no typed tools for them.
- `compare_reference` scores composition, tone and colour, not object correctness: use it to steer, then look at the images.
- The tool surface is large (~18k tokens of schema). Use `--toolsets` to load only what a session needs.
