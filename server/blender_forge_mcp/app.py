"""Shared plumbing: the MCP server object, the (replaceable) Blender connection, error formatting, helpers."""
import asyncio
import base64
import json
import os

try:  # mcp >= 2.0
    from mcp.server.mcpserver import Context, Image, MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP as _Server, Image
    from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from .config import Config
from .connection import BlenderConnection, BridgeError

INSTRUCTIONS = """\
Drives a live Blender session through the Forge Bridge add-on.

Workflow:
1. Call blender_session_info first (Blender version, file, scene, epoch). Any later 'session_warnings'
   mean Blender was restarted/reloaded: re-inspect before assuming earlier work still exists.
2. Prefer the typed tools (blender_object_create, blender_material, blender_modifier, blender_animation, blender_rig,
   blender_camera, blender_light_rig, blender_export ...): they validate input, list the valid choices when you get
   one wrong, and never half-apply. Use blender_execute for anything they do not cover: it is transactional (rolled back
   on error) with a persistent namespace and the `h` helper library (blender_helpers_doc).
3. Unsure an API exists in THIS Blender version? blender_api_search / blender_api_check / blender_describe_rna /
   blender_node_sockets ask the running Blender instead of guessing. Blender 4.x vs 5.x differ.
4. Verify visually: blender_render_views (multi-angle, fast, needs no lights), blender_render_preview (scene camera), and
   blender_compare_reference when there is a reference image. A scene with no lights and no world renders black: use
   blender_light_rig / blender_world first.
5. Before risky or bulk work: blender_checkpoint(action='create'). Long renders are jobs: blender_render_animation and
   blender_turntable report progress and can be cancelled; blender_job lists them.
6. Several Blenders open? blender_instances lists them, blender_connect switches.
7. Finish with blender_asset_validate (quality) and blender_scene_report (overview) before exporting.
Resources (blender://session, blender://scene/report, blender://helpers ...) and prompts (build_from_reference,
optimize_for_ue5, rig_and_animate, turntable_render, scene_audit) are available for clients that support them.
"""

mcp = _Server("blender-forge", instructions=INSTRUCTIONS)
_conn = None

READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCTIVE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


def conn():
    global _conn
    if _conn is None:
        _conn = BlenderConnection(Config.from_env())
    return _conn


# ---------------------------------------------------------------- plumbing
def format_error(e):
    d = e.details
    lines = [f"{e.type}: {e.message}"]
    if d.get("line"):
        lines.append(f"  at line {d['line']}: {d.get('source_line')}")
    for f in d.get("findings") or []:
        lines.append(f"  - line {f.get('line')}: {f['message']}")
    for hnt in d.get("hints") or []:
        lines.append(f"  HINT {hnt['problem']} -> {hnt['fix']}")
    if d.get("hint"):
        lines.append(f"  HINT {d['hint']}")
    if d.get("fix"):
        lines.append(f"  FIX {d['fix']}")
    for key in ("suggestions", "available", "valid"):
        if d.get(key):
            lines.append(f"  {key}: {d[key]}")
    if "rolled_back" in d:
        if d.get("rolled_back"):
            lines.append("  Rolled back: scene restored to its state before this run"
                         + (" (verified)." if d.get("rollback_verified") else " (could not verify)."))
            if d.get("namespace_reset"):
                lines.append("  Persistent variables were reset; re-create them if needed.")
        elif d.get("note"):
            lines.append(f"  {d['note']}")
    if d.get("stdout"):
        lines.append("  stdout before error:\n    " + str(d["stdout"]).replace("\n", "\n    "))
    if d.get("traceback") and not d.get("line"):
        lines.append(str(d["traceback"]))
    warns = conn().take_warnings()
    lines += [f"  SESSION WARNING: {w}" for w in warns]
    return "\n".join(lines)


