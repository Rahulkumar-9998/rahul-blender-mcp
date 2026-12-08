import os

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def _scene(b):
    b.call("object_create", kind="cube", name="Crate", size=[1, 1, 1], material={"name": "Wood", "color": "#8a5a30"})
    b.call("object_create", kind="uv_sphere", name="Ball", location=[3, 0, 0], parent="Crate")


@pytest.mark.parametrize("fmt", ["fbx", "glb", "obj", "usd", "stl", "ply"])
def test_export_then_import_roundtrip(blender, tmp_path, fmt):
    _scene(blender)
    p = str(tmp_path / f"asset.{fmt}")
    d = blender.call("export_scene", path=p)
    assert os.path.getsize(p) > 100 and d["bytes"] == os.path.getsize(p) and d["object_count"] == 2
    blender.reset()
    n = blender.call("import_file", path=p, collection="Imported")
    assert n["meshes"] >= 1 and n["triangles"] > 10
    assert blender.run("'Imported' in bpy.data.collections")["value"] is True


def test_export_limits_to_requested_objects_with_children(blender, tmp_path):
    _scene(blender)
    blender.call("object_create", kind="cube", name="Other")
    d = blender.call("export_scene", path=str(tmp_path / "a.fbx"), objects=["Crate"])
    assert sorted(d["objects"]) == ["Ball", "Crate"]
    assert blender.run("[o.name for o in bpy.context.scene.objects if o.select_get()]")["value"] == []   # selection restored


def test_ue5_preset_applies_and_unknown_keys_are_reported(blender, tmp_path):
    _scene(blender)
    d = blender.call("export_scene", path=str(tmp_path / "ue.fbx"), preset="ue5", settings={"totally_fake_option": 1})
    assert d["applied_settings"]["add_leaf_bones"] is False and d["applied_settings"]["mesh_smooth_type"] == "FACE"
    assert "totally_fake_option" in d["dropped_settings"]


def test_export_errors(blender, tmp_path):
    with pytest.raises(BridgeError) as ei:
        blender.call("export_scene", path=str(tmp_path / "x.fbx"))
    assert ei.value.type == "NothingToExport"
    _scene(blender)
    with pytest.raises(BridgeError) as ei:
        blender.call("export_scene", path=str(tmp_path / "x.xyz"))
    assert ei.value.type == "BadFormat"
    with pytest.raises(BridgeError) as ei:
        blender.call("export_scene", path=str(tmp_path / "x.fbx"), preset="nonsense")
    assert ei.value.type == "BadPreset"
    p = str(tmp_path / "keep.obj")
    blender.call("export_scene", path=p)
    with pytest.raises(BridgeError) as ei:
        blender.call("export_scene", path=p, overwrite=False)
    assert ei.value.type == "FileExists"
    with pytest.raises(BridgeError) as ei:
        blender.call("import_file", path=str(tmp_path / "missing.fbx"))
    assert ei.value.type == "FileNotFound"


def test_blend_inspect_and_append(blender, tmp_path):
    _scene(blender)
    p = str(tmp_path / "lib.blend")
    blender.call("save", filepath=p)
    info = blender.call("blend_inspect", path=p)["contents"]
    assert "Crate" in info["objects"] and "Wood" in info["materials"]
    blender.reset()
    d = blender.call("blend_append", path=p, kind="objects", names=["Crate"], collection="FromLib")
    assert d["appended"] == ["Crate"]
    assert blender.run("bpy.data.objects['Crate'].name in bpy.data.collections['FromLib'].objects")["value"] is True
    with pytest.raises(BridgeError) as ei:
        blender.call("blend_append", path=p, kind="objects", names=["Crat"])
    assert ei.value.type == "NotInFile" and "Crate" in ei.value.details["suggestions"]
    with pytest.raises(BridgeError):
        blender.call("blend_inspect", path=str(tmp_path / "nope.blend"))
