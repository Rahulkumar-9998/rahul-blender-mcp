"""Typed tools for import/export, quality checks, mesh utilities, reference comparison, renders, jobs, audits, instances."""
import asyncio
import base64
import json
import os
from typing import Any, Literal

from . import app
from .app import (DESTRUCTIVE, READ, WRITE, Context, Image, ToolError, _clean, call, confirm, conn, discover, dumps, mcp, png,
                  run_job)
from .config import Config
from .connection import BlenderConnection

Vec3 = list[float]


# ------------------------------------------------------------------ import / export
@mcp.tool(annotations=WRITE)
async def blender_export(path: str, objects: list[str] | None = None, format: str | None = None,
                         preset: Literal["ue5", "unity", "web"] | None = None, apply_modifiers: bool | None = None,
                         overwrite: bool = True, settings: dict[str, Any] | None = None) -> str:
    """Export to fbx | glb | gltf | obj | usd | stl | ply (format from the extension). `objects` limits the export
    (children included); default is every visible object. preset ue5 = Unreal-friendly FBX (face smoothing, no leaf
    bones, scale applied), unity = Unity FBX, web = optimised glTF. `settings` passes raw exporter options; any option this
    Blender's exporter does not know is listed in `dropped_settings` instead of failing. Run blender_asset_validate first."""
    return dumps(await call("export_scene", _clean({"path": path, "objects": objects, "format": format, "preset": preset,
                                                    "apply_modifiers": apply_modifiers, "overwrite": overwrite,
                                                    "settings": settings}), timeout=600))


@mcp.tool(annotations=WRITE)
async def blender_import(path: str, format: str | None = None, collection: str | None = None,
                         settings: dict[str, Any] | None = None) -> str:
    """Import fbx/glb/gltf/obj/usd/stl/ply. Reports the new objects and triangle count and can move them into `collection`."""
    return dumps(await call("import_file", _clean({"path": path, "format": format, "collection": collection,
                                                   "settings": settings}), timeout=600))


@mcp.tool(annotations=WRITE)
async def blender_blend_file(action: Literal["inspect", "append"], path: str, kind: str = "objects",
                             names: list[str] | None = None, link: bool = False, collection: str | None = None,
                             limit: int = 200) -> str:
    """Work with another .blend. inspect: list its objects/materials/collections/node groups/actions without loading them.
    append: copy (or link=true) datablocks in; kind objects|materials|collections|node_groups|actions|images|worlds|...
    Unknown names return close matches."""
    if action == "inspect":
        return dumps(await call("blend_inspect", {"path": path, "limit": limit}))
    return dumps(await call("blend_append", _clean({"path": path, "kind": kind, "names": names, "link": link,
                                                    "collection": collection})))


# ------------------------------------------------------------------ quality
@mcp.tool(annotations=READ)
async def blender_asset_validate(objects: list[str] | None = None,
                                 budget: Literal["mobile", "web", "game_prop", "game_hero", "film"] | int = "game_prop",
                                 include_clean: bool = False, naming: bool = True) -> str:
    """QA pass over meshes: unapplied scale, duplicate vertices, loose geometry, inverted normals, zero-area faces,
    missing UVs, empty material slots, n-gons, triangle budget, .001 names, absurd sizes. Each finding says which
    blender_asset_fix fix repairs it. Run before exporting."""
    return dumps(await call("asset_validate", _clean({"objects": objects, "budget": budget, "include_clean": include_clean,
                                                      "naming": naming})))


@mcp.tool(annotations=WRITE)
async def blender_asset_fix(objects: list[str] | None = None, fixes: list[str] | None = None,
                            merge_distance: float = 1e-5) -> str:
    """Repair what blender_asset_validate found. fixes: apply_scale, merge_vertices, delete_loose, recalc_normals,
    dissolve_degenerate, unwrap, clean_material_slots, rename (strips .001), triangulate. Default = all except triangulate
    and rename. Shared mesh data is made single-user first. Take a checkpoint before bulk fixes."""
    return dumps(await call("asset_fix", _clean({"objects": objects, "fixes": fixes, "merge_distance": merge_distance})))


