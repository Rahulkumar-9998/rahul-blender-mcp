"""Spawn the real MCP server process and talk JSON-RPC over stdio to it (bridge side is the fake)."""
import json
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


async def test_full_stdio_roundtrip(bridge):
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "blender_forge_mcp"],
        env={**os.environ, "BLENDER_FORGE_PORT": str(bridge.port), "PYTHONPATH": os.path.join(ROOT, "server")})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            init = await s.initialize()
            assert init.server_info.name == "blender-forge"
            assert "session_warnings" in (init.instructions or "")
            tools = {t.name for t in (await s.list_tools()).tools}
            assert len(tools) >= 55 and "blender_selftest" in tools

            r = await s.call_tool("blender_session_info", {})
            assert not r.is_error and json.loads(r.content[0].text)["scene"] == "Scene"

            r = await s.call_tool("blender_render_views", {"views": ["front", "top"]})
            imgs = [c for c in r.content if c.type == "image"]
            assert len(imgs) == 2 and imgs[0].mime_type == "image/png"

            bridge.commands["execute"] = bridge.commands["execute_fail"]
            r = await s.call_tool("blender_execute", {"code": "y = x + 1"})
            assert r.is_error and "line 3" in r.content[0].text and "Rolled back" in r.content[0].text

            bridge.epoch += 1  # simulate Blender resetting the file
            r = await s.call_tool("blender_session_info", {})
            assert "session_warnings" in r.content[0].text
