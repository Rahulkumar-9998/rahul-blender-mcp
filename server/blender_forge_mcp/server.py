"""Blender Forge MCP server (stdio). Every tool is a thin, well-described wrapper over a bridge command."""
import argparse
import asyncio
import os

from .app import (DESTRUCTIVE, READ, WRITE, Context, ToolError, call, confirm, conn, dumps, mcp, png)  # noqa: F401  (re-exported)
from .app import _clean  # noqa: F401

# ------------------------------------------------------------------- tools
@mcp.tool(annotations=READ)
async def blender_session_info() -> str:
    """Blender version, open file, scene, render engine, object counts, camera, epoch/session id and checkpoints.
    Call this first, and again whenever a 'session_warnings' entry appears."""
    return dumps(await call("session_info"))


@mcp.tool(annotations=READ)
async def blender_health() -> str:
    """Liveness check that works even while Blender is busy: reports whether a command is running, for how
    long, and the queue depth. Use it when another call times out."""
    return dumps(await asyncio.to_thread(conn().ping))


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_execute(ctx: Context, code: str, transactional: bool = True, persistent: bool = True,
                          allow_dangerous: bool = False, timeout: float = 120.0) -> str:
    """Run Python inside Blender.

    - Namespace has bpy, bmesh, math, mathutils, Vector/Matrix/Euler/Quaternion/Color and `h` (helper library,
      see blender_helpers_doc). Assign to `result` or end with an expression to return data; print() is captured.
    - transactional=True (default): one undo step per run; on any error the scene is rolled back and you get the
      failing line, hints for Blender-version API changes, and the stdout so far. Persistent variables are reset
      after a rollback.
    - persistent=True keeps variables between calls (helpers, material dicts, object refs).
    - The reply includes `changes` (objects created/removed/modified), `lint` warnings found before running
      (e.g. APIs removed in this Blender version), and any `checkpoint` taken automatically before risky code.
    - Shell/network/file-deleting/session-resetting operations are refused unless allow_dangerous=true; only set
      it when the user explicitly asked for that.
    Prefer the data API (bpy.data, bmesh) over bpy.ops. Keep scripts focused; split large builds into steps and
    verify with blender_render_views."""
    if allow_dangerous:                                    # a human gets the last word when the client can ask
        if await confirm(ctx, "Run code that is normally blocked (shell, network, file deletion or session reset)?\n\n"
                              + code[:600]) is False:
            raise ToolError("cancelled: the user declined to run this code")
    return dumps(await call("execute", {"code": code, "transactional": transactional,
                                        "persistent": persistent, "allow_dangerous": allow_dangerous},
                            timeout=timeout))


@mcp.tool(annotations=READ)
async def blender_scene_tree(type: str | None = None, name_contains: str | None = None,
                             collection: str | None = None, brief: bool = False, limit: int = 300) -> str:
    """Scene overview: collection tree, overall bounding box, and per-object transform, dimensions, parent,
    materials, modifiers, vertex/face counts. Filter by type (MESH, LIGHT, CAMERA, EMPTY, ARMATURE, CURVE...),
    name substring, or collection. Use brief=true for large scenes."""
    return dumps(await call("scene_tree", {"type": type, "name_contains": name_contains,
                                           "collection": collection, "brief": brief, "limit": limit}))


@mcp.tool(annotations=READ)
async def blender_inspect_object(name: str) -> str:
    """Deep details of one object: mesh stats, UV layers, vertex groups, material node summary, constraints,
    armature bones, animation (action, F-curve count, frame range, data paths), custom properties."""
    return dumps(await call("inspect_object", {"name": name}))


@mcp.tool(annotations=READ)
async def blender_list_data(kind: str = "materials") -> str:
    """List data-blocks with user counts and orphan flags. kind: objects, meshes, materials, images, actions,
    armatures, cameras, lights, collections, node_groups, curves, textures, worlds."""
    return dumps(await call("list_data", {"kind": kind}))


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_purge_orphans() -> str:
    """Delete unused data-blocks (zero users, no fake user)."""
    return dumps(await call("purge_orphans"))


@mcp.tool(annotations=READ)
async def blender_api_check(paths: list[str]) -> str:
    """Ask the running Blender whether API paths exist. Examples: 'bpy.types.Action.fcurves',
    'bpy.types.Mesh.use_auto_smooth', 'bpy.ops.mesh.primitive_cube_add'. Append '=VALUE' to validate an enum, e.g.
    'bpy.types.RenderSettings.engine=BLENDER_EEVEE_NEXT' (returns the valid values). Use this instead of guessing
    when code might depend on the Blender version."""
    return dumps(await call("api_check", {"paths": paths}))


@mcp.tool(annotations=READ)
async def blender_describe_rna(type_name: str, filter: str | None = None) -> str:
    """List properties (type, enum values, read-only, description) and functions of a bpy.types class, e.g.
    'Material', 'Action', 'ShaderNodeTexNoise', 'RenderSettings'. `filter` narrows by substring."""
    return dumps(await call("describe_rna", {"type_name": type_name, "filter": filter}))


@mcp.tool(annotations=READ)
async def blender_node_sockets(node_type: str) -> str:
    """Real input/output socket names and defaults of a node type on this Blender version, e.g.
    'ShaderNodeBsdfPrincipled', 'ShaderNodeTexNoise', 'GeometryNodeMeshCube'. Socket names change between versions."""
    return dumps(await call("node_sockets", {"node_type": node_type}))


@mcp.tool(annotations=READ)
async def blender_api_notes() -> str:
    """Known API changes that apply to this Blender version, with fixes (also surfaced automatically as lint)."""
    return dumps(await call("api_notes"))