@mcp.tool(annotations=WRITE)
async def blender_mesh(action: Literal["stats", "edit", "from_data", "unwrap", "scatter"], object: str | None = None,
                       options: dict[str, Any] | None = None) -> str:
    """Mesh utilities. `options` per action:
    stats: objects [names] -> tris, ngons, loose, non-manifold, duplicates, UV layers per object.
    edit (object): ops [{op, ...}] run in order: subdivide{cuts}, bevel{width,segments}, triangulate, flip_normals,
      recalc_normals, merge_vertices{distance}, delete_loose, smooth_vertices{factor}, extrude_faces{distance},
      inset_faces{thickness}, solidify{thickness}, scale_vertices{factor:[x,y,z]}.
    from_data: name, vertices [[x,y,z]], faces [[i,j,k..]], edges?, uvs? (one [u,v] per face corner), material?, smooth?,
      location?, collection? (indices are validated).
    unwrap: objects [names], method smart|cube|lightmap|unwrap, angle, margin, uv_name ('LightMap' for UE's second channel).
    scatter: source (object), surface (object), count (<=5000), seed, scale [min,max], align_to_normal, random_rotation,
      offset, min_up (0..1, only upward-facing faces), collection, hide_source -> linked instances, deterministic per seed."""
    o = dict(options or {})
    if action == "stats":
        return dumps(await call("mesh_stats", o))
    if action == "edit":
        return dumps(await call("mesh_edit", {"object": object, **o}))
    if action == "from_data":
        return dumps(await call("mesh_from_data", o))
    if action == "unwrap":
        return dumps(await call("uv_unwrap", o))
    return dumps(await call("scatter", o))


# ------------------------------------------------------------------ reference
@mcp.tool(annotations=READ)
async def blender_image_palette(path: str, colors: int = 6) -> str:
    """Dominant colours (hex + share) of an image, a 3x3 grid of average colours showing where each lives, brightness and
    contrast. Use it on a reference image to choose materials and lighting."""
    return dumps(await call("image_palette", {"path": path, "colors": colors}))


@mcp.tool(annotations=READ)
async def blender_compare_reference(reference: str, camera: str | None = None, size: int = 384, samples: int = 16,
                                    engine: str | None = None, out_path: str | None = None) -> list:
    """Render the scene camera at the reference image's aspect and compare. Returns a side-by-side image
    (reference | render | difference) and a report: score, metrics, and the three worst regions with plain-language hints
    ('render is too dark here', 'more red than the reference'). Use it in a loop: build, compare, fix the worst region."""
    d = await call("compare_reference", _clean({"reference": reference, "camera": camera, "size": size, "samples": samples,
                                                "engine": engine, "out_path": out_path}), timeout=600)
    b64 = d.pop("png_base64")
    d.pop("regions", None)
    return [Image(data=base64.b64decode(b64), format="png"), dumps(d)]


# ------------------------------------------------------------------ rendering
@mcp.tool(annotations=WRITE)
async def blender_render_final(path: str | None = None, camera: str | None = None, width: int | None = None,
                               height: int | None = None, percentage: int | None = None, samples: int | None = None,
                               engine: str | None = None, frame: int | None = None, format: str = "PNG",
                               return_image: bool = True) -> list:
    """Render one frame with the scene's own settings (unlike blender_render_preview this is for deliverables) and save it
    to `path`. Overrides are temporary. Blocks Blender while rendering. Warns when the scene has no light (black render)."""
    d = await call("render_final", _clean({"path": path, "camera": camera, "width": width, "height": height,
                                           "percentage": percentage, "samples": samples, "engine": engine, "frame": frame,
                                           "format": format}), timeout=3600)
    out = [dumps(d)]
    if return_image and d.get("bytes", 0) < 6_000_000 and format.upper() in ("PNG", "JPEG"):
        try:
            with open(d["path"], "rb") as f:
                out.insert(0, Image(data=f.read(), format=format.lower().replace("jpeg", "jpeg")))
        except OSError:
            pass                                                   # remote bridge: the file is not on this machine
    return out


@mcp.tool(annotations=WRITE)
async def blender_render_animation(ctx: Context, path: str | None = None, start: int | None = None, end: int | None = None,
                                   step: int = 1, width: int | None = None, height: int | None = None,
                                   samples: int | None = None, engine: str | None = None, format: str = "PNG",
                                   prefix: str = "frame_", skip_existing: bool = False, wait: bool = True) -> str:
    """Render an image sequence (frame_0001.png ...) - the right input for After Effects / Premiere / ffmpeg. Runs as a
    cancellable job with progress; cancelling this call stops the job (frames already written stay). wait=false returns at
    once with a job id: follow it with blender_job. skip_existing=true resumes an interrupted render."""
    snap = await run_job(ctx, "render_animation", _clean({"path": path, "start": start, "end": end, "step": step, "width": width,
                                                          "height": height, "samples": samples, "engine": engine,
                                                          "format": format, "prefix": prefix,
                                                          "skip_existing": skip_existing or None}), wait=wait)
    return dumps(snap)


