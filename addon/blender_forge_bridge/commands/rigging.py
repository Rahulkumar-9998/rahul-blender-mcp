"""Rigging: armatures from a bone spec, skinning, posing, constraints."""
import math

import bpy
from mathutils import Vector

from .. import helpers as h
from ..cmdutil import edit_mode, get_obj, get_objs, need, operator_context, r, set_props, vec
from ..core.registry import CommandError, command


def _bone_names(arm_obj):
    return [b.name for b in arm_obj.data.bones]


def _pbone(arm_obj, name):
    pb = arm_obj.pose.bones.get(name) if arm_obj.pose else None
    if pb is None:
        import difflib
        raise CommandError("NoSuchBone", f"armature {arm_obj.name!r} has no bone {name!r}", available=_bone_names(arm_obj)[:60],
                           suggestions=difflib.get_close_matches(str(name), _bone_names(arm_obj), n=4))
    return pb


@command("armature_create")
def armature_create(params):
    """bones: [{name, head:[x,y,z], tail:[x,y,z], parent?, connect?, roll?, deform?}] in object space (world if no `location`).
    Order does not matter for parents; they are linked after all bones exist."""
    name = params.get("name") or "Armature"
    bones = params.get("bones")
    if not bones:
        raise CommandError("BadParams", "`bones` is required: a list of {name, head, tail, parent?}")
    names = [b.get("name") for b in bones]
    if len(set(names)) != len(names) or None in names:
        raise CommandError("BadParams", "bone names must be present and unique", names=names)
    for b in bones:
        if b.get("parent") and b["parent"] not in names:
            raise CommandError("BadParams", f"bone {b['name']!r} has unknown parent {b['parent']!r}", bones=names)
    for b in bones:
        head, tail = vec(b.get("head"), 3, "head"), vec(b.get("tail"), 3, "tail")
        if head is None or tail is None:
            raise CommandError("BadParams", f"bone {b['name']!r} needs head and tail")
        if (Vector(head) - Vector(tail)).length < 1e-5:
            raise CommandError("BadParams", f"bone {b['name']!r} has zero length (head == tail)")
    adata = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, adata)
    h.link(obj, params.get("collection"))
    obj.location = vec(params.get("location"), 3, "location", (0, 0, 0))
    obj.show_in_front = bool(params.get("show_in_front", True))
    adata.display_type = params.get("display", "OCTAHEDRAL")
    try:
        with edit_mode(obj):
            for b in bones:
                eb = adata.edit_bones.new(b["name"])
                eb.head, eb.tail = b["head"], b["tail"]
                eb.roll = math.radians(float(b.get("roll", 0)))
                eb.use_deform = bool(b.get("deform", True))
            for b in bones:
                if b.get("parent"):
                    eb = adata.edit_bones[b["name"]]
                    eb.parent = adata.edit_bones[b["parent"]]
                    eb.use_connect = bool(b.get("connect", False))
    except Exception:
        bpy.data.objects.remove(obj)
        bpy.data.armatures.remove(adata)
        raise
    h.update()
    return {"armature": obj.name, "bones": _bone_names(obj),
            "roots": [b.name for b in adata.bones if b.parent is None]}


@command("rig_bind")
def rig_bind(params):
    """Skin meshes to an armature. method: auto (automatic weights) | envelope | empty | rigid
    (rigid = whole mesh to one bone, needs `bone`)."""
    arm = get_obj(params.get("armature"), {"ARMATURE"})
    meshes = get_objs(params.get("meshes") or params.get("mesh"), {"MESH"})
    method = str(params.get("method", "auto")).lower()
    out = []
    for m in meshes:
        if method == "rigid":
            (bone,) = need(params, "bone")
            _pbone(arm, bone)
            m.parent, m.parent_type, m.parent_bone = arm, "BONE", bone
            h.update()
            out.append({"mesh": m.name, "method": "rigid", "bone": bone})
            continue
        ops = {"auto": "ARMATURE_AUTO", "envelope": "ARMATURE_ENVELOPE", "empty": "ARMATURE_NAME"}
        if method not in ops:
            raise CommandError("BadMethod", f"unknown bind method {method!r}", valid=list(ops) + ["rigid"])
        with operator_context(arm, [m, arm]):
            bpy.ops.object.parent_set(type=ops[method])
        groups = len(m.vertex_groups)
        res = {"mesh": m.name, "method": method, "vertex_groups": groups}
        if method == "auto" and groups == 0:
            res["warning"] = ("automatic weights produced no vertex groups: the mesh is probably far from the bones "
                              "or non-manifold; try method='envelope' or check bone positions")
        out.append(res)
    return out


