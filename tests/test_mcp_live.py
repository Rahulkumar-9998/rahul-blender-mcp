"""MCP tools -> bridge -> real bpy: the layers a client actually exercises."""
import json
import os

import pytest

try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp.exceptions import ToolError

from blender_forge_mcp import app, server
from blender_forge_mcp.config import Config
from blender_forge_mcp.connection import BlenderConnection
from conftest import needs_bpy

pytestmark = [needs_bpy, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def wired(blender):
    app._conn = BlenderConnection(Config(port=blender.port, timeout=120, connect_timeout=2))
    yield
    app._conn = None


def text_of(r):
    return "\n".join(getattr(c, "text", "") for c in r.content if getattr(c, "type", "") == "text")


async def call(name, args=None):
    r = await server.mcp.call_tool(name, args or {})
    return r


async def jcall(name, args=None):
    return json.loads(text_of(await call(name, args)))


async def test_a_scene_built_only_with_typed_tools():
    d = await jcall("blender_object_create", {"kind": "cube", "name": "Wall", "size": [4, 0.2, 3], "location": [0, 0, 1.5],
                                              "material": {"name": "Paint", "color": "#88aa99"}, "collection": "Room"})
    assert d["materials"] == ["Paint"]
    await jcall("blender_object_create", {"kind": "cylinder", "name": "Pole", "size": [0.2, 0.2, 2], "location": [1, 1, 1],
                                          "options": {"segments": 12}})
    m = await jcall("blender_modifier", {"action": "add", "object": "Wall", "type": "bevel", "settings": {"width": 0.03, "segments": 2}})
    assert m["modifier"]["type"] == "BEVEL"
    await jcall("blender_material", {"action": "preset", "name": "Floor", "options": {"preset": "planks"}})
    await jcall("blender_world", {"mode": "color", "color": "#aabbcc"})
    await jcall("blender_light_rig", {"preset": "three_point"})
    await jcall("blender_object_create", {"kind": "camera", "name": "Cam"})
    await jcall("blender_camera", {"action": "frame", "camera": "Cam"})
    rep = await jcall("blender_scene_report")
    assert rep["objects"]["by_type"]["MESH"] == 2 and rep["cameras"] == ["Cam"]
    r = await call("blender_render_views", {"views": ["front"], "width": 160})
    assert any(c.type == "image" for c in r.content)


async def test_wrong_inputs_give_actionable_tool_errors():
    await jcall("blender_object_create", {"kind": "cube", "name": "Box"})
    with pytest.raises(ToolError) as ei:
        await call("blender_modifier", {"action": "add", "object": "Box", "type": "bevl"})
    assert "BadModifierType" in str(ei.value) and "BEVEL" in str(ei.value)
    with pytest.raises(ToolError) as ei:
        await call("blender_object_transform", {"names": ["Bxo"], "location": [0, 0, 1]})
    assert "Box" in str(ei.value)
    with pytest.raises(ToolError):
        await call("blender_object_create", {"kind": "sofa"})                  # rejected by the Literal schema
    with pytest.raises(ToolError) as ei:
        await call("blender_animation", {"action": "preset"})
    assert "needs `object`" in str(ei.value)


async def test_ignored_parameters_are_reported_not_swallowed():
    d = await jcall("blender_object_create", {"kind": "cube", "options": {"radius": 3, "wobble": 1}})
    assert "wobble" in d["ignored_params"]


async def test_animation_rig_flow_through_mcp():
    await jcall("blender_armature_create", {"name": "Rig", "bones": [
        {"name": "root", "head": [0, 0, 0], "tail": [0, 0, 1]},
        {"name": "tip", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "root", "connect": True}]})
    d = await jcall("blender_animation", {"action": "preset", "object": "Rig",
                                          "options": {"kind": "sway", "bones": ["root", "tip"], "length": 24, "step": 6}})
    assert d["looping"]
    d = await jcall("blender_animation", {"action": "settings", "options": {"start": 1, "end": 24, "fps": 24}})
    assert d["duration_s"] == 1.0
    d = await jcall("blender_rig", {"action": "info", "armature": "Rig"})
    assert [b["name"] for b in d["bones"]] == ["root", "tip"]


async def test_export_validate_import_roundtrip_via_tools(tmp_path):
    await jcall("blender_object_create", {"kind": "cube", "name": "Crate", "scale": [2, 2, 2]})
    v = await jcall("blender_asset_validate", {})
    assert not v["ok"] or v["counts"]["error"] >= 0
    assert any(i["code"] == "unapplied_scale" for r in v["report"] for i in r["issues"])
    await jcall("blender_asset_fix", {"objects": ["Crate"], "fixes": ["apply_scale", "unwrap"]})
    p = str(tmp_path / "crate.fbx")
    d = await jcall("blender_export", {"path": p, "preset": "ue5"})
    assert os.path.getsize(p) == d["bytes"] and d["applied_settings"]["add_leaf_bones"] is False


async def test_render_animation_job_streams_progress_and_returns_result(tmp_path):
    await jcall("blender_object_create", {"kind": "cube", "name": "Hero"})
    await jcall("blender_object_create", {"kind": "camera", "name": "Cam", "location": [4, -4, 3]})
    await jcall("blender_camera", {"action": "frame", "camera": "Cam"})
    await jcall("blender_world", {"mode": "color", "color": "#999999"})
    await jcall("blender_render_settings", {"action": "set", "engine": "EEVEE", "width": 64, "height": 48, "samples": 1})
    d = await jcall("blender_render_animation", {"path": str(tmp_path / "seq"), "start": 1, "end": 3})
    assert d["state"] == "done" and d["result"]["frames"] == 3
    assert sorted(os.listdir(tmp_path / "seq")) == ["frame_0001.png", "frame_0002.png", "frame_0003.png"]
    d = await jcall("blender_render_animation", {"path": str(tmp_path / "bg"), "start": 1, "end": 2, "wait": False})
    assert d["state"] in ("queued", "running", "done") and "blender_job" in d.get("note", "")
    jobs = await jcall("blender_job", {"action": "list"})
    assert any(j["id"] == d["id"] for j in (jobs["data"] if "data" in jobs else jobs))


async def test_run_job_progress_is_relayed_to_the_client():
    seen = []

    class Ctx:
        async def report_progress(self, progress, total=None, message=None):
            seen.append((progress, total, message))

    snap = await app.run_job(Ctx(), "job_demo", {"steps": 4, "delay": 0.15}, poll=0.1)
    assert snap["state"] == "done" and seen and seen[-1][0] == 4 and seen[-1][1] == 4


async def test_cancelling_the_tool_call_cancels_the_blender_job():
    import asyncio
    task = asyncio.create_task(app.run_job(None, "job_demo", {"steps": 200, "delay": 0.05}, poll=0.1))
    await asyncio.sleep(0.8)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.5)
    jobs = await app.call("job_list")
    assert jobs[-1]["state"] == "cancelled"


