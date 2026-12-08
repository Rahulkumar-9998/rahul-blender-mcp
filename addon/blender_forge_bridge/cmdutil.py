"""Shared plumbing for command modules: lookups with suggestions, validated RNA property access, summaries."""
import difflib
import math
import re

import bpy
from mathutils import Vector

from . import helpers as h
from .core.registry import CommandError

# bpy.data collection for each ID type that can appear as a pointer property
ID_COLLECTIONS = {
    "Object": "objects", "Material": "materials", "Image": "images", "Collection": "collections",
    "World": "worlds", "Action": "actions", "NodeTree": "node_groups", "ShaderNodeTree": "node_groups",
    "GeometryNodeTree": "node_groups", "CompositorNodeTree": "node_groups", "Camera": "cameras",
    "Light": "lights", "Mesh": "meshes", "Curve": "curves", "Armature": "armatures", "Text": "texts",
    "Texture": "textures", "Scene": "scenes", "Library": "libraries",
}


def r(seq, n=4):
    return [round(float(x), n) for x in seq]


def need(params, *keys):
    missing = [k for k in keys if params.get(k) is None]
    if missing:
        raise CommandError("BadParams", f"missing required parameter(s): {', '.join(missing)}")
    return [params[k] for k in keys]


def vec(v, n=3, name="value", default=None):
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return tuple([float(v)] * n)
    try:
        t = tuple(float(x) for x in v)
    except (TypeError, ValueError):
        raise CommandError("BadParams", f"{name} must be a list of {n} numbers, got {v!r}")
    if len(t) != n:
        raise CommandError("BadParams", f"{name} must have {n} numbers, got {len(t)}: {v!r}")
    return t


def rad3(v):
    return tuple(math.radians(a) for a in v)


def lookup(collection, name, what):
    """bpy.data collection lookup with did-you-mean suggestions."""
    item = collection.get(name)
    if item is None:
        raise CommandError(f"NoSuch{what}", f"No {what.lower()} named {name!r}",
                           suggestions=difflib.get_close_matches(str(name), list(collection.keys()), n=5),
                           available=list(collection.keys())[:30])
    return item


def get_obj(name, types=None):
    o = lookup(bpy.data.objects, name, "Object")
    if types and o.type not in types:
        raise CommandError("WrongObjectType", f"{name!r} is a {o.type}, expected {sorted(types)}")
    return o


def get_objs(names, types=None, allow_empty=False):
    if names is None:
        names = []
    if isinstance(names, str):
        names = [names]
    objs = [get_obj(n, types) for n in names]
    if not objs and not allow_empty:
        raise CommandError("BadParams", "at least one object name is required")
    return objs


def get_mat(name):
    return lookup(bpy.data.materials, name, "Material")


def get_collection(name, create=False):
    if name is None:
        return None
    c = bpy.data.collections.get(name)
    if c is None:
        if not create:
            raise CommandError("NoSuchCollection", f"No collection named {name!r}",
                               suggestions=difflib.get_close_matches(str(name), list(bpy.data.collections.keys()), n=5))
        c = h.collection(name)
    return c


@__import__("contextlib").contextmanager
def operator_context(active=None, selected=None):
    """Context for bpy.ops that need an active/selected object (no UI required)."""
    sel = list(selected if selected is not None else ([active] if active else []))
    kw = {}
    if active is not None:
        kw.update(object=active, active_object=active)
    kw.update(selected_objects=sel, selected_editable_objects=sel)
    with bpy.context.temp_override(**kw):
        yield


def obj_summary(o, brief=False):
    row = {"name": o.name, "type": o.type, "parent": o.parent.name if o.parent else None,
           "collections": [c.name for c in o.users_collection],
           "location": r(o.location), "rotation_deg": r([math.degrees(a) for a in o.rotation_euler], 2),
           "scale": r(o.scale), "dimensions": r(o.dimensions)}
    if brief:
        return row
    row["materials"] = [s.material.name for s in o.material_slots if s.material]
    row["modifiers"] = [f"{m.name}:{m.type}" for m in o.modifiers]
    if o.type == "MESH":
        row["verts"], row["faces"] = len(o.data.vertices), len(o.data.polygons)
    return row


def hide_state(o):
    try:
        return bool(o.hide_viewport or o.hide_get())
    except RuntimeError:
        return bool(o.hide_viewport)


