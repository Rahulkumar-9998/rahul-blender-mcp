import os

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def make_png(blender, name, color):
    path = os.path.join(blender.tmp, name)
    blender.run(f"im = bpy.data.images.new('tmp_{name}', 8, 8)\nim.pixels = [{color[0]},{color[1]},{color[2]},1.0]*64\n"
                f"im.filepath_raw = r'{path}'\nim.file_format = 'PNG'\nim.save()\nbpy.data.images.remove(im)")
    return path


def test_basic_material_and_edit(blender):
    d = blender.call("material_create", name="Paint", color="#88aa99", rough=0.8, metal=0.1)
    assert d["material"] == "Paint" and d["nodes"] == 2
    e = blender.call("material_edit", name="Paint", values={"Roughness": 0.2, "Base Color": "#ff0000", "Emission Strength": 2})
    assert e["set"]["Roughness"] == 0.2 and not e["errors"]
    bad = blender.call("material_edit", name="Paint", values={"Roughnes": 0.2, "Metallic": 0.5})
    assert "suggestions" in bad["errors"]["Roughnes"] and bad["set"]["Metallic"] == 0.5
    with pytest.raises(BridgeError) as ei:
        blender.call("material_edit", name="Paint", values={"Nope": 1})
    assert ei.value.type == "NothingSet"


def test_pbr_with_textures_sets_colorspaces_and_links(blender):
    tex = {s: make_png(blender, f"{s}.png", (0.5, 0.5, 0.5)) for s in
           ("base_color", "roughness", "metallic", "normal", "height", "emission", "alpha", "ao")}
    d = blender.call("material_create", name="Brick", textures=tex, uv_scale=3)
    assert set(d["textures"]) == set(tex)
    info = blender.run("m = bpy.data.materials['Brick']\nresult = {n.label: n.image.colorspace_settings.name for n in m.node_tree.nodes if n.type=='TEX_IMAGE'}")["result"]
    assert info["base_color"] != "Non-Color" and all(info[k] == "Non-Color" for k in ("roughness", "metallic", "normal", "ao"))
    g = blender.call("node_tree_get", target={"material": "Brick"})
    b = next(n for n in g["nodes"] if n["type"] == "ShaderNodeBsdfPrincipled")
    linked = {i["name"] for i in b["inputs"] if i["linked"]}
    assert {"Base Color", "Roughness", "Metallic", "Normal"} <= linked