@mcp.tool(annotations=READ)
async def blender_helpers_doc() -> str:
    """Signatures and docs of the `h` helper library available inside blender_execute."""
    return dumps(await call("helpers_doc"))


@mcp.tool(annotations=READ)
async def blender_render_preview(camera: str | None = None, width: int = 960, height: int | None = None,
                                 samples: int = 16, engine: str | None = None) -> list:
    """Render the scene camera (or the named camera object) and return the image. engine: EEVEE, CYCLES or
    WORKBENCH (default: the scene's engine). Settings are restored afterwards."""
    d = await call("render_preview", {"camera": camera, "width": width, "height": height,
                                      "samples": samples, "engine": engine}, timeout=600)
    return [png(d["png_base64"]),
            f"{d['width']}x{d['height']} {d['engine']} camera={d['camera']} in {d['elapsed_ms']} ms"]


@mcp.tool(annotations=READ)
async def blender_render_views(views: list[str] | None = None, objects: list[str] | None = None,
                               width: int = 640, orthographic: bool = False, engine: str | None = None,
                               samples: int = 8) -> list:
    """Render the scene (or just `objects`) from several fixed angles with a temporary camera, framed
    automatically. views: front, back, left, right, top, bottom, iso, iso_back (default front/right/top/iso).
    Uses the fast Workbench engine by default, so it works with no lights. Best way to check geometry and layout."""
    d = await call("render_views", {"views": views, "objects": objects, "width": width,
                                    "orthographic": orthographic, "engine": engine or "WORKBENCH",
                                    "samples": samples}, timeout=600)
    out = []
    for im in d["images"]:
        out += [f"view: {im['view']}", png(im["png_base64"])]
    out.append(f"{d['width']}x{d['height']}, scene radius {d['radius']} m, center {d['center']}")
    return out


@mcp.tool(annotations=READ)
async def blender_viewport_capture(width: int = 960) -> list:
    """Capture what the user's 3D Viewport currently shows (their view angle and shading)."""
    d = await call("viewport_capture", {"width": width}, timeout=120)
    return [png(d["png_base64"]), f"{d['width']}x{d['height']}"]


@mcp.tool(annotations=WRITE)
async def blender_selftest() -> str:
    """Run the add-on's built-in self test inside Blender (helpers, execute + rollback, introspection, renders,
    checkpoints) in a temporary scene and report pass/fail per test. Run it once after installing or upgrading
    Blender or the add-on. A checkpoint of the current file is taken first."""
    return dumps(await call("selftest", timeout=300))


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_checkpoint(action: str = "list", name: str | None = None, id: str | None = None) -> str:
    """Whole-scene file snapshots. action: 'create' (name optional), 'list', 'restore' (id), 'delete' (id).
    Restoring reopens the checkpoint file: the scene returns exactly, but the file path becomes the temporary
    checkpoint, so use blender_save with a filepath to keep the work."""
    cmd = {"create": "checkpoint_create", "list": "checkpoint_list",
           "restore": "checkpoint_restore", "delete": "checkpoint_delete"}.get(action)
    if cmd is None:
        raise ToolError("action must be one of: create, list, restore, delete")
    return dumps(await call(cmd, {"name": name, "id": id}, timeout=300))


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_undo(steps: int = 1, redo: bool = False) -> str:
    """Undo (or redo) steps in Blender's history. Each blender_execute run is one step. Resets persistent variables."""
    return dumps(await call("undo", {"steps": steps, "redo": redo}))


@mcp.tool(annotations=WRITE)
async def blender_save(filepath: str | None = None, copy: bool | None = None) -> str:
    """Save the .blend. With filepath: Save As (copy=true writes a copy and keeps the current file open).
    Without: saves the current file in place (fails if it was never saved)."""
    return dumps(await call("save", {"filepath": filepath, **({"copy": copy} if copy is not None else {})}))


# Tool groups register themselves on import.
from . import tools_build, tools_anim, tools_pipeline, resources  # noqa: E402,F401


def toolset_names():
    """Tool names per group, so a client with a small context budget can load only what it needs."""
    import sys
    me = sys.modules[__name__]
    def names(m):
        return sorted(n for n, v in vars(m).items() if n.startswith("blender_") and callable(v))
    return {"core": names(me), "build": names(tools_build), "anim": names(tools_anim), "pipeline": names(tools_pipeline)}


def apply_toolsets(spec):
    """spec: comma list of core,build,anim,pipeline (core is always kept). Removes the other tools from this server."""
    groups = toolset_names()
    want = {x.strip() for x in spec.split(",") if x.strip()} | {"core"}
    unknown = want - set(groups)
    if unknown:
        raise SystemExit(f"unknown toolset(s) {sorted(unknown)}; choose from {sorted(groups)}")
    for g, names in groups.items():
        if g not in want:
            for n in names:
                mcp.remove_tool(n)
    return sorted(want)


def main():
    p = argparse.ArgumentParser(prog="blender-forge-mcp", description=__doc__)
    p.add_argument("--host"), p.add_argument("--port", type=int), p.add_argument("--token")
    p.add_argument("--transport", default="stdio", choices=["stdio", "sse", "streamable-http"])
    p.add_argument("--toolsets", default=os.environ.get("BLENDER_FORGE_TOOLSETS", ""),
                   help="comma list of core,build,anim,pipeline (default: all). Smaller sets save context tokens.")
    a = p.parse_args()
    if a.toolsets:
        apply_toolsets(a.toolsets)
    if a.host:
        os.environ["BLENDER_FORGE_HOST"] = a.host
    if a.port:
        os.environ["BLENDER_FORGE_PORT"] = str(a.port)
    if a.token:
        os.environ["BLENDER_FORGE_TOKEN"] = a.token
    mcp.run(a.transport)


if __name__ == "__main__":
    main()
