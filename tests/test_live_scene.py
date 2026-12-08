import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def test_render_settings_roundtrip(blender):
    vt = blender.call("render_settings_get", enums=True)["valid"]["view_transform"][0]      # OCIO config differs per build
    d = blender.call("render_settings_set", width=640, height=360, percentage=50, film_transparent=True, samples=16,
                     format="PNG", color_mode="RGBA", view_transform=vt)
    assert not d["errors"], d["errors"]
    g = blender.call("render_settings_get", enums=True)
    assert g["resolution"] == [640, 360] and g["resolution_percentage"] == 50 and g["film_transparent"] is True
    assert g["output"]["format"] == "PNG" and g["color_management"]["view_transform"] == vt


def test_render_settings_validation(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("render_settings_set", engine="RAYTRACER9000")
    assert ei.value.type == "BadEngine" and ei.value.details["valid"]
    d = blender.call("render_settings_set", format="PNGG", width=320)
    assert "render.image_settings.file_format" in d["errors"] and d["errors"]["render.image_settings.file_format"]["valid"]
    assert "render.resolution_x" in d["set"]               # good settings still apply


def test_engine_switch_to_available(blender):
    eng = blender.call("render_settings_get")["available_engines"][0]
    d = blender.call("render_settings_set", engine=eng.split("_")[0])
    assert d["engine"] == eng or eng.split("_")[0] in d["engine"]


@pytest.mark.parametrize("mode,extra", [("color", {"color": "#334455", "strength": 0.7}), ("sky", {"sun_elevation": 30}),
                                        ("gradient", {"top": "#88aaff", "bottom": "#223344"})])
def test_world_modes(blender, mode, extra):
    d = blender.call("world_set", mode=mode, **extra)
    assert d["mode"] == mode
    n = blender.run("len(bpy.context.scene.world.node_tree.nodes)")["value"]
    assert n >= 2


def test_world_errors(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("world_set", mode="lava")
    assert ei.value.type == "BadMode"
    with pytest.raises(BridgeError) as ei:
        blender.call("world_set", mode="hdri", path="/nope/sky.hdr")
    assert ei.value.type == "FileNotFound"


def test_world_hdri_from_file(blender, tmp_path):
    p = str(tmp_path / "sky.png")
    blender.run(f"im = bpy.data.images.new('skytmp', 16, 8)\nim.filepath_raw = {p!r}\nim.file_format = 'PNG'\nim.save()")
    d = blender.call("world_set", mode="hdri", path=p, rotation=90, strength=1.5)
    assert d["mode"] == "hdri"


def test_camera_set_and_errors(blender):
    blender.call("object_create", kind="camera", name="Cam")
    d = blender.call("camera_set", camera="Cam", location=[5, -5, 3], look_at=[0, 0, 0], fov=40, clip_end=500,
                     dof={"distance": 6, "fstop": 2.8})
    assert abs(d["fov_deg"] - 40) < 0.1 and d["location"] == [5, -5, 3]
    assert blender.run("bpy.context.scene.camera.name")["value"] == "Cam"
    assert blender.run("bpy.data.objects['Cam'].data.dof.use_dof")["value"] is True
    d = blender.call("camera_set", camera="Cam", type="ORTHO", ortho_scale=7)
    assert d["type"] == "ORTHO"
    with pytest.raises(BridgeError):
        blender.call("camera_set", camera="Nope")


def test_camera_frame_puts_subject_in_view(blender):
    blender.call("object_create", kind="cube", name="Subj", size=[2, 2, 2], location=[10, 10, 1])
    blender.call("object_create", kind="camera", name="FrameCam")
    d = blender.call("camera_frame", objects=["Subj"], camera="FrameCam")
    assert d["target"] == [10.0, 10.0, 1.0]
    inside = blender.run(
        "import bpy_extras.object_utils as ou\nsc=bpy.context.scene\ncam=bpy.data.objects['FrameCam']\n"
        "h.update()\nresult=[]\nfor c in bpy.data.objects['Subj'].bound_box:\n"
        "    co=ou.world_to_camera_view(sc, cam, bpy.data.objects['Subj'].matrix_world @ Vector(c))\n"
        "    result.append(0<=co.x<=1 and 0<=co.y<=1 and co.z>0)")["result"]
    assert all(inside)


@pytest.mark.parametrize("preset,count", [("three_point", 3), ("studio", 4), ("softbox", 1), ("sun_sky", 1)])
def test_light_rig_presets_are_idempotent(blender, preset, count):
    blender.call("object_create", kind="cube", name="Tgt")
    d = blender.call("light_rig", preset=preset)
    assert len(d["lights"]) == count
    again = blender.call("light_rig", preset=preset)
    assert blender.run("len([o for o in bpy.data.objects if o.name.startswith('Rig_')])")["value"] == count == len(again["lights"])
    with pytest.raises(BridgeError):
        blender.call("light_rig", preset="disco")


def test_scene_list_and_settings(blender):
    assert blender.call("scene_list")["scenes"]
    d = blender.call("scene_settings", settings={"unit_system": "METRIC", "unit_scale": 1.0})
    assert d["units"]["system"] == "METRIC" and not d["errors"]
    d = blender.call("scene_settings", settings={"unit_system": "FURLONGS"})
    assert d["errors"]


def test_scene_new_without_window_is_explicit(blender):
    try:
        d = blender.call("scene_new", name="Second")
        assert d["scene"].startswith("Second")
    except BridgeError as e:
        assert e.type == "NoWindow"                                   # headless: honest error, not a silent no-op
    assert blender.call("scene_list")["current"]


def test_view3d_set_shading_view_and_errors(blender):
    blender.call("object_create", kind="cube", name="V")
    d = blender.call("view3d_set", shading="MATERIAL", view="TOP", frame="all", xray=False)
    assert d["shading"] == "MATERIAL" and d["view"] == "TOP"
    assert blender.run("h_ = __import__('forge_util') if False else None\n"
                       "from blender_forge_bridge.util import find_ui\nfind_ui('VIEW_3D')[1].spaces.active.shading.type")["value"] == "MATERIAL"
    with pytest.raises(BridgeError) as ei:
        blender.call("view3d_set", shading="CHROME")
    assert ei.value.type == "BadShading"
    with pytest.raises(BridgeError) as ei:
        blender.call("view3d_set", view="UNDER")
    assert ei.value.type == "BadView"


def test_dynamic_enum_validation_lists_real_choices(blender):
    d = blender.call("render_settings_set", view_transform="Standrd")
    err = d["errors"]["view_settings.view_transform"]
    assert "Standard" in err["valid"] and "Standard" in err["suggestions"]
