import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def near(a, b, tol=1e-3):
    return all(abs(x - y) < tol for x, y in zip(a, b))


@pytest.mark.parametrize("kind", ["cube", "plane", "uv_sphere", "ico_sphere", "cylinder", "cone", "torus", "circle", "grid",
                                  "monkey", "empty", "light", "camera", "text"])
def test_every_object_kind_can_be_created(blender, kind):
    d = blender.call("object_create", kind=kind, name="K", location=[1, 2, 3])
    assert d["type"] in {"MESH", "EMPTY", "LIGHT", "CAMERA", "FONT"} and near(d["location"], [1, 2, 3])
    if d["type"] == "MESH":
        assert d["verts"] > 0 and d["faces"] > 0


def test_cube_size_material_collection_and_parent(blender):
    blender.call("object_create", kind="empty", name="Root")
    d = blender.call("object_create", kind="cube", name="Wall", size=[4, 0.2, 3], location=[0, 0, 1.5],
                     material={"name": "Paint", "color": "#88aa99", "rough": 0.9}, collection="Room", parent="Root")
    assert near(d["dimensions"], [4, 0.2, 3]) and d["materials"] == ["Paint"] and d["collections"] == ["Room"]
    assert d["parent"] == "Root"


def test_curve_pipe_from_points(blender):
    d = blender.call("object_create", kind="curve", name="Cable", points=[[0, 0, 0], [1, 0, 1], [2, 0, 0]],
                     bevel_depth=0.05, curve_type="BEZIER")
    assert d["type"] == "CURVE"
    with pytest.raises(BridgeError):
        blender.call("object_create", kind="curve", name="Bad", points=[[0, 0, 0]])


