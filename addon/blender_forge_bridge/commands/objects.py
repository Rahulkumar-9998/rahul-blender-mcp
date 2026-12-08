"""Object-level commands: create, transform, duplicate, parent, origin, join, visibility, selection, collections, search,
rename, and generic validated property get/set."""
import math
import re

import bmesh
import bpy
from mathutils import Matrix, Vector

from .. import helpers as h
from ..cmdutil import (coerce, describe_props, get_collection, get_mat, get_obj, get_objs, need, obj_summary,
                       operator_context, r, rad3, resolve_target, set_props, vec, hide_state, lookup)
from ..core.registry import CommandError, command
from .session import create_checkpoint

KINDS = ["cube", "plane", "uv_sphere", "ico_sphere", "cylinder", "cone", "torus", "circle", "grid", "monkey",
         "empty", "light", "camera", "text", "curve"]


def _torus(bm, major, minor, ms, ns):
    verts = []
    for i in range(ms):
        a = 2 * math.pi * i / ms
        for j in range(ns):
            b = 2 * math.pi * j / ns
            x = (major + minor * math.cos(b)) * math.cos(a)
            y = (major + minor * math.cos(b)) * math.sin(a)
            verts.append(bm.verts.new((x, y, minor * math.sin(b))))
    for i in range(ms):
        for j in range(ns):
            bm.faces.new((verts[i * ns + j], verts[((i + 1) % ms) * ns + j],
                          verts[((i + 1) % ms) * ns + (j + 1) % ns], verts[i * ns + (j + 1) % ns]))


def _material(spec):
    if spec is None:
        return None
    if isinstance(spec, str):
        return get_mat(spec)
    if isinstance(spec, dict):
        spec = dict(spec)
        name = spec.pop("name", "Material")
        return h.mat(name, **spec)
    raise CommandError("BadParams", "material must be a name or {name,color,rough,metal,emit,...}")


FIT_TO_SIZE = {"uv_sphere", "ico_sphere", "cylinder", "cone", "torus", "circle", "monkey"}
KNOWN_PARAMS = {"kind", "name", "location", "rotation", "scale", "collection", "material", "smooth", "size", "segments",
                "rings", "radius", "radius2", "depth", "subdivisions", "major_radius", "minor_radius", "major_segments",
                "minor_segments", "fill", "x_segments", "y_segments", "bevel", "parent", "display", "display_size",
                "light_type", "energy", "color", "light_size", "lens", "make_active", "text", "font_size", "extrude",
                "points", "bevel_depth", "bevel_resolution", "curve_type", "closed"}


def _fit_mesh_to_size(ob, dims):
    """Scale the mesh data (not the object) so its bounding box matches `dims`."""
    me = ob.data
    if not me.vertices:
        return
    xs = [v.co for v in me.vertices]
    cur = [max(c[i] for c in xs) - min(c[i] for c in xs) for i in range(3)]
    f = [(d / c) if c > 1e-9 else 1.0 for d, c in zip(dims, cur)]
    for v in me.vertices:
        v.co = (v.co.x * f[0], v.co.y * f[1], v.co.z * f[2])
    me.update()


