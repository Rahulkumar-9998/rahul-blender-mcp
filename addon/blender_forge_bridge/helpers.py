"""Scene-building helpers, available inside `execute` as `h`.

All helpers are idempotent where it makes sense (materials are reused by
name), version-tolerant (socket and engine names differ between Blender
releases) and take plain tuples, so one short call replaces dozens of lines of
boilerplate.  Colors accept '#rrggbb', (r,g,b) in 0-255, or (r,g,b) in 0-1.
"""
import math

import bmesh
import bpy
from mathutils import Euler, Vector

from .util import ui_override  # noqa: F401  (re-exported as h.ui_override)

_default = {"collection": None}


# ------------------------------------------------------------------ colors
def srgb(color):
    """Convert '#rrggbb' / 0-255 / 0-1 sRGB to a linear (r, g, b) tuple."""
    if isinstance(color, str):
        c = color.strip().lstrip("#")
        if len(c) in (3, 4):                      # '#fff' / '#ffff' shorthand
            c = "".join(ch * 2 for ch in c)
        try:
            rgb = tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
        except ValueError:
            raise ValueError(f"invalid color {color!r}: use '#rrggbb', '#rgb', or (r, g, b)")
    else:
        rgb = tuple(float(x) for x in color[:3])
        if max(rgb) > 1.0:
            rgb = tuple(x / 255.0 for x in rgb)
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in rgb)


def _set_input(node, names, value):
    for n in names if isinstance(names, (list, tuple)) else (names,):
        sock = node.inputs.get(n)
        if sock is not None:
            sock.default_value = value
            return True
    return False


def mat(name, color="#cccccc", rough=0.6, metal=0.0, emit=None, emit_strength=1.0, alpha=1.0):
    """Get-or-create a Principled material. Returns the Material."""
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    lin = srgb(color) + (1.0,)
    m.diffuse_color = lin
    bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = m.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
    _set_input(bsdf, "Base Color", lin)
    _set_input(bsdf, "Roughness", rough)
    _set_input(bsdf, "Metallic", metal)
    _set_input(bsdf, "Alpha", alpha)
    if emit is not None:
        _set_input(bsdf, ("Emission Color", "Emission"), srgb(emit) + (1.0,))
        _set_input(bsdf, "Emission Strength", emit_strength)
    return m


# ------------------------------------------------------------- collections
def collection(name, parent=None, make_default=False):
    """Get-or-create a collection linked under `parent` (default: scene root)."""
    c = bpy.data.collections.get(name)
    if c is None:
        c = bpy.data.collections.new(name)
    parent = parent or bpy.context.scene.collection
    if c.name not in parent.children:
        try:
            parent.children.link(c)
        except RuntimeError:
            pass
    if make_default:
        _default["collection"] = c
    return c


def set_default_collection(c):
    """New objects made by helpers are linked into this collection."""
    _default["collection"] = c


def _target(c=None):
    if c is not None:
        return c
    d = _default["collection"]
    try:  # the default may have been deleted/rolled back since it was set
        if d is not None and bpy.data.collections.get(d.name) is d:
            return d
    except ReferenceError:
        pass
    _default["collection"] = None
    return bpy.context.scene.collection


def link(obj, c=None):
    """Link obj into collection c (default collection otherwise), unlinking it elsewhere."""
    c = _target(c)
    for old in list(obj.users_collection):
        if old != c:
            old.objects.unlink(obj)
    if obj.name not in c.objects:
        c.objects.link(obj)
    return obj


# ---------------------------------------------------------------- geometry
def _finish(name, bm, location, rotation, material, smooth, c, bevel=0.0):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = bool(smooth)
    ob = bpy.data.objects.new(name, me)
    link(ob, c)
    ob.location = location
    ob.rotation_euler = Euler([math.radians(a) for a in rotation])
    if material is not None:
        me.materials.append(material)
    if bevel:
        mod = ob.modifiers.new("Bevel", "BEVEL")
        mod.width, mod.segments, mod.limit_method = bevel, 2, "ANGLE"
    return ob


