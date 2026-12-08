import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def codes(d, obj):
    return {i["code"] for r in d["report"] if r["object"] == obj for i in r["issues"]}


def test_validate_catches_real_problems(blender):
    blender.call("object_create", kind="cube", name="Bad.001", scale=[2, 2, 2])
    blender.run("import bmesh\no=bpy.data.objects['Bad.001']\nbm=bmesh.new(); bm.from_mesh(o.data)\n"
                "bmesh.ops.create_vert(bm, co=(5,5,5))\n"                              # loose vertex
                "bmesh.ops.reverse_faces(bm, faces=bm.faces)\n"                       # inverted normals
                "bm.to_mesh(o.data); bm.free()")
    d = blender.call("asset_validate")
    c = codes(d, "Bad.001")
    assert {"unapplied_scale", "loose_geometry", "inverted_normals", "duplicate_name_suffix", "no_uv"} <= c, c
    assert d["ok"] is False and d["counts"]["error"] >= 2


def test_fix_repairs_what_validate_found(blender):
    blender.call("object_create", kind="cube", name="Fixme.001", scale=[2, 2, 2])
    blender.run("import bmesh\no=bpy.data.objects['Fixme.001']\nbm=bmesh.new(); bm.from_mesh(o.data)\n"
                "bmesh.ops.create_vert(bm, co=(5,5,5))\nbmesh.ops.reverse_faces(bm, faces=[f for f in bm.faces])\n"
                "bm.to_mesh(o.data); bm.free()")
    f = blender.call("asset_fix", objects=["Fixme.001"], fixes=["apply_scale", "delete_loose", "recalc_normals", "unwrap", "rename"])
    assert f["fixed"][0]["applied"]
    d = blender.call("asset_validate", objects=["Fixme"], include_clean=True)
    assert d["ok"] and not codes(d, "Fixme") - {"ngons"}, d
    dims = blender.call("inspect_object", name="Fixme")["dimensions"]
    assert all(abs(x - 2) < 1e-3 for x in dims)                                     # scale baked into the mesh, size unchanged


def test_merge_vertices_fix(blender):
    blender.call("object_create", kind="cube", name="Dup")
    blender.call("mesh_edit", object="Dup", ops=[{"op": "triangulate"}])
    blender.run("import bmesh\no=bpy.data.objects['Dup']\nbm=bmesh.new(); bm.from_mesh(o.data)\n"
                "bmesh.ops.duplicate(bm, geom=list(bm.verts)+list(bm.edges)+list(bm.faces))\nbm.to_mesh(o.data); bm.free()")
    assert blender.call("mesh_stats", objects=["Dup"])["objects"][0]["duplicate_verts"] == 8
    blender.call("asset_fix", objects=["Dup"], fixes=["merge_vertices"])
    assert blender.call("mesh_stats", objects=["Dup"])["objects"][0]["verts"] == 8


def test_budget_and_bad_args(blender):
    blender.call("object_create", kind="uv_sphere", name="Hi", segments=64)
    d = blender.call("asset_validate", budget=500)
    assert "over_budget" in codes(d, "Hi")
    with pytest.raises(BridgeError) as ei:
        blender.call("asset_validate", budget="huge")
    assert ei.value.type == "BadBudget"
    with pytest.raises(BridgeError) as ei:
        blender.call("asset_fix", fixes=["polish"])
    assert ei.value.type == "BadFix"


def test_uv_unwrap_methods_and_second_channel(blender):
    blender.call("object_create", kind="cube", name="U")
    for m in ("smart", "cube", "unwrap"):
        d = blender.call("uv_unwrap", objects=["U"], method=m)
        assert d[0]["uv_layers"]
    d = blender.call("uv_unwrap", objects=["U"], method="lightmap", uv_name="LightMap")
    assert d[0]["uv_layers"] == ["UVMap", "LightMap"] or "LightMap" in d[0]["uv_layers"]
    assert blender.run("bpy.context.object.mode if bpy.context.object else 'OBJECT'")["value"] == "OBJECT"
    with pytest.raises(BridgeError) as ei:
        blender.call("uv_unwrap", objects=["U"], method="magic")
    assert ei.value.type == "BadMethod" and blender.run("bpy.context.object.mode if bpy.context.object else 'OBJECT'")["value"] == "OBJECT"


def test_mesh_edit_ops_and_errors(blender):
    blender.call("object_create", kind="cube", name="E")
    d = blender.call("mesh_edit", object="E", ops=[{"op": "subdivide", "cuts": 1}, {"op": "bevel", "width": 0.02, "segments": 2}])
    assert d["steps"][0]["faces"][1] > d["steps"][0]["faces"][0] and d["steps"][1]["faces"][1] > d["steps"][1]["faces"][0]
    d = blender.call("mesh_edit", object="E", ops=[{"op": "triangulate"}])
    assert d["tris"] == blender.call("mesh_stats", objects=["E"])["objects"][0]["faces"]
    with pytest.raises(BridgeError) as ei:
        blender.call("mesh_edit", object="E", ops=[{"op": "melt"}])
    assert ei.value.type == "BadOp" and "subdivide" in ei.value.details["valid"]


def test_mesh_from_data_validation(blender):
    d = blender.call("mesh_from_data", name="Tri", vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces=[[0, 1, 2]],
                     uvs=[[0, 0], [1, 0], [0, 1]], material="Flat")
    assert d["faces"] == 1 and d["tris"] == 1
    for bad in ({"faces": [[0, 1, 9]]}, {"faces": [[0, 1]]}):
        with pytest.raises(BridgeError) as ei:
            blender.call("mesh_from_data", vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], **bad)
        assert ei.value.type == "BadFace"
    with pytest.raises(BridgeError) as ei:
        blender.call("mesh_from_data", vertices=[[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces=[[0, 1, 2]], uvs=[[0, 0]])
    assert ei.value.type == "BadUVs" and blender.run("'Mesh' in bpy.data.objects")["value"] is False


def test_scatter_places_instances_on_surface_deterministically(blender):
    blender.call("object_create", kind="plane", name="Ground", size=[10, 10])
    blender.call("object_create", kind="cone", name="Tree", size=[0.5, 0.5, 2])
    d = blender.call("scatter", source="Tree", surface="Ground", count=30, seed=7, scale=[0.5, 1.5], collection="Forest")
    assert d["created"] == 30
    pts = blender.run("result=[tuple(round(c,3) for c in o.location) for o in bpy.data.collections['Forest'].objects]")["result"]
    assert all(abs(x) <= 5.001 and abs(y) <= 5.001 and abs(z) < 1e-3 for x, y, z in pts)
    assert blender.run("len({o.data.name for o in bpy.data.collections['Forest'].objects if o.name.startswith('Tree_s')})")["value"] == 1
    blender.call("scatter", source="Tree", surface="Ground", count=30, seed=7, collection="Forest2")
    pts2 = blender.run("result=[tuple(round(c,3) for c in o.location) for o in bpy.data.collections['Forest2'].objects]")["result"]
    assert pts == pts2                                                                   # same seed, same layout
    with pytest.raises(BridgeError):
        blender.call("scatter", source="Tree", surface="Ground", count=0)
    with pytest.raises(BridgeError) as ei:
        blender.call("scatter", source="Tree", surface="Ground", count=3, min_up=2)
    assert ei.value.type == "NoValidFaces"
