"""Read-only inspection: scene tree, objects, data-blocks, and live API introspection."""
import difflib
import inspect as pyinspect
import math

import bpy
from mathutils import Vector

from .. import helpers
from ..core import compat
from ..core.registry import CommandError, command
from ..core.serialize import to_jsonable
from ..util import version


def _r(seq, n=4):
    return [round(float(x), n) for x in seq]


def _bbox_world(o):
    try:
        pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
        return (_r((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))),
                _r((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))))
    except Exception:
        return None


def _obj_row(o, brief=False):
    row = {"name": o.name, "type": o.type, "parent": o.parent.name if o.parent else None,
           "collections": [c.name for c in o.users_collection],
           "location": _r(o.location), "rotation_deg": _r([math.degrees(a) for a in o.rotation_euler], 2),
           "scale": _r(o.scale), "dimensions": _r(o.dimensions)}
    if brief:
        return row
    bb = _bbox_world(o) if o.type not in {"EMPTY", "LIGHT", "CAMERA"} else None
    row.update({
        "data": o.data.name if getattr(o, "data", None) else None,
        "materials": [s.material.name for s in o.material_slots if s.material],
        "modifiers": [f"{m.name}:{m.type}" for m in o.modifiers],
        "hidden": _hidden(o),
        "bbox_world": bb,
    })
    if o.type == "MESH":
        row["verts"], row["faces"] = len(o.data.vertices), len(o.data.polygons)
    elif o.type == "LIGHT":
        row["light"] = {"type": o.data.type, "energy": o.data.energy}
    elif o.type == "CAMERA":
        row["camera"] = {"lens": o.data.lens, "type": o.data.type}
    return row


def _hidden(o):
    try:
        return bool(o.hide_viewport or o.hide_get())
    except RuntimeError:  # object is not in the active view layer
        return bool(o.hide_viewport)


def _coll_tree(c):
    return {"name": c.name, "objects": len(c.objects), "children": [_coll_tree(x) for x in c.children]}


@command("scene_tree")
def scene_tree(params):
    helpers.update()
    sc = bpy.context.scene
    types = params.get("type")
    types = {types} if isinstance(types, str) else set(types or [])
    needle = (params.get("name_contains") or "").lower()
    coll = params.get("collection")
    limit = int(params.get("limit", 300))
    brief = bool(params.get("brief", False))
    objs = []
    for o in sc.objects:
        if types and o.type not in types:
            continue
        if needle and needle not in o.name.lower():
            continue
        if coll and coll not in [c.name for c in o.users_collection]:
            continue
        objs.append(o)
    objs.sort(key=lambda o: (o.parent.name if o.parent else "", o.name))
    total = len(objs)
    mesh_objs = [o for o in objs if o.type == "MESH"]
    bb = helpers.bbox(mesh_objs) if mesh_objs else None
    return {
        "scene": sc.name, "total_matching": total, "returned": min(total, limit),
        "collections": _coll_tree(sc.collection),
        "scene_bbox": {"min": _r(bb[0]), "max": _r(bb[1]), "size": _r(bb[1] - bb[0])} if bb else None,
        "objects": [_obj_row(o, brief) for o in objs[:limit]],
        "truncated": total > limit,
    }


@command("inspect_object")
def inspect_object(params):
    helpers.update()
    name = params.get("name")
    o = bpy.data.objects.get(name)
    if o is None:
        raise CommandError("NoSuchObject", f"No object named {name!r}",
                           suggestions=difflib.get_close_matches(str(name), list(bpy.data.objects.keys()), n=5))
    d = _obj_row(o)
    d["children"] = [c.name for c in o.children]
    d["custom_props"] = to_jsonable({k: o[k] for k in o.keys() if not k.startswith("_")})
    d["constraints"] = [f"{c.name}:{c.type}" for c in o.constraints]
    mats = []
    for slot in o.material_slots:
        m = slot.material
        if not m:
            continue
        info = {"name": m.name, "users": m.users}
        nt = getattr(m, "node_tree", None)
        if nt:
            info["nodes"] = [n.bl_idname for n in nt.nodes][:40]
            b = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if b:
                info["principled"] = {k: to_jsonable(b.inputs[k].default_value)
                                      for k in ("Base Color", "Roughness", "Metallic") if k in b.inputs}
        mats.append(info)
    d["material_details"] = mats
    me = o.data if o.type == "MESH" else None
    if me:
        d["mesh"] = {"verts": len(me.vertices), "edges": len(me.edges), "faces": len(me.polygons),
                     "tris": sum(len(p.vertices) - 2 for p in me.polygons),
                     "uv_layers": [u.name for u in me.uv_layers],
                     "vertex_groups": [g.name for g in o.vertex_groups],
                     "shape_keys": [k.name for k in me.shape_keys.key_blocks] if me.shape_keys else []}
    if o.type == "ARMATURE":
        d["bones"] = [{"name": b.name, "parent": b.parent.name if b.parent else None,
                       "head": _r(b.head_local), "tail": _r(b.tail_local)} for b in o.data.bones]
    ad = o.animation_data
    if ad and ad.action:
        fcs = helpers.fcurves(o)
        frames = [kp.co[0] for fc in fcs for kp in fc.keyframe_points]
        d["animation"] = {"action": ad.action.name, "fcurves": len(fcs),
                          "frame_range": [min(frames), max(frames)] if frames else None,
                          "paths": sorted({fc.data_path for fc in fcs})[:30]}
    return d