@mcp.tool(annotations=WRITE)
async def blender_turntable(ctx: Context, objects: list[str] | None = None, path: str | None = None, frames: int = 36,
                            elevation: float = 20.0, lens: float = 50.0, margin: float = 1.15, width: int | None = None,
                            height: int | None = None, samples: int | None = None, engine: str | None = None,
                            format: str = "PNG", wait: bool = True) -> str:
    """Orbit a temporary camera 360 degrees around `objects` (default all meshes) and write an image sequence. The scene
    camera and scene are restored afterwards, even if cancelled. Same job semantics as blender_render_animation."""
    snap = await run_job(ctx, "turntable", _clean({"objects": objects, "path": path, "frames": frames, "elevation": elevation,
                                                   "lens": lens, "margin": margin, "width": width, "height": height,
                                                   "samples": samples, "engine": engine, "format": format}), wait=wait)
    return dumps(snap)


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_job(action: Literal["status", "cancel", "list"] = "list", id: str | None = None) -> str:
    """Background jobs (renders). list shows all with progress; status(id) one job with its result or error; cancel(id)
    stops it between frames."""
    if action == "list":
        return dumps(await call("job_list"))
    if not id:
        raise ToolError(f"action={action!r} needs `id`")
    return dumps(await call("job_status" if action == "status" else "job_cancel", {"id": id}))


# ------------------------------------------------------------------ audits & knowledge
@mcp.tool(annotations=READ)
async def blender_scene_report() -> str:
    """One-call health overview: object counts by type, triangles and heaviest meshes, bounds, materials used/unused, texture
    memory, lights, cameras, animation, plus a prioritised issue list (missing files, no lights, unapplied scale, ...)."""
    return dumps(await call("scene_report"))


@mcp.tool(annotations=WRITE)
async def blender_file_audit(fix: Literal["make_relative", "pack"] | None = None) -> str:
    """Missing textures/libraries/fonts and absolute paths. fix=make_relative (needs a saved .blend) or pack (embeds all
    external files into the .blend)."""
    return dumps(await call("file_audit", _clean({"fix": fix})))


@mcp.tool(annotations=READ)
async def blender_api_search(query: str, kinds: list[Literal["types", "operators", "properties"]] | None = None,
                             limit: int = 15) -> str:
    """Search THIS Blender's API by keywords: 'bevel modifier width' -> bpy.types.BevelModifier.width. Finds types, operators
    and properties with descriptions. Use when you do not know what something is called in the running version."""
    return dumps(await call("api_search", _clean({"query": query, "kinds": kinds, "limit": limit})))


# ------------------------------------------------------------------ several Blenders
@mcp.tool(annotations=READ)
async def blender_instances(extra_ports: list[int] | None = None) -> str:
    """Find running Forge bridges (ports 9877-9886, plus any `extra_ports`): which file/scene each has open and which one
    this server is using. Start a second Blender's server on another port from its Forge panel."""
    ports = sorted(set(range(9877, 9887)) | {int(p) for p in (extra_ports or [])} | {conn().cfg.port})
    found = await asyncio.to_thread(discover, conn().cfg.host, ports, conn().cfg.token)
    return dumps({"instances": found, "using_port": conn().cfg.port})


@mcp.tool(annotations=WRITE)
async def blender_connect(port: int) -> str:
    """Switch this server to another Blender instance (see blender_instances). Subsequent tools act on that Blender."""
    cfg = conn().cfg
    new = BlenderConnection(Config(host=cfg.host, port=int(port), token=cfg.token, timeout=cfg.timeout,
                                   connect_timeout=cfg.connect_timeout))
    try:
        info, _ = await asyncio.to_thread(new.request, "session_info", {}, 10)
    except Exception as e:  # noqa: BLE001
        raise ToolError(f"no Blender bridge answered on port {port}: {getattr(e, 'message', e)}") from None
    app.set_connection(new)
    return dumps({"connected": port, "file": info.get("file"), "blender": info.get("blender_version"), "scene": info.get("scene")})


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_new_scene(ctx: Context, empty: bool = True, confirm_reset: bool = False) -> str:
    """Throw away the current file's contents and start fresh (empty=true: nothing in it; false: Blender's default scene).
    Asks the user to confirm when the client supports it; otherwise it needs confirm_reset=true. An automatic checkpoint is
    taken first, so blender_checkpoint(action='restore') can undo it."""
    answer = await confirm(ctx, "Blender Forge wants to discard everything in the open Blender file and start a new scene. "
                                "A checkpoint is saved first. Continue?")
    if answer is False:
        raise ToolError("cancelled: the user declined the reset")
    if answer is None and not confirm_reset:
        raise ToolError("this discards the open scene; call again with confirm_reset=true if the user asked for it "
                        "(a checkpoint is taken first)")
    ck = await call("checkpoint_create", {"name": "before-new-scene"}, timeout=300)
    res = await call("session_reset", {"confirm": True, "empty": empty})
    return dumps({"checkpoint": ck, **(res if isinstance(res, dict) else {"result": res})})