def test_unknown_kind_lists_valid_kinds(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("object_create", kind="sofa")
    assert ei.value.type == "BadKind" and "cube" in ei.value.details["valid"]


def test_transform_absolute_and_relative(blender):
    blender.call("object_create", kind="cube", name="A")
    d = blender.call("object_transform", names=["A"], location=[1, 1, 1], rotation=[0, 0, 90], scale=[2, 2, 2])
    assert near(d[0]["location"], [1, 1, 1]) and near(d[0]["rotation_deg"], [0, 0, 90], 0.01)
    d = blender.call("object_transform", names=["A"], offset=[1, 0, 0], rotate=[0, 0, 45], scale_by=[2, 1, 1])
    assert near(d[0]["location"], [2, 1, 1]) and near(d[0]["rotation_deg"], [0, 0, 135], 0.01) and near(d[0]["scale"], [4, 2, 2])
    with pytest.raises(BridgeError):
        blender.call("object_transform", names=["A"])


def test_missing_object_suggests_close_names(blender):
    blender.call("object_create", kind="cube", name="Wardrobe")
    with pytest.raises(BridgeError) as ei:
        blender.call("object_transform", names=["Wardrobee"], location=[0, 0, 0])
    assert ei.value.type == "NoSuchObject" and "Wardrobe" in ei.value.details["suggestions"]


def test_duplicate_linked_and_independent(blender):
    blender.call("object_create", kind="cube", name="Crate")
    d = blender.call("object_duplicate", name="Crate", count=3, offset=[2, 0, 0], linked=True)
    assert [x["name"] for x in d] == ["Crate.001", "Crate.002", "Crate.003"] and near(d[2]["location"], [6, 0, 0])
    assert blender.call("list_data", kind="meshes")["count"] == 1          # linked: one shared mesh
    blender.call("object_duplicate", name="Crate", count=1, linked=False)
    assert blender.call("list_data", kind="meshes")["count"] == 2


def test_parent_keeps_world_transform_and_unparent(blender):
    blender.call("object_create", kind="empty", name="P", location=[5, 0, 0])
    blender.call("object_create", kind="cube", name="C", location=[1, 1, 1])
    blender.call("object_parent", children=["C"], parent="P")
    c = blender.call("scene_tree")["objects"]
    ob = next(o for o in c if o["name"] == "C")
    assert ob["parent"] == "P"
    wb = ob["bbox_world"]
    assert near([(a + b) / 2 for a, b in zip(*wb)], [1, 1, 1])             # world position unchanged
    blender.call("object_parent", children=["C"], parent=None)
    assert next(o for o in blender.call("scene_tree")["objects"] if o["name"] == "C")["parent"] is None


def test_origin_modes_keep_geometry_in_place(blender):
    blender.call("object_create", kind="cube", name="Box", size=2, location=[0, 0, 1])
    blender.call("object_origin", name="Box", mode="bottom_center")
    o = next(x for x in blender.call("scene_tree")["objects"] if x["name"] == "Box")
    assert near(o["location"], [0, 0, 0]) and near(o["bbox_world"][0], [-1, -1, 0]) and near(o["bbox_world"][1], [1, 1, 2])
    blender.call("object_duplicate", name="Box", linked=True)
    with pytest.raises(BridgeError) as ei:
        blender.call("object_origin", name="Box", mode="center_bounds")
    assert ei.value.type == "SharedData"


def test_apply_transform_bakes_scale(blender):
    blender.call("object_create", kind="cube", name="S", scale=[2, 3, 4])
    blender.call("object_apply_transform", names=["S"])
    o = next(x for x in blender.call("scene_tree")["objects"] if x["name"] == "S")
    assert near(o["scale"], [1, 1, 1]) and near(o["dimensions"], [2, 3, 4])


def test_join_merges_meshes(blender):
    blender.call("object_create", kind="cube", name="J1")
    blender.call("object_create", kind="cube", name="J2", location=[3, 0, 0])
    d = blender.call("object_join", names=["J1", "J2"], name="Joined")
    assert d["name"] == "Joined" and d["verts"] == 16 and blender.call("session_info")["total_objects"] == 1


def test_delete_with_children_and_orphan_cleanup(blender):
    blender.call("object_create", kind="empty", name="G")
    blender.call("object_create", kind="cube", name="Kid", parent="G")
    d = blender.call("object_delete", names=["G"], children=True)
    assert d["deleted"] == 2 and blender.call("session_info")["total_objects"] == 0 and d["orphan_data_removed"] >= 1


def test_mass_delete_takes_a_checkpoint(blender):
    for i in range(5):
        blender.call("object_create", kind="cube", name=f"M{i}")
    d = blender.call("object_delete", names=[f"M{i}" for i in range(5)])
    assert d["checkpoint"]
    blender.call("checkpoint_restore", id=d["checkpoint"])
    assert blender.call("session_info")["total_objects"] == 5


def test_visibility_select_and_shade(blender):
    blender.call("object_create", kind="uv_sphere", name="Ball")
    blender.call("object_create", kind="cube", name="Other")
    v = blender.call("object_visibility", names=["Ball"], hide=True, hide_render=True)
    assert v[0]["hidden"] and v[0]["hide_render"]
    s = blender.call("object_select", names=["Other"], mode="set")
    assert s["selected"] == ["Other"] and s["active"] == "Other"
    assert blender.call("shade", names=["Ball"], smooth=False)["smooth"] is False


def test_collections_create_move_hide_delete(blender):
    blender.call("object_create", kind="cube", name="X")
    blender.call("collection_op", action="create", name="Props")
    blender.call("collection_op", action="move_objects", name="Props", objects=["X"])
    assert blender.call("find_objects", collection="Props")["count"] == 1
    d = blender.call("collection_op", action="hide", name="Props")
    assert d["hide_viewport"] is True
    blender.call("collection_op", action="delete", name="Props")
    assert "Props" not in str(blender.call("collection_op", action="list")["children"])


def test_find_and_batch_rename(blender):
    for n in ("Chair_A", "Chair_B", "Table"):
        blender.call("object_create", kind="cube", name=n)
    assert blender.call("find_objects", name_contains="chair")["count"] == 2
    assert blender.call("find_objects", name_regex=r"^Table$", type="MESH")["count"] == 1
    dry = blender.call("batch_rename", names=["Chair_A", "Chair_B"], find="Chair", replace="Seat", dry_run=True)
    assert [p["to"] for p in dry["plan"]] == ["Seat_A", "Seat_B"] and blender.call("find_objects", name_contains="seat")["count"] == 0
    d = blender.call("batch_rename", names=["Chair_A", "Chair_B"], pattern="SM_{name}_{i:02d}", find="Chair_", replace="")
    assert [x["to"] for x in d["renamed"]] == ["SM_A_01", "SM_B_02"]


def test_props_get_set_validated(blender):
    blender.call("object_create", kind="light", name="L", light_type="POINT")
    d = blender.call("props_set", target='objects["L"].data', values={"energy": 500, "color": "#ff8800"})
    assert d["set"]["energy"] == 500 and not d["errors"]
    g = blender.call("props_get", target='objects["L"].data', filter="energy")
    assert g["properties"][0]["value"] == 500
    r = blender.call("props_set", target="scene.render", values={"resolution_x": 1280, "engine": "NOPE", "resolution_percentge": 50})
    assert r["set"]["resolution_x"] == 1280 and "valid" in r["errors"]["engine"] and r["errors"]["resolution_percentge"]["suggestions"][0] == "resolution_percentage"


def test_props_target_is_safe_and_helpful(blender):
    for bad in ('__import__("os")', "objects.__class__", 'objects["Nope"]', "nothing"):
        with pytest.raises(BridgeError) as ei:
            blender.call("props_get", target=bad)
        assert ei.value.type == "BadTarget"
    with pytest.raises(BridgeError) as ei:
        blender.call("props_set", target="scene.render", values={"engine": "NOPE"})   # nothing could be set -> error
    assert "valid" in str(ei.value.details["errors"]["engine"])


def test_size_fits_round_primitives_and_unknown_params_are_reported(blender):
    d = blender.call("object_create", kind="cylinder", name="Pole", size=[0.4, 0.4, 3])
    assert near(d["dimensions"], [0.4, 0.4, 3], 0.02) and "ignored_params" not in d
    d = blender.call("object_create", kind="cube", name="Oops", radius=2, wobble=1)
    assert d["ignored_params"] == ["wobble"] or "wobble" in d["ignored_params"]
