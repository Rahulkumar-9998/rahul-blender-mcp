import os

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def test_api_search_finds_real_things(blender):
    d = blender.call("api_search", query="bevel modifier width")
    names = [r["name"] for r in d["results"]]
    assert any("BevelModifier.width" in n for n in names), names
    d = blender.call("api_search", query="subdivide", kinds=["operators"])
    assert any(r["name"].startswith("bpy.ops.mesh.subdivide") for r in d["results"])
    d = blender.call("api_search", query="ArmatureModifier", kinds=["types"], limit=3)
    assert d["results"][0]["name"] == "bpy.types.ArmatureModifier"
    d = blender.call("api_search", query="zzzzqqqq")
    assert d["count"] == 0 and "suggestions" in d
    with pytest.raises(BridgeError):
        blender.call("api_search", query="  ")


def test_file_audit_finds_missing_and_packs(blender, tmp_path):
    blender.run("im = bpy.data.images.new('wood.png', 4, 4)\nim.source = 'FILE'\nim.filepath = '/nonexistent/wood.png'\n")
    ok = str(tmp_path / "ok.png")
    blender.run(f"g = bpy.data.images.new('tmp', 4, 4)\ng.filepath_raw = {ok!r}\ng.file_format='PNG'\ng.save()\n"
                f"bpy.data.images.load({ok!r})")
    d = blender.call("file_audit")
    assert d["missing"] == 1 and any("wood.png" in p["message"] for p in d["problems"])
    assert any(f["exists"] and f["name"] == "ok.png" for f in d["files"])
    with pytest.raises(BridgeError) as ei:
        blender.call("file_audit", fix="burn")
    assert ei.value.type == "BadFix"
    with pytest.raises(BridgeError) as ei:
        blender.call("file_audit", fix="make_relative")                 # unsaved file
    assert ei.value.type == "NoFilepath"


def test_scene_report_summarises_and_flags(blender):
    blender.call("object_create", kind="cube", name="Big", scale=[3, 3, 3], material={"name": "M", "color": "#aa5533"})
    blender.call("object_create", kind="uv_sphere", name="Ball", location=[4, 0, 0])
    blender.call("material_create", name="Spare")
    d = blender.call("scene_report")
    assert d["objects"]["by_type"]["MESH"] == 2 and d["geometry"]["triangles"] > 100
    msgs = " | ".join(i["message"] for i in d["issues"])
    assert "unapplied scale" in msgs and "unused materials" in msgs and "no lights" in msgs
    assert d["geometry"]["bounds"]["size"][0] > 5
    blender.call("light_rig", preset="softbox")
    blender.call("object_create", kind="camera", name="Cam")
    d = blender.call("scene_report")
    assert d["cameras"] == ["Cam"] and d["lights"] and not any("no lights" in i["message"] for i in d["issues"])