# --------------------------------------------------------------- RNA properties
_TOKEN = re.compile(r"""\s*(?:\.?([A-Za-z_]\w*)|\[\s*(?:"([^"]*)"|'([^']*)'|(-?\d+))\s*\])""")
_ROOTS = {"scene": lambda: bpy.context.scene, "view_layer": lambda: bpy.context.view_layer,
          "world": lambda: bpy.context.scene.world, "render": lambda: bpy.context.scene.render,
          "preferences": lambda: bpy.context.preferences}


def resolve_target(path):
    """Safely resolve e.g. `objects["Cube"].modifiers["Bevel"]` or `scene.render` (attribute/index access only)."""
    if not isinstance(path, str) or not path.strip():
        raise CommandError("BadParams", "target path is required")
    p = path.strip()
    for pre in ("bpy.data.", "bpy.context."):
        if p.startswith(pre):
            p = p[len(pre):]
    pos, obj, first = 0, None, True
    while pos < len(p):
        m = _TOKEN.match(p, pos)
        if not m:
            raise CommandError("BadTarget", f"cannot parse {path!r} at position {pos}: {p[pos:pos + 20]!r}",
                               hint='use attribute/index access only, e.g. objects["Cube"].modifiers["Bevel"]')
        attr, dq, sq, idx = m.groups()
        pos = m.end()
        try:
            if attr is not None:
                if first:
                    if attr in _ROOTS:
                        obj = _ROOTS[attr]()
                    elif hasattr(bpy.data, attr):
                        obj = getattr(bpy.data, attr)
                    else:
                        raise CommandError("BadTarget", f"unknown root {attr!r}",
                                           valid=sorted(_ROOTS) + ["objects", "materials", "meshes", "cameras", "lights",
                                                                   "collections", "worlds", "scenes", "node_groups", "images"])
                elif attr.startswith("_"):
                    raise CommandError("BadTarget", "private attributes are not accessible")
                else:
                    obj = getattr(obj, attr)
            else:
                key = dq if dq is not None else sq if sq is not None else int(idx)
                obj = obj[key]
        except CommandError:
            raise
        except (KeyError, IndexError):
            near = difflib.get_close_matches(str(dq or sq or ""), list(obj.keys()), n=5) if hasattr(obj, "keys") else []
            raise CommandError("BadTarget", f"{path!r}: no such item {dq or sq or idx!r}", suggestions=near)
        except AttributeError as e:
            raise CommandError("BadTarget", f"{path!r}: {e}")
        first = False
    if obj is None:
        raise CommandError("BadTarget", f"{path!r} resolved to None")
    return obj


def _probe_enum(owner, pid):
    """Dynamic enums (color-management views/looks, some node/engine enums) expose only a placeholder statically.
    Blender lists the real choices in the error for an invalid value, so provoke it and read them back."""
    try:
        keep = getattr(owner, pid)
    except Exception:  # noqa: BLE001
        return None
    try:
        setattr(owner, pid, "\x00not-a-choice")
    except TypeError as e:
        m = re.search(r"not found in \((.*)\)", str(e), re.S)
        if m:
            return re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1))
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            setattr(owner, pid, keep)
        except Exception:  # noqa: BLE001
            pass
    return None


def _enum_items(prop, owner):
    try:
        items = [e.identifier for e in prop.enum_items]
    except Exception:  # noqa: BLE001 - dynamic enums need the owner instance
        try:
            items = [e.identifier for e in owner.bl_rna.properties[prop.identifier].enum_items]
        except Exception:  # noqa: BLE001
            items = None
    if not prop.is_enum_flag and (items is None or items == [] or items == ["NONE"]):
        probed = _probe_enum(owner, prop.identifier)
        if probed:
            return probed
    return items


