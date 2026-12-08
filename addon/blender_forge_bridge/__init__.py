bl_info = {
    "name": "Forge Bridge (MCP)",
    "author": "Rahul + Claude",
    "version": (2, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D Viewport > Sidebar > Forge",
    "description": "Local bridge that lets an MCP server drive Blender safely: transactional "
                   "execution, checkpoints, camera renders, and live API introspection.",
    "category": "Interface",
}

import os

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, IntProperty, StringProperty

from .state import state
from .core.registry import COMMANDS
from .core.server import BridgeServer


# ------------------------------------------------------------------ settings
class ForgePreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    port: IntProperty(name="Port", default=9877, min=1024, max=65535)
    token: StringProperty(name="Token", subtype="PASSWORD",
                          description="Optional shared secret; must match BLENDER_FORGE_TOKEN of the MCP server")
    auto_start: BoolProperty(name="Start automatically", default=True)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "port")
        col.prop(self, "token")
        col.prop(self, "auto_start")
        if not self.token:
            col.label(text="No token set: any local process can control Blender (localhost only).", icon="ERROR")


def _prefs():
    return bpy.context.preferences.addons[__package__].preferences


# -------------------------------------------------------------------- server
def _meta():
    from .commands.session import meta
    return meta()


def start_server():
    if state.server and state.server.running:
        return state.server
    from . import commands  # noqa: F401  (registers all commands)
    p = _prefs()
    token = p.token or os.environ.get("BLENDER_FORGE_TOKEN", "")
    srv = BridgeServer(COMMANDS, "127.0.0.1", p.port, token, meta=_meta,
                       log=lambda m: print("[forge]", m), jobs=state.jobs)
    srv.start()
    state.server = srv
    return srv


def stop_server():
    if state.server:
        state.server.stop()
        state.server = None


def _pump():
    srv = state.server
    return srv.pump() if srv and srv.running else 0.25


@persistent
def _on_load(_dummy):
    """A file load/reset replaced the scene: references are stale, clients must notice."""
    state.namespace.clear()
    if state.expect_reload:
        state.expect_reload = False
    else:
        state.epoch += 1


def _autostart():
    try:
        if _prefs().auto_start:
            start_server()
    except Exception as e:
        print("[forge] could not start:", e)
    return None


# ----------------------------------------------------------------------- UI
class FORGE_OT_start(bpy.types.Operator):
    bl_idname, bl_label = "forge.start_server", "Start Forge Server"

    def execute(self, context):
        try:
            start_server()
        except OSError as e:
            self.report({"ERROR"}, f"Cannot start: {e}")
            return {"CANCELLED"}
        return {"FINISHED"}


class FORGE_OT_stop(bpy.types.Operator):
    bl_idname, bl_label = "forge.stop_server", "Stop Forge Server"

    def execute(self, context):
        stop_server()
        return {"FINISHED"}


class FORGE_PT_panel(bpy.types.Panel):
    bl_label, bl_idname = "Forge Bridge", "FORGE_PT_panel"
    bl_space_type, bl_region_type, bl_category = "VIEW_3D", "UI", "Forge"

    def draw(self, context):
        col, srv = self.layout.column(), state.server
        if srv and srv.running:
            col.label(text=f"Running on 127.0.0.1:{srv.port}", icon="CHECKMARK")
            col.label(text=f"Requests: {srv.requests}   Last: {srv.last_command or '-'}")
            col.label(text=f"Epoch: {state.epoch}   Session: {state.session_id}")
            col.label(text=f"Checkpoints: {len(state.checkpoints)}")
            col.operator("forge.stop_server", icon="PAUSE")
        else:
            col.label(text="Stopped", icon="X")
            col.operator("forge.start_server", icon="PLAY")


CLASSES = (ForgePreferences, FORGE_OT_start, FORGE_OT_stop, FORGE_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(_pump, first_interval=0.1, persistent=True)
    bpy.app.timers.register(_autostart, first_interval=0.5)


def unregister():
    stop_server()
    if bpy.app.timers.is_registered(_pump):
        bpy.app.timers.unregister(_pump)
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
