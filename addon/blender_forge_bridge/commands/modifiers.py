"""Modifiers: add, list, edit, remove, apply, reorder - with friendly aliases and validated settings."""
import bpy

from .. import helpers as h
from ..cmdutil import describe_props, get_obj, get_objs, need, operator_context, set_props
from ..core.registry import CommandError, command

ALIASES = {
    "bevel": "BEVEL", "subsurf": "SUBSURF", "subdivision": "SUBSURF", "subdiv": "SUBSURF", "array": "ARRAY",
    "mirror": "MIRROR", "solidify": "SOLIDIFY", "decimate": "DECIMATE", "triangulate": "TRIANGULATE", "weld": "WELD",
    "wireframe": "WIREFRAME", "displace": "DISPLACE", "boolean": "BOOLEAN", "shrinkwrap": "SHRINKWRAP",
    "simple_deform": "SIMPLE_DEFORM", "curve": "CURVE", "lattice": "LATTICE", "armature": "ARMATURE", "nodes": "NODES",
    "geometry_nodes": "NODES", "edge_split": "EDGE_SPLIT", "remesh": "REMESH", "screw": "SCREW", "skin": "SKIN",
    "cast": "CAST", "wave": "WAVE", "build": "BUILD", "data_transfer": "DATA_TRANSFER", "weighted_normal": "WEIGHTED_NORMAL",
}


def _type_ids():
    return [e.identifier for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items]


def _resolve_type(t):
    t = str(t)
    ids = _type_ids()
    if t.upper() in ids:
        return t.upper()
    if t.lower() in ALIASES and ALIASES[t.lower()] in ids:
        return ALIASES[t.lower()]
    import difflib
    raise CommandError("BadModifierType", f"unknown modifier type {t!r}", valid=ids,
                       suggestions=difflib.get_close_matches(t.upper(), ids, n=4))


def _mod(obj, name):
    m = obj.modifiers.get(name)
    if m is None:
        import difflib
        raise CommandError("NoSuchModifier", f"{obj.name!r} has no modifier {name!r}",
                           available=[x.name for x in obj.modifiers], suggestions=difflib.get_close_matches(str(name), [x.name for x in obj.modifiers], n=3))
    return m


def _summary(m, detail=False):
    d = {"name": m.name, "type": m.type, "show_viewport": m.show_viewport, "show_render": m.show_render}
    if m.type == "NODES":
        from .nodes import gn_get_inputs
        d["node_group"] = m.node_group.name if m.node_group else None
        d["inputs"] = gn_get_inputs(m)
    if detail:
        d["properties"] = describe_props(m, None, False, 60)
    return d


@command("modifier_add")
def modifier_add(params):
    obj = get_obj(params.get("object"))
    mtype = _resolve_type(params.get("type"))
    m = obj.modifiers.new(params.get("name") or mtype.title().replace("_", ""), mtype)
    res = set_props(m, params.get("settings") or {})
    if res["errors"]:
        obj.modifiers.remove(m)                               # all-or-nothing: do not leave a half-configured modifier
        raise CommandError("BadSettings", "modifier not added: some settings were invalid", errors=res["errors"])
    h.update()
    return {"object": obj.name, "modifier": _summary(m), "set": res["set"]}


@command("modifier_list")
def modifier_list(params):
    obj = get_obj(params.get("object"))
    return {"object": obj.name, "modifiers": [_summary(m, bool(params.get("detail"))) for m in obj.modifiers]}


@command("modifier_edit")
def modifier_edit(params):
    obj = get_obj(params.get("object"))
    m = _mod(obj, params.get("name"))
    res = set_props(m, params.get("settings") or {})
    if res["errors"] and not res["set"]:
        raise CommandError("NothingSet", "no setting could be applied", errors=res["errors"])
    h.update()
    return {"modifier": m.name, **res}


@command("modifier_remove")
def modifier_remove(params):
    obj = get_obj(params.get("object"))
    if params.get("all"):
        names = [m.name for m in obj.modifiers]
        obj.modifiers.clear()
        return {"removed": names}
    obj.modifiers.remove(_mod(obj, params.get("name")))
    return {"removed": [params.get("name")]}


@command("modifier_apply")
def modifier_apply(params):
    objs = get_objs(params.get("objects") or params.get("object"), {"MESH", "CURVE"})
    results = []
    for obj in objs:
        names = [m.name for m in obj.modifiers] if params.get("all") else [params.get("name")]
        if not names or names == [None]:
            raise CommandError("BadParams", "give `name` or all=true")
        if obj.data.users > 1:
            obj.data = obj.data.copy()                        # apply needs single-user data
        for n in names:
            _mod(obj, n)
            before = len(obj.data.vertices) if obj.type == "MESH" else None
            with operator_context(obj, [obj]):
                bpy.ops.object.modifier_apply(modifier=n)
            results.append({"object": obj.name, "applied": n, "verts_before": before,
                            "verts_after": len(obj.data.vertices) if obj.type == "MESH" else None})
    h.update()
    return results


@command("modifier_move")
def modifier_move(params):
    obj = get_obj(params.get("object"))
    m = _mod(obj, params.get("name"))
    (idx,) = need(params, "index")
    with operator_context(obj, [obj]):
        bpy.ops.object.modifier_move_to_index(modifier=m.name, index=int(idx))
    return {"order": [x.name for x in obj.modifiers]}