def box(name, min, max, material=None, bevel=0.0, rotation=(0, 0, 0), origin=None, collection=None):
    """Axis-aligned box from corner `min` to corner `max` (meters).

    `origin` (x,y,z) puts the object origin there (e.g. a door hinge) while the
    geometry stays where min/max say. `rotation` is in degrees.
    """
    (x0, y0, z0), (x1, y1, z1) = min, max
    center = Vector(((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2))
    org = Vector(origin) if origin is not None else center
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= (x1 - x0)
        v.co.y *= (y1 - y0)
        v.co.z *= (z1 - z0)
        v.co += center - org
    return _finish(name, bm, org, rotation, material, bevel > 0, collection, bevel)


def cylinder(name, radius, depth, location=(0, 0, 0), radius2=None, segments=24,
             rotation=(0, 0, 0), material=None, smooth=True, collection=None):
    """Cylinder/cone along local Z, centered at `location`. radius2 makes a cone/frustum."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=segments,
                          radius1=radius, radius2=radius if radius2 is None else radius2, depth=depth)
    return _finish(name, bm, location, rotation, material, smooth, collection)


def sphere(name, radius, location=(0, 0, 0), scale=(1, 1, 1), rotation=(0, 0, 0),
           segments=16, rings=8, material=None, smooth=True, collection=None):
    """UV sphere; non-uniform `scale` makes ellipsoids (leaves, pillows)."""
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=segments, v_segments=rings, radius=radius)
    ob = _finish(name, bm, location, rotation, material, smooth, collection)
    ob.scale = scale
    return ob


def plane(name, size_x, size_y, location=(0, 0, 0), rotation=(0, 0, 0), material=None, collection=None):
    """Flat rectangle size_x by size_y in local XY, facing +Z."""
    bm = bmesh.new()
    hx, hy = size_x / 2.0, size_y / 2.0
    vs = [bm.verts.new(c) for c in ((-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0))]
    bm.faces.new(vs)
    return _finish(name, bm, location, rotation, material, False, collection)


def empty(name, location=(0, 0, 0), display="PLAIN_AXES", collection=None):
    ob = bpy.data.objects.new(name, None)
    ob.empty_display_type = display
    ob.location = location
    link(ob, collection)
    return ob


def shade(obj, smooth=True):
    """Set smooth/flat shading on a mesh object (works on every Blender version)."""
    for p in obj.data.polygons:
        p.use_smooth = bool(smooth)
    return obj


def parent(child, parent_obj, keep_transform=True):
    """Parent child to parent_obj. keep_transform keeps its world position."""
    update()
    world = child.matrix_world.copy()
    child.parent = parent_obj
    if keep_transform:
        child.matrix_parent_inverse = parent_obj.matrix_world.inverted()
        child.matrix_world = world
    return child


# ------------------------------------------------------------ lights/camera
def look_at(obj, target):
    """Rotate obj (camera/light) so its -Z axis points at target (x,y,z)."""
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return obj


def light(name, kind="POINT", location=(0, 0, 3), energy=100.0, color="#ffffff",
          size=None, rotation=(0, 0, 0), target=None, collection=None):
    """kind: POINT | SUN | SPOT | AREA. size = area size (m) or soft radius."""
    ld = bpy.data.lights.new(name, kind)
    ld.energy = energy
    ld.color = srgb(color)
    if size is not None:
        if kind == "AREA":
            ld.size = size
        elif hasattr(ld, "shadow_soft_size"):
            ld.shadow_soft_size = size
    ob = bpy.data.objects.new(name, ld)
    link(ob, collection)
    ob.location = location
    ob.rotation_euler = Euler([math.radians(a) for a in rotation])
    if target is not None:
        look_at(ob, target)
    return ob


def camera(name="Camera", location=(0, -6, 2), target=None, lens=50.0,
           make_active=True, collection=None):
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    ob = bpy.data.objects.new(name, cd)
    link(ob, collection)
    ob.location = location
    if target is not None:
        look_at(ob, target)
    if make_active:
        bpy.context.scene.camera = ob
    return ob


# ---------------------------------------------------------------- scene ops
def update():
    """Flush Blender's dependency graph so matrix_world/bounding boxes reflect objects you just created or moved.

    Blender only refreshes world matrices on redraw; inside a script they are stale (zeros) until this runs.
    h.parent / h.bbox call it for you.
    """
    bpy.context.view_layer.update()


def clear_scene(purge=True):
    """Delete every object in the current scene (and orphaned data). Returns the count."""
    n = 0
    for o in list(bpy.context.scene.objects):
        bpy.data.objects.remove(o, do_unlink=True)
        n += 1
    if purge:
        for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.cameras, bpy.data.lights,
                     bpy.data.curves, bpy.data.armatures, bpy.data.actions):
            for b in list(coll):
                if b.users == 0:
                    coll.remove(b)
    return n


def bbox(objects=None):
    """World-space bounding box of objects (default: all visible mesh/curve objects).

    Returns (min, max, center, radius) as Vectors/float, or None if empty.
    """
    update()
    objs = objects or [o for o in bpy.context.scene.objects
                       if o.type in {"MESH", "CURVE", "SURFACE", "META", "FONT"} and not o.hide_viewport]
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    if not pts:
        return None
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return mn, mx, (mn + mx) / 2, (mx - mn).length / 2


# --------------------------------------------------------- version shims
def available_engines():
    """Render-engine ids registered in this Blender (varies: Cycles can be disabled, headless builds lack some)."""
    return [i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]


def engine_id(kind, fallback=False):
    """Valid render-engine id for 'EEVEE' | 'CYCLES' | 'WORKBENCH' on this Blender.

    With fallback=True a missing engine degrades to EEVEE (then to whatever exists) instead of raising.
    """
    items = available_engines()
    key = kind.upper()
    for i in items:
        if key in i:
            return i
    if fallback:
        for i in items:
            if "EEVEE" in i:
                return i
        if items:
            return items[0]
    raise ValueError(f"no {kind} engine in {items}")


def set_engine(kind, scene=None, fallback=False):
    scene = scene or bpy.context.scene
    scene.render.engine = engine_id(kind, fallback)
    return scene.render.engine


def fcurves(x):
    """All F-curves of an Action or of an ID's active action (4.x and 5.x layered actions)."""
    ad = getattr(x, "animation_data", None)
    action = x if isinstance(x, bpy.types.Action) else (ad.action if ad else None)
    if action is None:
        return []
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    slot = getattr(ad, "action_slot", None) if ad else None
    out = []
    for layer in action.layers:
        for strip in layer.strips:
            if slot is not None:
                cb = strip.channelbag(slot)
                if cb:
                    out.extend(cb.fcurves)
            else:
                for cb in strip.channelbags:
                    out.extend(cb.fcurves)
    return out


def stats():
    """Quick scene statistics."""
    sc = bpy.context.scene
    meshes = [o for o in sc.objects if o.type == "MESH"]
    return {"objects": len(sc.objects), "meshes": len(meshes),
            "faces": sum(len(o.data.polygons) for o in meshes),
            "materials": len(bpy.data.materials), "lights": sum(o.type == "LIGHT" for o in sc.objects)}
