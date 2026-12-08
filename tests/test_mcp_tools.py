import json

import pytest
try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp.exceptions import ToolError

from blender_forge_mcp import app, server
from blender_forge_mcp.config import Config
from blender_forge_mcp.connection import BlenderConnection

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def wired(bridge, monkeypatch):
    app._conn = BlenderConnection(Config(port=bridge.port, timeout=5, connect_timeout=1))
    yield
    app._conn = None


def text_of(result):
    return "\n".join(getattr(c, "text", "") for c in result.content if getattr(c, "type", "") == "text")


async def test_all_expected_tools_are_registered():
    names = {t.name for t in await server.mcp.list_tools()}
    assert {"blender_execute", "blender_session_info", "blender_render_views", "blender_render_preview",
            "blender_checkpoint", "blender_api_check", "blender_node_sockets", "blender_undo"} <= names
    for t in await server.mcp.list_tools():
        assert t.description and len(t.description) > 30, t.name       # every tool is documented


async def test_execute_success_is_compact_json():
    r = await server.mcp.call_tool("blender_execute", {"code": "x=1"})
    d = json.loads(text_of(r))
    assert d["result"] == {"n": 1} and d["changes"]["created"] == 1


async def test_session_info_reports_epoch_change_as_warning(bridge):
    await server.mcp.call_tool("blender_session_info", {})
    bridge.epoch += 1
    r = await server.mcp.call_tool("blender_session_info", {})
    d = json.loads(text_of(r))
    assert "session_warnings" in d and "reloaded or reset" in d["session_warnings"][0]


async def test_bridge_errors_are_readable_tool_errors(bridge):
    bridge.commands["execute"] = bridge.commands["execute_fail"]
    with pytest.raises(ToolError) as ei:           # deliberate failure -> message is shown to the model
        await server.mcp.call_tool("blender_execute", {"code": "y = x + 1"})
    t = str(ei.value)
    assert "NameError" in t and "line 3" in t and "y = x + 1" in t
    assert "Rolled back" in t and "(verified)" in t and "HINT P -> F" in t and "partial" in t


async def test_render_views_returns_labelled_images():
    r = await server.mcp.call_tool("blender_render_views", {"views": ["front", "top"]})
    kinds = [c.type for c in r.content]
    assert kinds.count("image") == 2 and "view: front" in text_of(r) and "view: top" in text_of(r)


async def test_render_preview_returns_image_and_caption():
    r = await server.mcp.call_tool("blender_render_preview", {})
    assert [c.type for c in r.content][0] == "image" and "FAKE" in text_of(r)


async def test_not_connected_message_reaches_the_model():
    app._conn = BlenderConnection(Config(port=1, connect_timeout=0.3))
    with pytest.raises(ToolError) as ei:
        await server.mcp.call_tool("blender_session_info", {})
    assert "Start Server" in str(ei.value)


async def test_checkpoint_rejects_bad_action():
    with pytest.raises(ToolError) as ei:
        await server.mcp.call_tool("blender_checkpoint", {"action": "nuke"})
    assert "create, list, restore, delete" in str(ei.value)
