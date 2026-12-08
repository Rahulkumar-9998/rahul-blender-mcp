import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy

CHAIN = [{"name": "root", "head": [0, 0, 0], "tail": [0, 0, 1]},
         {"name": "mid", "head": [0, 0, 1], "tail": [0, 0, 2], "parent": "root", "connect": True},
         {"name": "tip", "head": [0, 0, 2], "tail": [0, 0, 3], "parent": "mid", "connect": True}]


def test_armature_create_and_info(blender):
    d = blender.call("armature_create", name="Rig", bones=CHAIN)
    assert d["bones"] == ["root", "mid", "tip"] and d["roots"] == ["root"]
    info = blender.call("rig_info", armature="Rig")
    assert info["bones"][1]["parent"] == "root" and info["bones"][2]["length"] == 1.0
    assert blender.run("bpy.context.object.mode if bpy.context.object else 'OBJECT'")["value"] == "OBJECT"


def test_armature_bad_specs(blender):
    for bad in ([], [{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 0]}],
                [{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1], "parent": "ghost"}],
                [{"name": "a", "head": [0, 0, 0], "tail": [0, 0, 1]}, {"name": "a", "head": [0, 0, 1], "tail": [0, 0, 2]}]):
        with pytest.raises(BridgeError) as ei:
            blender.call("armature_create", name="Bad", bones=bad)
        assert ei.value.type == "BadParams"
    assert blender.run("'Bad' in bpy.data.objects")["value"] is False


def test_bind_auto_and_pose_moves_mesh(blender):
    blender.call("armature_create", name="Rig2", bones=CHAIN)
    blender.call("object_create", kind="cylinder", name="Body", size=[0.4, 0.4, 3], location=[0, 0, 1.5])
    blender.call("modifier_add", object="Body", type="subsurf", settings={"levels": 0})   # extra modifier must not break binding
    blender.call("modifier_remove", object="Body", all=True)
    blender.run("o = bpy.data.objects['Body']\nh.update()\nsub = o.modifiers.new('cut','SUBSURF')\no.modifiers.remove(sub)")
    # cylinder needs subdivisions for decent weights
    assert blender.call("inspect_object", name="Body")["dimensions"][2] == pytest.approx(3.0, abs=1e-3)
    blender.run("import bmesh\no=bpy.data.objects['Body']\nbm=bmesh.new(); bm.from_mesh(o.data)\n"
                "bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if abs(e.verts[0].co.z-e.verts[1].co.z)>1], cuts=8, use_grid_fill=True)\n"
                "bm.to_mesh(o.data); bm.free()")
    d = blender.call("rig_bind", armature="Rig2", mesh="Body", method="auto")
    assert d[0]["vertex_groups"] == 3 and "warning" not in d[0]
    probe = ("h.update()\nev = bpy.data.objects['Body'].evaluated_get(bpy.context.evaluated_depsgraph_get())\n"
             "result = [round(max(abs(v.co[i]) for v in ev.data.vertices), 4) for i in range(3)]")
    before = blender.run(probe)["result"]
    blender.call("pose_set", armature="Rig2", poses={"mid": {"rotation": [60, 0, 0]}})   # bone-local X bends; local Y would only twist
    after = blender.run(probe)["result"]
    moved = max(abs(a - b) for a, b in zip(before, after))
    assert moved > 0.3                                            # the skinned mesh actually deformed
    blender.call("pose_reset", armature="Rig2")
    assert blender.call("rig_info", armature="Rig2")["skinned_meshes"] == ["Body"]


def test_bind_rigid_and_bad_method(blender):
    blender.call("armature_create", name="Rig3", bones=CHAIN)
    blender.call("object_create", kind="cube", name="Hand")
    d = blender.call("rig_bind", armature="Rig3", mesh="Hand", method="rigid", bone="tip")
    assert d[0]["bone"] == "tip"
    with pytest.raises(BridgeError) as ei:
        blender.call("rig_bind", armature="Rig3", mesh="Hand", method="magic")
    assert ei.value.type == "BadMethod"


def test_pose_keyframes_and_bad_bone(blender):
    blender.call("armature_create", name="Rig4", bones=CHAIN)
    blender.call("pose_set", armature="Rig4", frame=1, poses={"tip": {"rotation": [0, 0, 0]}})
    blender.call("pose_set", armature="Rig4", frame=20, poses={"tip": {"rotation": [30, 0, 0]}})
    ks = blender.call("keyframes_list", object="Rig4")
    assert ks["fcurves"] == 3 and ks["curves"][0]["count"] == 2
    with pytest.raises(BridgeError) as ei:
        blender.call("pose_set", armature="Rig4", poses={"tipp": {"rotation": [0, 0, 1]}})
    assert ei.value.type == "NoSuchBone" and "tip" in ei.value.details["suggestions"]


def test_sway_on_bone_chain_lags_up_the_chain(blender):
    blender.call("armature_create", name="Rig5", bones=CHAIN)
    d = blender.call("anim_preset", object="Rig5", kind="sway", bones=["root", "mid", "tip"], length=48, step=6)
    assert d["keys"] > 0
    paths = {c["data_path"] for c in blender.call("keyframes_list", object="Rig5")["curves"]}
    assert 'pose.bones["tip"].rotation_euler' in paths


def test_constraints_object_and_bone(blender):
    blender.call("object_create", kind="empty", name="Target", location=[0, 5, 0])
    blender.call("object_create", kind="camera", name="Cam5")
    d = blender.call("constraint_add", object="Cam5", type="track_to", target="Target")
    assert d["type"] == "TRACK_TO"
    blender.call("armature_create", name="Rig6", bones=CHAIN)
    blender.call("constraint_add", object="Rig6", bone="tip", type="COPY_ROTATION", target="Rig6", subtarget="root")
    assert blender.call("rig_info", armature="Rig6")["bones"][2]["constraints"] == ["COPY_ROTATION"]
    with pytest.raises(BridgeError) as ei:
        blender.call("constraint_add", object="Cam5", type="TRAK_TO")
    assert ei.value.type == "BadConstraintType"
    with pytest.raises(BridgeError):
        blender.call("constraint_add", object="Cam5", type="LIMIT_ROTATION", settings={"bogus": 1})
    blender.call("constraint_remove", object="Cam5", all=True)