async def call(cmd, params=None, timeout=None):
    """Run a bridge command off the event loop. Returns data; raises ToolError (visible to the model) with a readable message."""
    c = conn()
    try:
        data, _meta = await asyncio.to_thread(c.request, cmd, params or {}, timeout)
    except BridgeError as e:
        raise ToolError(format_error(e)) from None
    return data


def dumps(data):
    out = {"data": data} if not isinstance(data, dict) else dict(data)
    warns = conn().take_warnings()
    if warns:
        out = {"session_warnings": warns, **out}
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def png(b64):
    return Image(data=base64.b64decode(b64), format="png")


def _clean(d):
    """Drop None values so the bridge applies its own defaults."""
    return {k: v for k, v in d.items() if v is not None}


def set_connection(c):
    global _conn
    _conn = c


# ---------------------------------------------------------------- long jobs with progress
async def _progress(ctx, progress, total, message):
    if ctx is None:
        return
    try:
        await ctx.report_progress(progress, total, message)
    except Exception:  # noqa: BLE001 - client did not ask for progress, or it went away; never fail the job over it
        pass


async def run_job(ctx, cmd, params, wait=True, wait_timeout=3600.0, poll=0.4):
    """Start a bridge job. With wait=True, poll it, relay progress to the client, and cancel the Blender job if the
    client cancels this tool call. Returns the final job snapshot (or the running one if wait_timeout passes)."""
    snap = await call(cmd, params, timeout=60)
    if not wait:
        snap["note"] = "running in the background: poll with blender_job(action='status', id=...)"
        return snap
    jid, waited = snap["id"], 0.0
    try:
        while snap["state"] in ("queued", "running"):
            if waited >= wait_timeout:
                snap["note"] = f"still running after {wait_timeout:.0f}s; keep polling with blender_job(action='status', id={jid!r})"
                return snap
            await asyncio.sleep(poll)
            waited += poll
            snap = await call("job_status", {"id": jid}, timeout=30)
            await _progress(ctx, snap.get("progress", 0), snap.get("total") or None, snap.get("message", ""))
    except asyncio.CancelledError:
        try:
            await asyncio.shield(call("job_cancel", {"id": jid}, timeout=10))
        finally:
            raise
    if snap["state"] == "failed":
        err = snap.get("error") or {}
        raise ToolError(f"job {jid} ({snap.get('kind')}) failed: {err.get('type')}: {err.get('message')}")
    return snap


# ---------------------------------------------------------------- confirmation (elicitation) with a safe fallback
async def confirm(ctx, message):
    """Ask the human to confirm. True/False when the client supports elicitation and answered; None when it cannot ask
    (then the caller falls back to its explicit `confirm`/`allow_dangerous` parameter)."""
    if ctx is None:
        return None
    try:
        from pydantic import BaseModel

        class _Confirm(BaseModel):
            confirm: bool = False

        res = await ctx.elicit(message=message, schema=_Confirm)
    except Exception:  # noqa: BLE001 - client has no elicitation support
        return None
    if getattr(res, "action", None) != "accept":
        return False
    return bool(getattr(getattr(res, "data", None), "confirm", False))


# ---------------------------------------------------------------- several Blender instances
PORT_RANGE = range(9877, 9887)


def discover(host="127.0.0.1", ports=PORT_RANGE, token=""):
    """Find running bridges. Each is asked for session_info; unreachable ports are skipped quickly."""
    found = []
    for port in ports:
        c = BlenderConnection(Config(host=host, port=port, token=token, timeout=4, connect_timeout=0.25))
        try:
            info, meta = c.request("session_info", {}, timeout=4)
            found.append({"port": port, "file": info.get("file") or info.get("blend_file"), "blender": info.get("blender_version"),
                          "scene": info.get("scene"), "session_id": meta.get("session_id"), "epoch": meta.get("epoch"),
                          "current": port == conn().cfg.port})
        except BridgeError as e:
            if e.type not in ("NotConnected", "ConnectionLost"):
                found.append({"port": port, "error": f"{e.type}: {e.message}"})
        finally:
            c.close()
    return found