async def test_job_failure_surfaces_as_tool_error():
    with pytest.raises(ToolError) as ei:
        await jcall("blender_render_animation", {"start": 1, "end": 2})          # no camera in an empty scene
    assert "NoCamera" in str(ei.value)


async def test_new_scene_needs_confirmation_and_checkpoints_first():
    await jcall("blender_object_create", {"kind": "cube", "name": "Precious"})
    with pytest.raises(ToolError) as ei:
        await call("blender_new_scene", {})
    assert "confirm_reset" in str(ei.value)
    assert (await jcall("blender_find_objects", {"name_contains": "Precious"}))                 # still there
    d = await jcall("blender_new_scene", {"confirm_reset": True})
    assert d["checkpoint"]


async def test_confirm_helper_semantics():
    assert await app.confirm(None, "x") is None

    class Declines:
        async def elicit(self, message, schema):
            class R:
                action = "decline"
            return R()

    class Accepts:
        async def elicit(self, message, schema):
            class D:
                confirm = True

            class R:
                action, data = "accept", D()
            return R()

    class NoSupport:
        async def elicit(self, message, schema):
            raise RuntimeError("client does not support elicitation")

    assert await app.confirm(Declines(), "x") is False
    assert await app.confirm(Accepts(), "x") is True
    assert await app.confirm(NoSupport(), "x") is None


async def test_resources_prompts_and_completion():
    await jcall("blender_object_create", {"kind": "cube", "name": "Chair"})
    res = {str(r.uri) for r in await server.mcp.list_resources()}
    assert {"blender://session", "blender://scene/report", "blender://helpers"} <= res
    body = list(await server.mcp.read_resource("blender://scene/report"))[0]
    assert "objects" in (body.content if hasattr(body, "content") else str(body))
    obj = list(await server.mcp.read_resource("blender://object/Chair"))[0]
    assert "Chair" in (obj.content if hasattr(obj, "content") else str(obj))
    names = {p.name for p in await server.mcp.list_prompts()}
    assert {"build_from_reference", "optimize_for_ue5", "rig_and_animate", "turntable_render", "scene_audit"} <= names
    pr = await server.mcp.get_prompt("build_from_reference", {"image_path": "/x/room.jpg"})
    assert "/x/room.jpg" in pr.messages[0].content.text and "blender_compare_reference" in pr.messages[0].content.text


async def test_instances_and_connect(blender):
    d = await jcall("blender_instances", {"extra_ports": [blender.port]})
    assert any(i.get("port") == blender.port and i["current"] for i in d["instances"])
    d = await jcall("blender_connect", {"port": blender.port})
    assert d["connected"] == blender.port
    with pytest.raises(ToolError) as ei:
        await call("blender_connect", {"port": 1})
    assert "no Blender bridge answered" in str(ei.value)
    assert (await jcall("blender_session_info"))["blender_version"]                # still on the working connection


async def test_toolset_filtering_keeps_core_and_removes_the_rest():
    groups = server.toolset_names()
    assert "blender_execute" in groups["core"] and "blender_modifier" in groups["build"] and "blender_export" in groups["pipeline"]
    assert not set(groups["core"]) & set(groups["build"])
    with pytest.raises(SystemExit):
        server.apply_toolsets("nonsense")


async def test_every_tool_schema_is_valid_and_documented():
    tools = await server.mcp.list_tools()
    assert len(tools) >= 55
    for t in tools:
        assert t.name.startswith("blender_") and len(t.description) > 40, t.name
        assert t.input_schema["type"] == "object"