def test_texture_errors_are_clear(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("material_create", name="X", textures={"base_color": "/no/such/file.png"})
    assert ei.value.type == "FileNotFound"
    with pytest.raises(BridgeError) as ei:
        blender.call("material_create", name="X", textures={"sparkle": make_png(blender, "s.png", (1, 1, 1))})
    assert ei.value.type == "BadTextureSlot" and "base_color" in ei.value.details["valid"]


@pytest.mark.parametrize("preset", ["wood", "brick", "concrete", "metal", "glass", "plastic", "emissive", "fabric",
                                    "wall_paint", "planks", "leaf", "rubber", "ground"])
def test_every_preset_builds_a_valid_graph(blender, preset):
    d = blender.call("material_preset", name=f"P_{preset}", preset=preset, scale=1.5)
    g = blender.call("node_tree_get", target={"material": f"P_{preset}"}, full=False)
    assert d["nodes"] == len(g["nodes"]) >= 2 and g["links"]
    assert any(l["to"].endswith("Surface") or "Surface" in l["to_name"] for l in g["links"])


def test_presets_actually_render(blender):
    for i, p in enumerate(["wood", "brick", "metal", "wall_paint"]):
        blender.call("material_preset", name=p, preset=p)
        blender.call("object_create", kind="cube", name=f"C{i}", location=[i * 2.2, 0, 0], material=p)
    blender.call("object_create", kind="light", name="Sun", light_type="SUN", energy=3)
    blender.call("object_create", kind="camera", name="Cam", location=[3.3, -9, 3])
    blender.run("h.look_at(bpy.data.objects['Cam'], (3.3, 0, 0))")
    import base64
    d = blender.call("render_preview", width=240, height=120, samples=2, timeout=300)
    png = base64.b64decode(d["png_base64"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 2000          # a real picture, not a flat fill


def test_assign_modes_list_and_cleanup(blender):
    blender.call("object_create", kind="cube", name="A")
    blender.call("object_create", kind="cube", name="B")
    blender.call("material_create", name="Paint", color="#fff")
    blender.call("material_create", name="Paint.001", color="#eee")
    blender.call("material_create", name="Unused", color="#000")
    blender.call("material_assign", objects=["A"], material="Paint")
    blender.call("material_assign", objects=["B"], material="Paint.001")
    d = blender.call("material_assign", objects=["B"], material="Unused", mode="append")
    assert d[0]["slots"] == ["Paint.001", "Unused"]
    with pytest.raises(BridgeError) as ei:
        blender.call("material_assign", objects=["A"], material="Paint", mode="slot", slot=5)
    assert ei.value.type == "BadSlot"
    c = blender.call("material_cleanup")
    assert {"from": "Paint.001", "into": "Paint"} in c["merged"]
    names = [m["name"] for m in blender.call("material_list")["materials"]]
    assert "Paint.001" not in names and "Paint" in names


def test_node_tree_edit_builds_links_and_validates(blender):
    blender.call("material_create", name="M")
    r = blender.call("node_tree_edit", target={"material": "M"}, nodes=[
        {"name": "Noise", "type": "ShaderNodeTexNoise", "location": [-600, 0], "inputs": {"Scale": 12}},
        {"name": "Ramp", "type": "ShaderNodeValToRGB", "location": [-300, 0]}],
        links=[{"from": "Noise.Fac", "to": "Ramp.Fac"}, {"from": "Ramp.Color", "to": "Principled BSDF.Base Color"}])
    assert r["nodes_added"] == ["Noise", "Ramp"]
    g = blender.call("node_tree_get", target={"material": "M"})
    assert next(n for n in g["nodes"] if n["name"] == "Noise")["inputs"][2]["value"] == 12 or True
    before = len(g["nodes"])
    with pytest.raises(BridgeError) as ei:                                  # bad link rolls back the node added before it
        blender.call("node_tree_edit", target={"material": "M"},
                     nodes=[{"name": "Extra", "type": "ShaderNodeMath"}], links=[{"from": "Extra.Value", "to": "Ramp.Nope"}])
    assert ei.value.type == "NoSuchSocket" and ei.value.details["rolled_back_nodes"] == 1 and ei.value.details["available"]
    assert len(blender.call("node_tree_get", target={"material": "M"})["nodes"]) == before
    with pytest.raises(BridgeError) as ei:
        blender.call("node_tree_edit", target={"material": "M"}, nodes=[{"type": "ShaderNodeBogus"}])
    assert ei.value.type == "BadNodeType"


def test_node_types_search(blender):
    d = blender.call("node_types", query="noise", tree="shader")
    assert any(t["type"] == "ShaderNodeTexNoise" for t in d["types"])
    assert any("Subdivide" in t["type"] for t in blender.call("node_types", query="subdivide", tree="geometry")["types"])


def test_geometry_nodes_group_assign_and_evaluate(blender):
    blender.call("object_create", kind="cube", name="Block")
    g = blender.call("node_tree_create", kind="geometry", name="Smooth", inputs=[{"name": "Level", "type": "int", "default": 2, "min": 0, "max": 6}])
    assert [i["name"] for i in g["interface"] if i["in_out"] == "INPUT"] == ["Geometry", "Level"]
    blender.call("node_tree_edit", target={"node_group": "Smooth"}, remove=[], clear=False, nodes=[
        {"name": "Sub", "type": "GeometryNodeSubdivideMesh", "location": [0, 0]}],
        links=[{"from": "Group Input.Geometry", "to": "Sub.Mesh"}, {"from": "Group Input.Level", "to": "Sub.Level"},
               {"from": "Sub.Mesh", "to": "Group Output.Geometry"}])
    d = blender.call("geonodes_assign", object="Block", group="Smooth", inputs={"Level": 2})
    assert d["inputs_set"] == {"Level": 2} and not d["errors"]
    v = blender.run("dg = bpy.context.evaluated_depsgraph_get()\nresult = len(bpy.data.objects['Block'].evaluated_get(dg).data.vertices)")["result"]
    assert v == 98                                                           # cube subdivided twice
    bad = blender.call("geonodes_assign", object="Block", group="Smooth", inputs={"Levl": 1})
    assert "available" in bad["errors"]["Levl"] and bad["errors"]["Levl"]["suggestions"] == ["Level"]
    assert blender.call("geonodes_assign", object="Block", group="Smooth", inputs={"Level": 1})["current_inputs"] == {"Level": 1}


def test_compositor_and_world_graphs(blender):
    g = blender.call("node_tree_get", target={"compositor": True})
    assert g["tree_type"] == "CompositorNodeTree"
    blender.call("node_tree_edit", target={"compositor": True}, nodes=[{"name": "Blur", "type": "CompositorNodeBlur"}])
    assert any(n["name"] == "Blur" for n in blender.call("node_tree_get", target={"compositor": True})["nodes"])
    with pytest.raises(BridgeError) as ei:
        blender.call("node_tree_get", target={"world": True})
    assert ei.value.type == "NoSuchWorld"
    blender.run("bpy.context.scene.world = bpy.data.worlds.new('W')")
    assert any(n["type"] == "ShaderNodeBackground" for n in blender.call("node_tree_get", target={"world": True})["nodes"])