@command("object_create")
def object_create(params):
    kind = str(params.get("kind", "")).lower()
    if kind not in KINDS:
        raise CommandError("BadKind", f"unknown kind {kind!r}", valid=KINDS)
    name = params.get("name") or kind.replace("_", " ").title().replace(" ", "")
    loc = vec(params.get("location"), 3, "location", (0, 0, 0))
    rot = vec(params.get("rotation"), 3, "rotation", (0, 0, 0))
    scale = vec(params.get("scale"), 3, "scale", (1, 1, 1))
    coll = get_collection(params.get("collection"), create=True) or bpy.context.scene.collection
    mat = _material(params.get("material"))
    smooth = params.get("smooth", kind in {"uv_sphere", "ico_sphere", "cylinder", "cone", "torus", "monkey"})
    size = params.get("size", 1.0)
    seg = int(params.get("segments", 24))
    ob = None

    if kind == "cube":
        sx, sy, sz = vec(size, 3, "size")
        ob = h.box(name, (-sx / 2, -sy / 2, -sz / 2), (sx / 2, sy / 2, sz / 2), mat, bevel=float(params.get("bevel", 0)),
                   collection=coll)
    elif kind == "plane":
        sx, sy = vec(size, 2, "size")
        ob = h.plane(name, sx, sy, material=mat, collection=coll)
    elif kind == "uv_sphere":
        ob = h.sphere(name, float(params.get("radius", 0.5)), segments=seg, rings=int(params.get("rings", max(4, seg // 2))),
                      material=mat, smooth=smooth, collection=coll)
    elif kind == "cylinder":
        ob = h.cylinder(name, float(params.get("radius", 0.5)), float(params.get("depth", 1.0)), segments=seg,
                        material=mat, smooth=smooth, collection=coll)
    elif kind == "cone":
        ob = h.cylinder(name, float(params.get("radius", 0.5)), float(params.get("depth", 1.0)),
                        radius2=float(params.get("radius2", 0.0)), segments=seg, material=mat, smooth=smooth, collection=coll)
    else:
        bm = bmesh.new()
        if kind == "ico_sphere":
            bmesh.ops.create_icosphere(bm, subdivisions=int(params.get("subdivisions", 2)), radius=float(params.get("radius", 0.5)))
        elif kind == "torus":
            _torus(bm, float(params.get("major_radius", 0.5)), float(params.get("minor_radius", 0.15)),
                   int(params.get("major_segments", 32)), int(params.get("minor_segments", 12)))
        elif kind == "circle":
            bmesh.ops.create_circle(bm, cap_ends=bool(params.get("fill", True)), radius=float(params.get("radius", 0.5)),
                                    segments=seg)
        elif kind == "grid":
            bmesh.ops.create_grid(bm, x_segments=int(params.get("x_segments", 10)), y_segments=int(params.get("y_segments", 10)),
                                  size=float(size) / 2 if not isinstance(size, (list, tuple)) else float(size[0]) / 2)
        elif kind == "monkey":
            bmesh.ops.create_monkey(bm)
            if size != 1.0:
                bmesh.ops.scale(bm, vec=(float(size),) * 3, verts=bm.verts)
        if bm.verts:
            ob = h._finish(name, bm, (0, 0, 0), (0, 0, 0), mat, smooth, coll)
        else:
            bm.free()

    if kind == "empty":
        ob = h.empty(name, display=str(params.get("display", "PLAIN_AXES")), collection=coll)
        ob.empty_display_size = float(params.get("display_size", 1.0))
    elif kind == "light":
        ob = h.light(name, str(params.get("light_type", "POINT")).upper(), (0, 0, 0), float(params.get("energy", 100.0)),
                     params.get("color", "#ffffff"), params.get("light_size"), collection=coll)
    elif kind == "camera":
        ob = h.camera(name, (0, 0, 0), None, float(params.get("lens", 50.0)), bool(params.get("make_active", True)), coll)
    elif kind == "text":
        cu = bpy.data.curves.new(name, "FONT")
        cu.body = str(params.get("text", "Text"))
        cu.size = float(params.get("font_size", 1.0))
        cu.extrude = float(params.get("extrude", 0.0))
        ob = bpy.data.objects.new(name, cu)
        h.link(ob, coll)
        if mat:
            cu.materials.append(mat)
    elif kind == "curve":
        pts = params.get("points")
        if not pts or len(pts) < 2:
            raise CommandError("BadParams", "curve needs `points`: [[x,y,z], ...] (at least 2)")
        cu = bpy.data.curves.new(name, "CURVE")
        cu.dimensions = "3D"
        cu.bevel_depth = float(params.get("bevel_depth", 0.0))
        cu.bevel_resolution = int(params.get("bevel_resolution", 4))
        ctype = str(params.get("curve_type", "POLY")).upper()
        sp = cu.splines.new(ctype if ctype in ("POLY", "BEZIER", "NURBS") else "POLY")
        if sp.type == "BEZIER":
            sp.bezier_points.add(len(pts) - 1)
            for bp, p in zip(sp.bezier_points, pts):
                bp.co = vec(p, 3, "point")
                bp.handle_left_type = bp.handle_right_type = "AUTO"
        else:
            sp.points.add(len(pts) - 1)
            for sp_pt, p in zip(sp.points, pts):
                sp_pt.co = (*vec(p, 3, "point"), 1.0)
        sp.use_cyclic_u = bool(params.get("closed", False))
        ob = bpy.data.objects.new(name, cu)
        h.link(ob, coll)
        if mat:
            cu.materials.append(mat)

    if "size" in params and kind in FIT_TO_SIZE and ob.type == "MESH":
        _fit_mesh_to_size(ob, vec(size, 3, "size"))            # `size` = bounding dimensions for every mesh kind
    ob.location, ob.rotation_euler, ob.scale = loc, rad3(rot), scale
    if params.get("parent"):
        h.parent(ob, get_obj(params["parent"]))
    h.update()
    out = obj_summary(ob)
    ignored = sorted(set(params) - KNOWN_PARAMS)
    if ignored:                                                # never swallow a parameter silently
        out["ignored_params"] = ignored
        out["hint"] = f"these parameters do not apply to kind={kind!r}: {ignored}"
    return out


@command("object_transform")
def object_transform(params):
    objs = get_objs(params.get("names") or params.get("name"))
    loc, rot, sc = params.get("location"), params.get("rotation"), params.get("scale")
    off, rrot, sby = params.get("offset"), params.get("rotate"), params.get("scale_by")
    if all(x is None for x in (loc, rot, sc, off, rrot, sby)):
        raise CommandError("BadParams", "give at least one of location, rotation, scale, offset, rotate, scale_by")
    for o in objs:
        if loc is not None:
            o.location = vec(loc, 3, "location")
        if rot is not None:
            o.rotation_euler = rad3(vec(rot, 3, "rotation"))
        if sc is not None:
            o.scale = vec(sc, 3, "scale")
        if off is not None:
            o.location = Vector(o.location) + Vector(vec(off, 3, "offset"))
        if rrot is not None:
            e = o.rotation_euler.copy()
            for i, a in enumerate(rad3(vec(rrot, 3, "rotate"))):
                e[i] += a
            o.rotation_euler = e
        if sby is not None:
            f = vec(sby, 3, "scale_by")
            o.scale = tuple(a * b for a, b in zip(o.scale, f))
    h.update()
    return [obj_summary(o, brief=True) for o in objs]


@command("object_delete")
def object_delete(params):
    objs = get_objs(params.get("names") or params.get("name"))
    ck = None
    if len(objs) >= 5 or params.get("checkpoint"):
        ck = create_checkpoint("auto-before-delete", auto=True)["id"]
    names = [o.name for o in objs]
    victims = set(objs)
    if params.get("children"):
        stack = list(objs)
        while stack:
            for c in stack.pop().children:
                if c not in victims:
                    victims.add(c)
                    stack.append(c)
    for o in victims:
        bpy.data.objects.remove(o, do_unlink=True)
    purged = 0
    if params.get("purge_data", True):
        for coll in (bpy.data.meshes, bpy.data.curves, bpy.data.cameras, bpy.data.lights):
            for b in list(coll):
                if b.users == 0:
                    coll.remove(b)
                    purged += 1
    return {"deleted": len(victims), "names": names, "orphan_data_removed": purged, "checkpoint": ck}


@command("object_duplicate")
def object_duplicate(params):
    src = get_obj(params.get("name"))
    count = max(1, int(params.get("count", 1)))
    off = Vector(vec(params.get("offset"), 3, "offset", (1, 0, 0)))
    linked = bool(params.get("linked", False))
    base = params.get("new_name") or src.name
    out = []
    for i in range(1, count + 1):
        n = src.copy()
        if src.data is not None and not linked:
            n.data = src.data.copy()
        n.name = f"{base}.{i:03d}" if (count > 1 or not params.get("new_name")) else base
        for c in src.users_collection:
            c.objects.link(n)
        n.location = Vector(src.location) + off * i
        out.append(n)
    h.update()
    return [obj_summary(o, brief=True) for o in out]


@command("object_parent")
def object_parent(params):
    children = get_objs(params.get("children") or params.get("names"))
    p = params.get("parent")
    keep = bool(params.get("keep_transform", True))
    if p is None:  # unparent
        for c in children:
            h.update()
            w = c.matrix_world.copy()
            c.parent = None
            if keep:
                c.matrix_world = w
        return {"unparented": [c.name for c in children]}
    parent = get_obj(p)
    for c in children:
        if c is parent:
            raise CommandError("BadParams", "an object cannot be its own parent")
        h.parent(c, parent, keep)
    return {"parent": parent.name, "children": [c.name for c in children]}


@command("object_origin")
def object_origin(params):
    mode = str(params.get("mode", "center_bounds")).lower()
    objs = get_objs(params.get("names") or params.get("name"), {"MESH"})
    point = vec(params.get("point"), 3, "point") if params.get("point") is not None else None
    done = []
    for o in objs:
        me = o.data
        if me.users > 1:
            raise CommandError("SharedData", f"{o.name!r} shares mesh data with other objects; make it single-user first")
        co = [Vector(v.co) for v in me.vertices]
        if not co:
            continue
        lo = Vector((min(c.x for c in co), min(c.y for c in co), min(c.z for c in co)))
        hi = Vector((max(c.x for c in co), max(c.y for c in co), max(c.z for c in co)))
        if mode == "center_bounds":
            off = (lo + hi) / 2
        elif mode == "bottom_center":
            off = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, lo.z))
        elif mode == "top_center":
            off = Vector(((lo.x + hi.x) / 2, (lo.y + hi.y) / 2, hi.z))
        elif mode == "center_mass":
            off = sum(co, Vector()) / len(co)
        elif mode == "world_origin":
            h.update()
            off = o.matrix_world.inverted() @ Vector((0, 0, 0))
        elif mode == "point" and point is not None:
            h.update()
            off = o.matrix_world.inverted() @ Vector(point)
        else:
            raise CommandError("BadMode", f"unknown origin mode {mode!r}",
                               valid=["center_bounds", "bottom_center", "top_center", "center_mass", "world_origin", "point"])
        me.transform(Matrix.Translation(-off))
        o.location = Vector(o.location) + o.matrix_basis.to_3x3() @ off
        me.update()
        done.append(o.name)
    h.update()
    return {"mode": mode, "objects": done}


@command("object_apply_transform")
def object_apply_transform(params):
    objs = get_objs(params.get("names") or params.get("name"))
    flags = {k: bool(params.get(k, True)) for k in ("location", "rotation", "scale")}
    for o in objs:
        if o.data is not None and getattr(o.data, "users", 1) > 1:
            o.data = o.data.copy()  # applying transforms needs single-user data
    with operator_context(objs[0], objs):
        bpy.ops.object.transform_apply(**flags, properties=False)
    h.update()
    return [obj_summary(o, brief=True) for o in objs]


@command("object_join")
def object_join(params):
    objs = get_objs(params.get("names"), {"MESH"})
    if len(objs) < 2:
        raise CommandError("BadParams", "join needs at least two mesh objects")
    target = get_obj(params["target"]) if params.get("target") else objs[0]
    if target not in objs:
        objs.append(target)
    with operator_context(target, objs):
        bpy.ops.object.join()
    if params.get("name"):
        target.name = params["name"]
    h.update()
    return obj_summary(target)


@command("object_visibility")
def object_visibility(params):
    objs = get_objs(params.get("names") or params.get("name"), allow_empty=bool(params.get("isolate")))
    if params.get("isolate"):
        keep = set(objs)
        for o in bpy.context.scene.objects:
            try:
                o.hide_set(o not in keep)
            except RuntimeError:
                pass
    for o in objs:
        if params.get("hide") is not None:
            try:
                o.hide_set(bool(params["hide"]))
            except RuntimeError:
                pass
        if params.get("hide_viewport") is not None:
            o.hide_viewport = bool(params["hide_viewport"])
        if params.get("hide_render") is not None:
            o.hide_render = bool(params["hide_render"])
        if params.get("display_type") is not None:
            o.display_type = str(params["display_type"])
    return [{"name": o.name, "hidden": hide_state(o), "hide_render": o.hide_render} for o in objs]


@command("object_select")
def object_select(params):
    mode = str(params.get("mode", "set"))
    vl = bpy.context.view_layer
    if mode in ("set", "clear"):
        for o in vl.objects:
            o.select_set(False)
    objs = get_objs(params.get("names") or params.get("name"), allow_empty=True)
    for o in objs:
        o.select_set(mode != "remove")
    if params.get("active"):
        vl.objects.active = get_obj(params["active"])
    elif mode == "set" and objs:
        vl.objects.active = objs[-1]
    return {"selected": [o.name for o in bpy.context.selected_objects],
            "active": vl.objects.active.name if vl.objects.active else None}


@command("shade")
def shade(params):
    objs = get_objs(params.get("names") or params.get("name"), {"MESH"})
    smooth = bool(params.get("smooth", True))
    angle = params.get("angle")
    for o in objs:
        h.shade(o, smooth)
    note = None
    if smooth and angle is not None:
        try:
            with operator_context(objs[0], objs):
                bpy.ops.object.shade_smooth_by_angle(angle=math.radians(float(angle)))
        except Exception as e:  # noqa: BLE001
            note = f"smooth-by-angle unavailable ({e}); used plain smooth shading"
    return {"objects": [o.name for o in objs], "smooth": smooth, "angle": angle, "note": note}


# ------------------------------------------------------------------ collections
@command("collection_op")
def collection_op(params):
    action = params.get("action", "list")
    name = params.get("name")
    scene = bpy.context.scene

    def tree(c):
        return {"name": c.name, "objects": [o.name for o in c.objects][:100], "children": [tree(x) for x in c.children]}

    if action == "list":
        return tree(scene.collection)
    (name,) = need(params, "name")
    if action == "create":
        c = h.collection(name, get_collection(params["parent"], True) if params.get("parent") else None)
        return {"created": c.name}
    c = get_collection(name)
    objs = get_objs(params.get("objects"), allow_empty=True)
    if action == "delete":
        if not params.get("keep_objects", True):
            for o in list(c.all_objects):
                bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.collections.remove(c)
        return {"deleted": name}
    if action == "move_objects":
        for o in objs:
            for old in list(o.users_collection):
                old.objects.unlink(o)
            c.objects.link(o)
        return {"moved": [o.name for o in objs], "to": name}
    if action == "link_objects":
        for o in objs:
            if o.name not in c.objects:
                c.objects.link(o)
        return {"linked": [o.name for o in objs], "to": name}
    if action in ("hide", "show", "exclude", "include"):
        def find(lc):
            if lc.collection == c:
                return lc
            for ch in lc.children:
                f = find(ch)
                if f:
                    return f
        lc = find(bpy.context.view_layer.layer_collection)
        if lc is None:
            raise CommandError("NotInViewLayer", f"{name!r} is not in the active view layer")
        if action in ("hide", "show"):
            lc.hide_viewport = action == "hide"
        else:
            lc.exclude = action == "exclude"
        return {"collection": name, "hide_viewport": lc.hide_viewport, "excluded": lc.exclude}
    raise CommandError("BadAction", f"unknown action {action!r}",
                       valid=["list", "create", "delete", "move_objects", "link_objects", "hide", "show", "exclude", "include"])


# ------------------------------------------------------------------ find / rename
@command("find_objects")
def find_objects(params):
    pat = params.get("name_regex")
    rx = re.compile(pat, re.I) if pat else None
    sub = (params.get("name_contains") or "").lower()
    types = params.get("type")
    types = {types} if isinstance(types, str) else set(types or [])
    out = []
    for o in bpy.context.scene.objects:
        if types and o.type not in types:
            continue
        if sub and sub not in o.name.lower():
            continue
        if rx and not rx.search(o.name):
            continue
        if params.get("collection") and params["collection"] not in [c.name for c in o.users_collection]:
            continue
        if params.get("material") and params["material"] not in [s.material.name for s in o.material_slots if s.material]:
            continue
        if params.get("parent") and (not o.parent or o.parent.name != params["parent"]):
            continue
        if params.get("has_modifier") and params["has_modifier"].upper() not in [m.type for m in o.modifiers]:
            continue
        if params.get("min_faces") and (o.type != "MESH" or len(o.data.polygons) < int(params["min_faces"])):
            continue
        if params.get("visible_only") and hide_state(o):
            continue
        out.append(o)
    limit = int(params.get("limit", 200))
    return {"count": len(out), "objects": [obj_summary(o, brief=True) for o in out[:limit]], "truncated": len(out) > limit}


@command("batch_rename")
def batch_rename(params):
    objs = get_objs(params.get("names"))
    find, rep = params.get("find"), params.get("replace", "")
    prefix, suffix = params.get("prefix", ""), params.get("suffix", "")
    rx = re.compile(find) if (find and params.get("regex")) else None
    plan = []
    for i, o in enumerate(objs):
        n = o.name
        if find:
            n = rx.sub(rep, n) if rx else n.replace(find, rep)
        if params.get("pattern"):
            n = str(params["pattern"]).format(name=n, i=i + 1, index=i + 1, type=o.type.lower())
        plan.append((o, f"{prefix}{n}{suffix}"))
    if params.get("dry_run"):
        return {"dry_run": True, "plan": [{"from": o.name, "to": n} for o, n in plan]}
    before = [o.name for o, _ in plan]
    for o, n in plan:
        o.name = n
        if params.get("rename_data") and o.data is not None:
            o.data.name = o.name
    return {"renamed": [{"from": a, "to": o.name} for (o, _), a in zip(plan, before)]}


# ------------------------------------------------------------ generic properties
@command("props_get")
def props_get(params):
    tgt = resolve_target(params.get("target"))
    if not hasattr(tgt, "bl_rna"):
        return {"target": params.get("target"), "type": type(tgt).__name__,
                "items": list(tgt.keys())[:200] if hasattr(tgt, "keys") else str(tgt)[:200]}
    return {"target": params.get("target"), "type": tgt.bl_rna.identifier,
            "properties": describe_props(tgt, params.get("filter"), not params.get("writable_only"),
                                         int(params.get("limit", 200)))}


@command("props_set")
def props_set(params):
    tgt = resolve_target(params.get("target"))
    if not hasattr(tgt, "bl_rna"):
        raise CommandError("BadTarget", "target is not a Blender struct (it is a collection); index into it first")
    res = set_props(tgt, params.get("values") or {})
    h.update()
    if res["errors"] and not res["set"] and params.get("strict", True):
        first = next(iter(res["errors"].values()))
        raise CommandError(first["type"], f"no property could be set: {res['errors']}", errors=res["errors"])
    return res