@command("list_data")
def list_data(params):
    kind = params.get("kind", "materials")
    coll = getattr(bpy.data, kind, None)
    if coll is None or not hasattr(coll, "keys"):
        raise CommandError("BadKind", f"Unknown data collection {kind!r}",
                           valid=["objects", "meshes", "materials", "images", "actions", "armatures", "cameras",
                                  "lights", "collections", "node_groups", "curves", "textures", "worlds"])
    rows = [{"name": b.name, "users": b.users, "fake_user": b.use_fake_user, "orphan": b.users == 0}
            for b in coll]
    return {"kind": kind, "count": len(rows), "orphans": sum(r["orphan"] for r in rows), "items": rows[:500]}


@command("purge_orphans")
def purge_orphans(params):
    removed = 0
    for _ in range(3):  # nested orphans need several passes
        n = 0
        for attr in ("meshes", "materials", "cameras", "lights", "curves", "armatures", "actions",
                     "images", "node_groups", "textures"):
            for b in list(getattr(bpy.data, attr)):
                if b.users == 0 and not b.use_fake_user:
                    getattr(bpy.data, attr).remove(b)
                    n += 1
        removed += n
        if not n:
            break
    return {"removed": removed}


# -------------------------------------------------------- live API introspection
def _prop_info(prop):
    info = {"type": prop.type, "description": prop.description, "readonly": prop.is_readonly}
    if prop.type == "ENUM":
        info["enum"] = [e.identifier for e in prop.enum_items]
    if getattr(prop, "is_array", False):
        info["array_length"] = prop.array_length
    return info


def _resolve(path):
    """Resolve 'bpy.types.Action.fcurves' / 'bpy.ops.mesh.primitive_cube_add' / 'bpy.context.scene.render.engine'.

    Walks the whole path first, then describes only the final element. Returns (exists, kind, info).
    """
    parts = path.split(".")
    if parts[0] != "bpy" or len(parts) < 2:
        return False, "invalid", "path must start with 'bpy.' and name something"
    obj = parent = bpy
    for i, p in enumerate(parts[1:], 1):
        try:
            nxt = getattr(obj, p)
        except AttributeError:
            rna = getattr(obj, "bl_rna", None)
            props = getattr(rna, "properties", None)
            if props is not None and p in props and i == len(parts) - 1:  # RNA property not reachable as attribute
                return True, "property", _prop_info(props[p])
            return False, "missing", f"'{'.'.join(parts[:i])}' has no attribute '{p}'"
        except Exception as e:  # noqa: BLE001 - some getters need context
            return False, "error", f"reading '{'.'.join(parts[:i + 1])}' raised {type(e).__name__}: {e}"
        parent, obj = obj, nxt
    name = parts[-1]
    rna = getattr(parent, "bl_rna", None)
    props = getattr(rna, "properties", None)
    funcs = getattr(rna, "functions", None)
    if props is not None and name in props:
        return True, "property", _prop_info(props[name])
    if funcs is not None and name in funcs:
        return True, "function", funcs[name].description
    if type(obj).__name__ == "BPyOpFunction":  # Blender returns a placeholder for ANY operator name
        try:
            return True, "operator", obj.get_rna_type().description
        except (KeyError, RuntimeError):
            return False, "missing", f"no operator '{path}'"
    return True, type(obj).__name__, None


