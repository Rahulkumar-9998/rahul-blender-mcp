import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def test_modifier_add_list_edit_remove(blender):
    blender.call("object_create", kind="cube", name="M")
    d = blender.call("modifier_add", object="M", type="bevel", name="Bev", settings={"width": 0.05, "segments": 3})
    assert d["modifier"]["type"] == "BEVEL" and d["modifier"]["name"] == "Bev"
    blender.call("modifier_add", object="M", type="subdivision", settings={"levels": 2})
    lst = blender.call("modifier_list", object="M")["modifiers"]
    assert [m["type"] for m in lst] == ["BEVEL", "SUBSURF"]
    blender.call("modifier_edit", object="M", name="Bev", settings={"segments": 5})
    assert blender.run("bpy.data.objects['M'].modifiers['Bev'].segments")["value"] == 5
    blender.call("modifier_move", object="M", name="Bev", index=1)
    assert [m["name"] for m in blender.call("modifier_list", object="M")["modifiers"]][-1] == "Bev"
    blender.call("modifier_remove", object="M", name="Bev")
    assert len(blender.call("modifier_list", object="M")["modifiers"]) == 1


def test_modifier_bad_type_and_atomic_settings(blender):
    blender.call("object_create", kind="cube", name="M2")
    with pytest.raises(BridgeError) as ei:
        blender.call("modifier_add", object="M2", type="bevl")
    assert ei.value.type == "BadModifierType" and "BEVEL" in ei.value.details["valid"]
    with pytest.raises(BridgeError) as ei:
        blender.call("modifier_add", object="M2", type="bevel", settings={"nonsense": 1})
    assert ei.value.type == "BadSettings"
    assert blender.call("modifier_list", object="M2")["modifiers"] == []      # nothing left behind
    with pytest.raises(BridgeError) as ei:
        blender.call("modifier_edit", object="M2", name="Nope", settings={})
    assert ei.value.type == "NoSuchModifier"


def test_modifier_apply_changes_geometry(blender):
    blender.call("object_create", kind="cube", name="Ap")
    blender.call("modifier_add", object="Ap", type="subsurf", settings={"levels": 1, "render_levels": 1})
    d = blender.call("modifier_apply", object="Ap", name="Subsurf")
    assert d[0]["verts_after"] > d[0]["verts_before"]
    assert blender.call("modifier_list", object="Ap")["modifiers"] == []


def test_anim_settings(blender):
    d = blender.call("anim_settings", start=1, end=48, fps=24)
    assert d["end"] == 48 and d["fps"] == 24 and d["duration_s"] == 2.0


def test_keyframe_insert_list_delete(blender):
    blender.call("object_create", kind="cube", name="K")
    blender.call("keyframe_insert", object="K", data_path="location", frames=[1, 10, 20],
                 values=[[0, 0, 0], [3, 0, 0], [0, 0, 0]])
    d = blender.call("keyframes_list", object="K")
    assert d["fcurves"] == 3 and d["curves"][0]["count"] == 3
    blender.call("keyframe_delete", object="K", data_path="location", frames=[10])
    assert blender.call("keyframes_list", object="K")["curves"][0]["count"] == 2
    with pytest.raises(BridgeError):
        blender.call("keyframe_insert", object="K")


def test_keyframe_degrees_and_interpolation_and_cycles(blender):
    blender.call("object_create", kind="cube", name="R")
    blender.call("keyframe_insert", object="R", data_path="rotation_euler", frames=[1, 25], index=2,
                 values=[0, 90], degrees=True)
    n = blender.call("anim_interpolation", object="R", interpolation="linear")["keyframes_changed"]
    assert n == 2
    assert blender.call("anim_cycles", object="R", enable=True)["curves_changed"] >= 1
    c = blender.call("keyframes_list", object="R")["curves"][0]
    assert c["cyclic"] and c["keys"][0]["interp"] == "LINEAR" and abs(c["keys"][1]["value"] - 1.5708) < 1e-3
    with pytest.raises(BridgeError) as ei:
        blender.call("anim_interpolation", object="R", interpolation="wobbly")
    assert ei.value.type == "BadInterpolation"


@pytest.mark.parametrize("kind", ["sway", "spin", "bob", "pulse"])
def test_anim_presets_loop(blender, kind):
    blender.call("object_create", kind="cube", name="P" + kind)
    d = blender.call("anim_preset", object="P" + kind, kind=kind, length=48, step=12)
    assert d["keys"] > 0 and d["looping"]
    assert all(c["cyclic"] for c in blender.call("keyframes_list", object="P" + kind)["curves"])


def test_anim_preset_bad_kind_and_clear(blender):
    blender.call("object_create", kind="cube", name="Pc")
    with pytest.raises(BridgeError):
        blender.call("anim_preset", object="Pc", kind="explode")
    blender.call("anim_preset", object="Pc", kind="bob")
    blender.call("anim_clear", object="Pc")
    assert blender.call("keyframes_list", object="Pc")["fcurves"] == 0


def test_keyframe_on_datablock_target(blender):
    blender.call("object_create", kind="light", name="Lamp")
    blender.call("keyframe_insert", target='objects["Lamp"].data', prop="energy", frames=[1, 30], values=[10, 500])
    assert blender.call("keyframes_list", object="Lamp")["fcurves"] == 0      # data-level anim lives on the light data
    assert blender.run("len(h.fcurves(bpy.data.objects['Lamp'].data))")["value"] == 1


def test_action_list_and_assign(blender):
    blender.call("object_create", kind="cube", name="A1")
    blender.call("object_create", kind="cube", name="A2")
    blender.call("anim_preset", object="A1", kind="bob")
    act = blender.run("bpy.data.objects['A1'].animation_data.action.name")["value"]
    assert any(a["name"] == act for a in blender.call("action_list")["actions"])
    blender.call("action_assign", object="A2", action=act)
    assert blender.run("bpy.data.objects['A2'].animation_data.action.name")["value"] == act
