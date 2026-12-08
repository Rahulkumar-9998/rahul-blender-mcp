"""MCP resources (read-only context a client can attach), prompts (ready-made workflows) and argument completion."""
import json

from mcp.types import Completion, PromptReference, ResourceTemplateReference

from .app import ToolError, call, mcp


async def _json(cmd, params=None, timeout=None):
    return json.dumps(await call(cmd, params or {}, timeout), ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ resources
@mcp.resource("blender://session", name="session", mime_type="application/json",
              description="Blender version, open file, scene, engine, object counts, camera, epoch and checkpoints.")
async def res_session() -> str:
    return await _json("session_info")


@mcp.resource("blender://scene/tree", name="scene-tree", mime_type="application/json",
              description="Collections and every object (brief): type, transform, dimensions, parent.")
async def res_tree() -> str:
    return await _json("scene_tree", {"brief": True, "limit": 400})


@mcp.resource("blender://scene/report", name="scene-report", mime_type="application/json",
              description="Health overview: counts, triangles, materials, textures, lights, animation and a prioritised issue list.")
async def res_report() -> str:
    return await _json("scene_report")


@mcp.resource("blender://render/settings", name="render-settings", mime_type="application/json",
              description="Engine, resolution, samples, output format, colour management, with the valid choices.")
async def res_render() -> str:
    return await _json("render_settings_get", {"enums": True})


@mcp.resource("blender://checkpoints", name="checkpoints", mime_type="application/json",
              description="Named whole-scene snapshots that blender_checkpoint(action='restore') can return to.")
async def res_checkpoints() -> str:
    return await _json("checkpoint_list")


@mcp.resource("blender://helpers", name="helpers", mime_type="application/json",
              description="Signatures and docs of the `h` helper library available inside blender_execute.")
async def res_helpers() -> str:
    return await _json("helpers_doc")


@mcp.resource("blender://api-notes", name="api-notes", mime_type="application/json",
              description="API changes that apply to the running Blender version, with the fix for each.")
async def res_notes() -> str:
    return await _json("api_notes")


@mcp.resource("blender://materials", name="materials", mime_type="application/json",
              description="Every material with user counts and key PBR values.")
async def res_materials() -> str:
    return await _json("material_list")


@mcp.resource("blender://object/{name}", name="object", mime_type="application/json",
              description="Deep details of one object: mesh stats, UVs, materials, modifiers, constraints, bones, animation.")
async def res_object(name: str) -> str:
    return await _json("inspect_object", {"name": name})


@mcp.resource("blender://api/{type_name}", name="api-type", mime_type="application/json",
              description="Properties and functions of a bpy.types class on this Blender version (e.g. Material, BevelModifier).")
async def res_api(type_name: str) -> str:
    return await _json("describe_rna", {"type_name": type_name})


# ------------------------------------------------------------------ completion
@mcp.completion()
async def complete(ref, argument, context):
    """Offer real object names for blender://object/{name} and real type names for blender://api/{type_name}."""
    try:
        if isinstance(ref, ResourceTemplateReference) and argument.name == "name":
            d = await call("find_objects", {"name_contains": argument.value or "", "limit": 40})
            rows = d.get("objects") if isinstance(d, dict) else d
            names = [r["name"] if isinstance(r, dict) else str(r) for r in (rows or [])]
            return Completion(values=names[:40], total=len(names), has_more=False)
        if isinstance(ref, ResourceTemplateReference) and argument.name == "type_name":
            d = await call("api_search", {"query": argument.value or "Object", "kinds": ["types"], "limit": 20})
            return Completion(values=[r["name"].split(".")[-1] for r in d["results"]], has_more=False)
    except ToolError:
        pass
    return None


# ------------------------------------------------------------------ prompts
@mcp.prompt(name="build_from_reference", description="Model a scene from a reference image, checking against it as you go.")
def build_from_reference(image_path: str, subject: str = "the scene in the image") -> str:
    return f"""Build {subject} in Blender from the reference image at {image_path}.

1. blender_session_info, then blender_scene_report to see what already exists (do not delete anything the user did not ask you to).
2. blender_image_palette on the reference: note the dominant colours and where each lives. Study the image for layout, proportions and
   the camera angle; write down the objects you will need and their approximate real-world sizes (metres).
3. blender_checkpoint(action='create', name='before-build').
4. Block out large forms first with blender_object_create (walls, floor, major furniture), in a collection per room/area, named clearly.
5. Materials: blender_material_create / blender_material(action='preset') using the palette colours.
6. Camera: blender_object_create(kind='camera') + blender_camera(action='set') to match the reference viewpoint, then
   blender_world and blender_light_rig so the render is not black.
7. Loop: blender_compare_reference(reference=...) -> look at the sheet and the worst regions -> fix the biggest difference -> repeat
   until the score stops improving (3-5 rounds is typical). Also check geometry with blender_render_views.
8. Detail pass (props, trim, bevels via blender_modifier), then blender_asset_validate and blender_scene_report.
Report what matches, what does not, and what you would do next."""


@mcp.prompt(name="optimize_for_ue5", description="Validate, repair and export objects as an Unreal Engine 5-ready FBX.")
def optimize_for_ue5(objects: str = "all visible objects", export_path: str = "") -> str:
    dest = export_path or "a path the user gave (ask if none)"
    return f"""Prepare {objects} for Unreal Engine 5 and export to {dest}.

1. blender_scene(action='settings') - confirm unit system METRIC and scale 1.0 (UE uses centimetres; the FBX preset handles the conversion).
2. blender_asset_validate(budget='game_prop' or 'game_hero' as appropriate). Read every finding.
3. blender_checkpoint(action='create', name='before-ue5-fix'), then blender_asset_fix for the fixable findings
   (apply_scale, merge_vertices, delete_loose, recalc_normals, unwrap, clean_material_slots).
4. Meshes need a second UV channel for lightmaps if they are static: blender_mesh(action='unwrap', options={{method:'lightmap', uv_name:'LightMap'}}).
5. Check names (no spaces, no .001), pivots (blender_object_edit action='origin'), and that materials have sensible names (UE makes one slot per material).
6. Re-run blender_asset_validate until there are no errors, then blender_export(preset='ue5', path=...). Read `dropped_settings` and tell the
   user anything the installed exporter ignored.
7. Summarise: triangle counts, fixes applied, file path and size."""


@mcp.prompt(name="rig_and_animate", description="Rig a subject with bones and give it a looping animation.")
def rig_and_animate(subject: str, motion: str = "gentle wind sway") -> str:
    return f"""Rig {subject} and animate it with: {motion}.

1. blender_inspect_object / blender_scene_tree to learn the subject's size and parts.
2. Plan bones along the natural structure (root at the base, chain upward; for branches add child bones). Use blender_armature_create with
   bone heads/tails in the armature's local space; keep each bone at least a few centimetres long.
3. blender_rig(action='bind', options={{meshes:[...], method:'auto'}}). If it warns about missing weights, use method='envelope' or check bone placement.
4. Test the rig: blender_rig(action='pose', ...) rotating about the bone's local X or Z (Y only twists), render with blender_render_views, then reset_pose.
5. Animate: blender_animation(action='preset', options={{kind:'sway', bones:[base..tip], length:120}}) or keyframe by hand; check the loop with
   blender_animation(action='keyframes').
6. blender_animation(action='settings', options={{start:1, end:120, fps:24}}). Preview a few frames with blender_render_final(frame=...).
Mention the frame range, fps, and that the animation loops seamlessly."""


@mcp.prompt(name="turntable_render", description="Render a turntable image sequence of a subject, ready for After Effects.")
def turntable_render(subject: str = "the main object", frames: int = 72, output_dir: str = "") -> str:
    return f"""Render a turntable of {subject}.

1. blender_scene_report to check lights/world exist; if not, blender_world + blender_light_rig(preset='studio') so the frames are not black.
2. blender_render_settings(action='set', engine=..., width=1920, height=1080, samples=64) (use EEVEE unless the user wants Cycles).
3. blender_render_views for a quick look before spending render time.
4. blender_turntable(objects=[...], frames={frames}, path={output_dir or 'a folder the user gave'}) - progress is streamed; the user can cancel.
5. Report the folder, frame count and fps (24 or 30). Image sequences import directly into After Effects (File > Import > Sequence)."""


@mcp.prompt(name="scene_audit", description="Audit a Blender file for problems and propose fixes without changing anything.")
def scene_audit() -> str:
    return """Audit the open Blender file. Change nothing.

1. blender_scene_report, blender_file_audit, blender_asset_validate (budget 'game_prop' unless the user says otherwise).
2. blender_list_data for materials and images: look for duplicates (.001), unused data, huge textures.
3. Check the lighting/camera/world setup and animation range for obvious problems.
Give a short prioritised list: what is wrong, why it matters, and the exact tool call that would fix it. Ask before applying anything."""
