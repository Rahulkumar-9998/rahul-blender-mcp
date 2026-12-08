"""Import / export / append, with engine presets (UE5, Unity, web) and honest reporting of what was applied."""
import os

import bpy

from .. import helpers as h
from ..cmdutil import get_collection, get_objs
from ..core.registry import CommandError, command

# format -> (export operator, import operator, extension)
FORMATS = {
    "fbx": ("export_scene.fbx", "import_scene.fbx", ".fbx"),
    "glb": ("export_scene.gltf", "import_scene.gltf", ".glb"),
    "gltf": ("export_scene.gltf", "import_scene.gltf", ".gltf"),
    "obj": ("wm.obj_export", "wm.obj_import", ".obj"),
    "usd": ("wm.usd_export", "wm.usd_import", ".usd"),
    "usdc": ("wm.usd_export", "wm.usd_import", ".usdc"),
    "usda": ("wm.usd_export", "wm.usd_import", ".usda"),
    "stl": ("wm.stl_export", "wm.stl_import", ".stl"),
    "ply": ("wm.ply_export", "wm.ply_import", ".ply"),
}

# Presets are *intent*; keys the installed exporter does not know are dropped and reported, never silently lost.
PRESETS = {
    ("fbx", "ue5"): {"apply_scale_options": "FBX_SCALE_ALL", "use_mesh_modifiers": True, "mesh_smooth_type": "FACE",
                     "use_tspace": True, "add_leaf_bones": False, "bake_anim": True, "bake_anim_use_all_actions": False,
                     "bake_anim_use_nla_strips": False, "bake_anim_simplify_factor": 0.0,
                     "object_types": {"ARMATURE", "MESH", "EMPTY"}, "axis_forward": "-Z", "axis_up": "Y",
                     "path_mode": "COPY", "embed_textures": False},
    ("fbx", "unity"): {"apply_scale_options": "FBX_SCALE_ALL", "use_mesh_modifiers": True, "mesh_smooth_type": "FACE",
                       "add_leaf_bones": False, "bake_space_transform": True, "object_types": {"ARMATURE", "MESH", "EMPTY"},
                       "path_mode": "COPY", "embed_textures": False},
    ("glb", "web"): {"export_apply": True, "export_image_format": "WEBP" if False else "AUTO", "export_cameras": False,
                     "export_lights": False, "export_yup": True},
    ("gltf", "web"): {"export_apply": True, "export_cameras": False, "export_lights": False, "export_yup": True},
    ("obj", "ue5"): {"apply_modifiers": True, "export_materials": True, "forward_axis": "NEGATIVE_Z", "up_axis": "Y"},
}


def _fmt(path, fmt):
    f = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    if f not in FORMATS:
        raise CommandError("BadFormat", f"unknown or missing format {f!r}", valid=sorted(FORMATS))
    return f


def _op(dotted):
    mod, name = dotted.split(".")
    return getattr(getattr(bpy.ops, mod), name)


def _accepted(op):
    return {p.identifier for p in op.get_rna_type().properties}


def _filter(op, kwargs):
    ok = _accepted(op)
    use = {k: v for k, v in kwargs.items() if k in ok}
    return use, sorted(set(kwargs) - set(use))


class _selection:
    """Make exactly `objs` selected for exporters that read the selection; restore afterwards."""

    def __init__(self, objs):
        self.objs = objs

    def __enter__(self):
        h.update()
        vl = bpy.context.view_layer
        self.prev_sel = [o.name for o in vl.objects if o.select_get()]
        self.prev_active = vl.objects.active.name if vl.objects.active else None
        for o in vl.objects:
            o.select_set(False)
        for o in self.objs:
            o.select_set(True)
        if self.objs:
            vl.objects.active = self.objs[0]
        return self

    def __exit__(self, *a):
        vl = bpy.context.view_layer
        for o in vl.objects:
            o.select_set(o.name in self.prev_sel)
        if self.prev_active and self.prev_active in bpy.data.objects:
            vl.objects.active = bpy.data.objects[self.prev_active]


def _with_children(objs):
    out, seen = [], set()
    stack = list(objs)
    while stack:
        o = stack.pop(0)
        if o.name in seen:
            continue
        seen.add(o.name)
        out.append(o)
        stack.extend(o.children)
    return out