@command("api_check")
def api_check(params):
    """Check dotted API paths; 'path=VALUE' additionally validates an enum value."""
    out = []
    for raw in params.get("paths") or []:
        path, _, value = raw.partition("=")
        exists, kind, info = _resolve(path.strip())
        row = {"path": path.strip(), "exists": exists, "kind": kind}
        if info is not None:
            row["info"] = info
        if value and exists and isinstance(info, dict) and "enum" in info:
            row["value_valid"] = value.strip() in info["enum"]
            row["valid_values"] = info["enum"]
        out.append(row)
    return {"blender": bpy.app.version_string, "results": out}


@command("describe_rna")
def describe_rna(params):
    name = params.get("type_name")
    cls = getattr(bpy.types, str(name), None)
    if cls is None or not hasattr(cls, "bl_rna"):
        raise CommandError("NoSuchType", f"bpy.types has no RNA type {name!r}",
                           suggestions=difflib.get_close_matches(str(name), dir(bpy.types), n=6))
    needle = (params.get("filter") or "").lower()
    props = []
    for p in cls.bl_rna.properties:
        if p.identifier == "rna_type" or (needle and needle not in p.identifier.lower()):
            continue
        row = {"name": p.identifier, "type": p.type + ("[]" if getattr(p, "is_array", False) else ""),
               "readonly": p.is_readonly, "desc": p.description[:100]}
        if p.type == "ENUM":
            row["enum"] = [e.identifier for e in p.enum_items][:40]
        if p.type in {"POINTER", "COLLECTION"} and getattr(p, "fixed_type", None):
            row["of"] = p.fixed_type.identifier
        props.append(row)
    funcs = [f.identifier for f in cls.bl_rna.functions if not needle or needle in f.identifier.lower()]
    base = cls.bl_rna.base.identifier if cls.bl_rna.base else None
    return {"type": name, "base": base, "description": cls.bl_rna.description,
            "properties": props[:300], "functions": funcs, "truncated": len(props) > 300}


_TREE_FOR_PREFIX = (("Shader", "ShaderNodeTree"), ("Geometry", "GeometryNodeTree"),
                    ("Function", "GeometryNodeTree"), ("Compositor", "CompositorNodeTree"),
                    ("Texture", "TextureNodeTree"))


@command("node_sockets")
def node_sockets(params):
    """List the real input/output socket names of a node type on this Blender version."""
    ntype = str(params.get("node_type"))
    tree_type = next((t for pre, t in _TREE_FOR_PREFIX if ntype.startswith(pre)), "ShaderNodeTree")
    tree = bpy.data.node_groups.new("__forge_tmp__", tree_type)
    try:
        try:
            node = tree.nodes.new(ntype)
        except Exception as e:
            raise CommandError("NoSuchNode", f"Cannot create {ntype!r} in a {tree_type}: {e}",
                               suggestions=difflib.get_close_matches(
                                   ntype, [n for n in dir(bpy.types) if n.startswith(ntype[:8])], n=6))
        def sock(s):
            row = {"name": s.name, "type": s.type}
            if hasattr(s, "default_value"):
                row["default"] = to_jsonable(s.default_value)
            return row
        return {"node_type": ntype, "tree": tree_type,
                "inputs": [sock(s) for s in node.inputs], "outputs": [sock(s) for s in node.outputs],
                "properties": [p.identifier for p in node.bl_rna.properties
                               if p.identifier not in {"rna_type", "inputs", "outputs"}][:40]}
    finally:
        bpy.data.node_groups.remove(tree)


@command("api_notes")
def api_notes(params):
    return {"blender": bpy.app.version_string, "notes": compat.notes_for_version(version())}


@command("helpers_doc")
def helpers_doc(params):
    out = []
    for name, fn in pyinspect.getmembers(helpers, pyinspect.isfunction):
        if name.startswith("_") or fn.__module__ != helpers.__name__:
            continue
        out.append({"name": f"h.{name}", "signature": str(pyinspect.signature(fn)),
                    "doc": (pyinspect.getdoc(fn) or "").strip()})
    return {"helpers": out, "also_in_namespace": ["bpy", "bmesh", "math", "mathutils", "Vector", "Matrix",
                                                  "Euler", "Quaternion", "Color", "result"]}