def coerce(owner, prop, value):
    """Convert a JSON value into what the RNA property wants; raises CommandError with valid choices."""
    pid, t = prop.identifier, prop.type
    arr = getattr(prop, "is_array", False)
    if t == "BOOLEAN":
        return [bool(x) for x in value] if arr else bool(value)
    if t == "INT":
        return [int(x) for x in value] if arr else int(value)
    if t == "FLOAT":
        if arr:
            if isinstance(value, str) and prop.subtype in ("COLOR", "COLOR_GAMMA"):
                rgb = h.srgb(value) if prop.subtype == "COLOR" else tuple(int(value.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
                value = list(rgb) + ([1.0] * (prop.array_length - 3))
            value = [float(x) for x in value]
            if len(value) != prop.array_length and not getattr(prop, "array_dimensions", None) == (4, 4):
                if prop.subtype in ("COLOR", "COLOR_GAMMA") and len(value) == 3 and prop.array_length == 4:
                    value.append(1.0)
                else:
                    raise CommandError("BadValue", f"{pid} needs {prop.array_length} numbers, got {len(value)}")
            return value
        return float(value)
    if t == "STRING":
        return str(value)
    if t == "ENUM":
        items = _enum_items(prop, owner)
        if prop.is_enum_flag:
            vals = {value} if isinstance(value, str) else set(value)
            bad = [v for v in vals if items and v not in items]
            if bad:
                raise CommandError("BadValue", f"{pid}: invalid {bad}", valid=items)
            return vals
        if items is not None and value not in items:
            raise CommandError("BadValue", f"{pid}: {value!r} is not valid", valid=items,
                               suggestions=difflib.get_close_matches(str(value), items, n=3))
        return value
    if t == "POINTER":
        if value is None:
            return None
        fixed = prop.fixed_type.identifier if prop.fixed_type else ""
        coll = ID_COLLECTIONS.get(fixed)
        if coll is None:
            raise CommandError("BadValue", f"{pid}: cannot assign a {fixed or 'struct'} by name")
        return lookup(getattr(bpy.data, coll), value, fixed)
    raise CommandError("BadValue", f"{pid}: properties of type {t} cannot be set here")


def set_props(owner, values):
    """Set many properties (keys may be dotted paths like 'render.resolution_x'). Returns {'set': {...}, 'errors': {...}}."""
    done, errors = {}, {}
    for key, value in (values or {}).items():
        try:
            tgt, name = owner, key
            if "." in key:
                *chain, name = key.split(".")
                for c in chain:
                    tgt = getattr(tgt, c)
            props = tgt.bl_rna.properties
            if name not in props:
                raise CommandError("NoSuchProperty", f"{type(tgt).__name__} has no property {name!r}",
                                   suggestions=difflib.get_close_matches(name, list(props.keys()), n=5))
            prop = props[name]
            if prop.is_readonly:
                raise CommandError("ReadOnly", f"{name} is read-only")
            setattr(tgt, name, coerce(tgt, prop, value))
            done[key] = to_plain(getattr(tgt, name))
        except CommandError as e:
            errors[key] = {"type": e.type, "message": e.message, **e.details}
        except Exception as e:  # noqa: BLE001
            errors[key] = {"type": type(e).__name__, "message": str(e)}
    return {"set": done, "errors": errors}


def to_plain(v):
    from .core.serialize import to_jsonable
    return to_jsonable(v)


def describe_props(owner, name_filter=None, include_readonly=True, limit=200):
    out = []
    needle = (name_filter or "").lower()
    for p in owner.bl_rna.properties:
        if p.identifier == "rna_type" or (needle and needle not in p.identifier.lower()):
            continue
        if p.is_readonly and not include_readonly:
            continue
        row = {"name": p.identifier, "type": p.type + ("[%d]" % p.array_length if getattr(p, "is_array", False) else ""),
               "readonly": p.is_readonly}
        try:
            v = getattr(owner, p.identifier)
        except Exception:  # noqa: BLE001
            v = None
        if p.type == "POINTER":
            row["value"] = getattr(v, "name", None) if v is not None else None
            row["of"] = p.fixed_type.identifier if p.fixed_type else None
        elif p.type == "COLLECTION":
            row["count"] = len(v) if v is not None else 0
        else:
            row["value"] = to_plain(v)
        if p.type == "ENUM":
            items = _enum_items(p, owner)
            if items:
                row["enum"] = items[:40]
        if p.description:
            row["desc"] = p.description[:90]
        out.append(row)
        if len(out) >= limit:
            break
    return out


def world_bbox(objs):
    h.update()
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    if not pts:
        return None
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return mn, mx


@__import__("contextlib").contextmanager
def edit_mode(obj):
    """Enter edit mode on `obj` and always leave it again.
    temp_override alone does not change the real active object, so mode_set silently stays in object mode;
    the object must be in the view layer (needs a depsgraph update after linking) and actually active."""
    vl = bpy.context.view_layer
    h.update()
    prev = vl.objects.active
    if prev is not None and prev.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    vl.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    if obj.mode != "EDIT":
        raise CommandError("ModeSwitchFailed", f"could not enter edit mode on {obj.name!r}")
    try:
        yield
    finally:
        if obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        if prev is not None and prev.name in bpy.data.objects:
            vl.objects.active = bpy.data.objects[prev.name]