@command("export_scene")
def export_scene(params):
    """Export to fbx | glb | gltf | obj | usd | stl | ply. `objects` limits the export (children included);
    default is every visible object. `preset`: ue5 | unity | web. `settings` passes raw exporter options; anything the
    installed Blender does not support is reported in `dropped_settings` instead of failing."""
    path = params.get("path")
    if not path:
        raise CommandError("BadParams", "`path` is required")
    path = os.path.abspath(bpy.path.abspath(path))
    f = _fmt(path, params.get("format"))
    exp, _, ext = FORMATS[f]
    if not os.path.splitext(path)[1]:
        path += ext
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and not params.get("overwrite", True):
        raise CommandError("FileExists", f"{path} exists and overwrite=false")
    op = _op(exp)
    if params.get("objects"):
        objs = _with_children(get_objs(params["objects"]))
    else:
        objs = [o for o in bpy.context.scene.objects if not o.hide_viewport and not o.hide_get()]
    if not objs:
        raise CommandError("NothingToExport", "no objects to export")
    preset = params.get("preset")
    base = dict(PRESETS.get((f, str(preset).lower()), {})) if preset else {}
    if preset and not base:
        raise CommandError("BadPreset", f"no {preset!r} preset for {f}",
                           valid=sorted({p for (ff, p) in PRESETS if ff == f}) or "none for this format")
    kwargs = {**base, **(params.get("settings") or {})}
    kwargs["filepath"] = path
    acc = _accepted(op)
    for sel_key in ("use_selection", "export_selected_objects", "selected_objects_only"):
        if sel_key in acc:
            kwargs[sel_key] = True
    if f == "glb":
        kwargs["export_format"] = "GLB"
    if f == "gltf":
        kwargs["export_format"] = "GLTF_SEPARATE"
    if "apply_modifiers" in params and f in ("obj", "stl", "ply", "usd"):
        kwargs[next((k for k in ("apply_modifiers", "export_modifiers") if k in acc), "apply_modifiers")] = bool(params["apply_modifiers"])
    use, dropped = _filter(op, kwargs)
    with _selection(objs):
        from ..cmdutil import operator_context
        with operator_context(objs[0], objs):
            res = op(**use)
    if "FINISHED" not in res or not os.path.exists(path):
        raise CommandError("ExportFailed", f"{exp} returned {sorted(res)} and no file was written", used=sorted(use))
    return {"path": path, "format": f, "preset": preset, "bytes": os.path.getsize(path), "objects": [o.name for o in objs][:80],
            "object_count": len(objs), "dropped_settings": dropped,
            "applied_settings": {k: (sorted(v) if isinstance(v, set) else v) for k, v in use.items() if k != "filepath"}}


@command("import_file")
def import_file(params):
    """Import a model file. New objects are reported and can be moved into `collection`."""
    path = params.get("path")
    if not path:
        raise CommandError("BadParams", "`path` is required")
    path = os.path.abspath(bpy.path.abspath(path))
    if not os.path.exists(path):
        raise CommandError("FileNotFound", f"{path} does not exist")
    f = _fmt(path, params.get("format"))
    op = _op(FORMATS[f][1])
    before = set(o.name for o in bpy.data.objects)
    use, dropped = _filter(op, {**(params.get("settings") or {}), "filepath": path})
    try:
        res = op(**use)
    except RuntimeError as e:
        raise CommandError("ImportFailed", str(e).strip().splitlines()[-1] if str(e).strip() else "importer failed")
    new = [o for o in bpy.data.objects if o.name not in before]
    if "FINISHED" not in res or not new:
        raise CommandError("ImportFailed", f"importer returned {sorted(res)} and created no objects")
    if params.get("collection"):
        c = get_collection(params["collection"], create=True)
        for o in new:
            h.link(o, c)
    h.update()
    meshes = [o for o in new if o.type == "MESH"]
    return {"path": path, "format": f, "objects": [o.name for o in new][:100], "object_count": len(new),
            "meshes": len(meshes), "triangles": sum(sum(max(1, len(p.vertices) - 2) for p in o.data.polygons) for o in meshes),
            "dropped_settings": dropped}


_KINDS = {"objects": "objects", "materials": "materials", "collections": "collections", "meshes": "meshes",
          "node_groups": "node_groups", "actions": "actions", "images": "images", "worlds": "worlds", "armatures": "armatures",
          "cameras": "cameras", "lights": "lights", "curves": "curves"}


def _blend_path(path):
    if not path:
        raise CommandError("BadParams", "`path` is required")
    p = os.path.abspath(bpy.path.abspath(path))
    if not os.path.exists(p):
        raise CommandError("FileNotFound", f"{p} does not exist")
    return p


@command("blend_inspect")
def blend_inspect(params):
    """List what another .blend contains without loading any of it."""
    p = _blend_path(params.get("path"))
    out = {}
    with bpy.data.libraries.load(p, link=True) as (src, _dst):
        for k in _KINDS:
            names = list(getattr(src, k, []) or [])
            if names:
                out[k] = names[: int(params.get("limit", 200))] if params.get("names", True) else len(names)
    return {"path": p, "contents": out}


@command("blend_append")
def blend_append(params):
    """Append (copy) or link datablocks from another .blend. kind: objects | materials | collections | node_groups | ..."""
    p = _blend_path(params.get("path"))
    kind = params.get("kind", "objects")
    if kind not in _KINDS:
        raise CommandError("BadKind", f"unknown kind {kind!r}", valid=sorted(_KINDS))
    names = params.get("names")
    if isinstance(names, str):
        names = [names]
    link = bool(params.get("link", False))
    with bpy.data.libraries.load(p, link=link) as (src, dst):
        avail = list(getattr(src, kind))
        if not names or names == ["*"]:
            names = avail
        missing = [n for n in names if n not in avail]
        if missing:
            import difflib
            raise CommandError("NotInFile", f"{missing} not found in {os.path.basename(p)}", available=avail[:100],
                               suggestions=difflib.get_close_matches(missing[0], avail, n=4))
        setattr(dst, kind, names)
    got = [x for x in getattr(dst, kind) if x is not None]
    placed = []
    target = get_collection(params["collection"], create=True) if params.get("collection") else bpy.context.scene.collection
    for item in got:
        if kind == "objects":
            if item.name not in target.objects:
                target.objects.link(item)
            placed.append(item.name)
        elif kind == "collections":
            if item.name not in target.children:
                target.children.link(item)
            placed.append(item.name)
        else:
            placed.append(item.name)
    h.update()
    return {"kind": kind, "appended": placed, "linked": link}