@command("pose_set")
def pose_set(params):
    """poses: {bone: {rotation:[deg xyz], location:[..], scale:[..]}}. `frame` keys the bones at that frame.
    Rotation is Euler degrees in the bone's LOCAL axes (bones are switched to XYZ Euler): local Y runs along the bone,
    so rotating about Y only twists; use X or Z to bend."""
    arm = get_obj(params.get("armature"), {"ARMATURE"})
    poses = params.get("poses")
    if not isinstance(poses, dict) or not poses:
        raise CommandError("BadParams", "`poses` must be a dict {bone: {rotation, location, scale}}")
    frame = params.get("frame")
    done = []
    for bname, p in poses.items():
        pb = _pbone(arm, bname)
        pb.rotation_mode = "XYZ"
        if p.get("rotation") is not None:
            pb.rotation_euler = [math.radians(x) for x in vec(p["rotation"], 3, "rotation")]
        if p.get("location") is not None:
            pb.location = vec(p["location"], 3, "location")
        if p.get("scale") is not None:
            pb.scale = vec(p["scale"], 3, "scale")
        if frame is not None:
            for path in ("rotation_euler", "location", "scale"):
                if p.get({"rotation_euler": "rotation"}.get(path, path)) is not None:
                    pb.keyframe_insert(data_path=path, frame=float(frame))
        done.append(bname)
    h.update()
    return {"posed": done, "keyed_at": frame}


@command("pose_reset")
def pose_reset(params):
    arm = get_obj(params.get("armature"), {"ARMATURE"})
    bones = params.get("bones") or [b.name for b in arm.data.bones]
    for n in bones:
        pb = _pbone(arm, n)
        pb.location, pb.scale = (0, 0, 0), (1, 1, 1)
        pb.rotation_euler, pb.rotation_quaternion = (0, 0, 0), (1, 0, 0, 0)
    h.update()
    return {"reset": bones}


@command("rig_info")
def rig_info(params):
    arm = get_obj(params.get("armature"), {"ARMATURE"})
    return {"armature": arm.name, "bones": [
        {"name": b.name, "parent": b.parent.name if b.parent else None, "head": r(b.head_local), "tail": r(b.tail_local),
         "length": round(b.length, 4), "deform": b.use_deform,
         "constraints": [c.type for c in arm.pose.bones[b.name].constraints]} for b in arm.data.bones],
        "skinned_meshes": [o.name for o in bpy.data.objects if o.type == "MESH" and
                           any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]}


@command("constraint_add")
def constraint_add(params):
    """Add a constraint to an object, or to a pose bone when `bone` is given.
    type e.g. TRACK_TO, COPY_ROTATION, COPY_LOCATION, LIMIT_ROTATION, IK, CHILD_OF, DAMPED_TRACK, FOLLOW_PATH."""
    obj = get_obj(params.get("object"))
    owner = obj
    if params.get("bone"):
        if obj.type != "ARMATURE":
            raise CommandError("BadParams", "`bone` needs an armature object")
        owner = _pbone(obj, params["bone"])
    ctype = str(params.get("type", "")).upper()
    valid = [e.identifier for e in bpy.types.Constraint.bl_rna.properties["type"].enum_items]
    if ctype not in valid:
        import difflib
        raise CommandError("BadConstraintType", f"unknown constraint {ctype!r}", valid=valid,
                           suggestions=difflib.get_close_matches(ctype, valid, n=4))
    c = owner.constraints.new(ctype)
    if params.get("name"):
        c.name = params["name"]
    settings = dict(params.get("settings") or {})
    if params.get("target"):
        settings["target"] = params["target"]
    if params.get("subtarget"):
        settings["subtarget"] = params["subtarget"]
    if ctype == "TRACK_TO":                                       # sensible defaults for cameras/lights
        settings.setdefault("track_axis", "TRACK_NEGATIVE_Z")
        settings.setdefault("up_axis", "UP_Y")
    res = set_props(c, settings)
    if res["errors"]:
        owner.constraints.remove(c)
        raise CommandError("BadSettings", "constraint not added: some settings were invalid", errors=res["errors"])
    h.update()
    return {"constraint": c.name, "type": c.type, "owner": getattr(owner, "name", None), "set": res["set"]}


@command("constraint_remove")
def constraint_remove(params):
    obj = get_obj(params.get("object"))
    owner = _pbone(obj, params["bone"]) if params.get("bone") else obj
    if params.get("all"):
        names = [c.name for c in owner.constraints]
        for c in list(owner.constraints):
            owner.constraints.remove(c)
        return {"removed": names}
    c = owner.constraints.get(params.get("name"))
    if c is None:
        raise CommandError("NoSuchConstraint", f"no constraint {params.get('name')!r}", available=[x.name for x in owner.constraints])
    owner.constraints.remove(c)
    return {"removed": [params.get("name")]}
