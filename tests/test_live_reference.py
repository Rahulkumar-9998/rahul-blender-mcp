import os

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def make_png(b, path, rgb_top, rgb_bottom, w=64, h=48):
    b.run(f"im = bpy.data.images.new('ref_tmp', {w}, {h})\nrows = []\nfor y in range({h}):\n"
          f"    c = {list(rgb_top)} if y >= {h // 2} else {list(rgb_bottom)}\n    rows.extend((c + [1.0]) * {w})\n"
          f"im.pixels = rows\nim.filepath_raw = {path!r}\nim.file_format = 'PNG'\nim.save()\nbpy.data.images.remove(im)")


def test_image_palette_finds_known_colours(blender, tmp_path):
    p = str(tmp_path / "ref.png")
    make_png(blender, p, (0.1, 0.5, 0.5), (0.8, 0.1, 0.1))
    d = blender.call("image_palette", path=p, colors=3)
    hexes = [c["hex"] for c in d["palette"]]
    assert len(d["palette"]) == 3 and abs(sum(c["fraction"] for c in d["palette"]) - 1) < 0.02
    assert any(h.startswith("#") for h in hexes)
    assert d["regions"]["top"] != d["regions"]["bottom"]
    top = d["regions"]["top"]
    assert int(top[3:5], 16) > int(top[1:3], 16)                      # teal-ish top: green > red
    with pytest.raises(BridgeError) as ei:
        blender.call("image_palette", path=str(tmp_path / "none.png"))
    assert ei.value.type == "FileNotFound"


def test_compare_reference_scores_matching_scene_higher_and_gives_hints(blender, tmp_path):
    ref = str(tmp_path / "ref.png")
    make_png(blender, ref, (0.9, 0.9, 0.9), (0.1, 0.1, 0.1), 96, 54)        # light top, dark bottom
    blender.call("object_create", kind="camera", name="Cam", location=[0, -6, 0])
    blender.call("camera_set", camera="Cam", look_at=[0, 0, 0])
    blender.call("world_set", mode="color", color="#ffffff", strength=1.0)
    blender.call("object_create", kind="plane", name="Wall", size=[8, 8], rotation=[90, 0, 0], location=[0, 4, 0],
                 material={"name": "Light", "color": "#e6e6e6", "rough": 1})
    good = blender.call("compare_reference", reference=ref, size=160, out_path=str(tmp_path / "sheet.png"))
    assert os.path.exists(good["sheet_path"]) and good["png_base64"] and 0 <= good["score"] <= 1
    assert good["worst_regions"][0]["region"].startswith("bottom")           # ref is dark at the bottom, render is not
    assert "too bright" in good["worst_regions"][0]["hint"]
    # make the scene look like the reference's dark half and the error must shrink
    blender.call("object_create", kind="plane", name="Floor", size=[8, 4], rotation=[90, 0, 0], location=[0, 3.9, -2],
                 material={"name": "Dark", "color": "#1a1a1a", "rough": 1})
    better = blender.call("compare_reference", reference=ref, size=160)
    assert better["metrics"]["mean_abs_diff"] < good["metrics"]["mean_abs_diff"]


def test_compare_needs_camera_and_reference(blender, tmp_path):
    with pytest.raises(BridgeError):
        blender.call("compare_reference")
    ref = str(tmp_path / "r.png")
    make_png(blender, ref, (1, 1, 1), (0, 0, 0))
    with pytest.raises(BridgeError) as ei:
        blender.call("compare_reference", reference=ref)
    assert ei.value.type == "NoCamera"
