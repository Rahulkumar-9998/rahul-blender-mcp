"""Typed tools for building a scene: objects, collections, materials, node graphs, modifiers."""
from typing import Any, Literal

from .app import DESTRUCTIVE, READ, WRITE, ToolError, _clean, call, dumps, mcp

Vec3 = list[float]


# ------------------------------------------------------------------ objects
@mcp.tool(annotations=WRITE)
async def blender_object_create(kind: Literal["cube", "plane", "uv_sphere", "ico_sphere", "cylinder", "cone", "torus", "circle", "grid",
                                              "monkey", "empty", "light", "camera", "text", "curve"],
                                name: str | None = None, location: Vec3 | None = None, rotation: Vec3 | None = None,
                                scale: Vec3 | None = None, size: float | Vec3 | None = None,
                                material: str | dict | None = None, collection: str | None = None,
                                parent: str | None = None, options: dict[str, Any] | None = None) -> str:
    """Create one object. `size` is the bounding size in metres (a number, or [x,y,z]); rotation is in DEGREES.
    `material` is an existing material name or {name,color,rough,metal,emit}. `collection` is created if missing.
    `options` carries kind-specific extras: radius, depth, segments, rings, subdivisions, major_radius, minor_radius,
    fill (circle); text, font_size, extrude (text); points [[x,y,z],...], bevel_depth, curve_type POLY|BEZIER|NURBS,
    closed (curve); light_type POINT|SUN|SPOT|AREA, energy, color, light_size (light); lens (camera);
    display, display_size (empty). Parameters that do not apply are reported in `ignored_params`, never silently dropped."""
    return dumps(await call("object_create", {**_clean({"kind": kind, "name": name, "location": location, "rotation": rotation,
                                                         "scale": scale, "size": size, "material": material,
                                                         "collection": collection, "parent": parent}), **(options or {})}))


@mcp.tool(annotations=WRITE)
async def blender_object_transform(names: list[str], location: Vec3 | None = None, rotation: Vec3 | None = None,
                                   scale: Vec3 | None = None, offset: Vec3 | None = None, rotate: Vec3 | None = None,
                                   scale_by: Vec3 | None = None) -> str:
    """Move/rotate/scale objects. Absolute: location, rotation (degrees), scale. Relative: offset, rotate (degrees),
    scale_by (multiplier). Misspelled names come back with close matches."""
    return dumps(await call("object_transform", _clean({"names": names, "location": location, "rotation": rotation, "scale": scale,
                                                        "offset": offset, "rotate": rotate, "scale_by": scale_by})))


@mcp.tool(annotations=DESTRUCTIVE)
async def blender_object_edit(action: Literal["delete", "duplicate", "parent", "origin", "apply_transform", "join", "visibility",
                                              "select", "shade"],
                              names: list[str], options: dict[str, Any] | None = None) -> str:
    """Structural edits on objects. `options` per action:
    delete: children (bool), purge_data (bool, default true), checkpoint (bool; 5+ objects always checkpoint first).
    duplicate: count, linked (share mesh data), offset [x,y,z] per copy, new_name.
    parent: parent (object name; omit it to UNPARENT), keep_transform (default true).
    origin: mode (CENTER_BOUNDS|CENTER_MASS|BASE|CURSOR|POINT), point [x,y,z] when mode=POINT.
    apply_transform: bakes scale/rotation/location into the mesh.
    join: target (object that receives the others).
    visibility: hide_viewport, hide_render, hide, isolate (bool), display_type (BOUNDS|WIRE|SOLID|TEXTURED).
    select: mode (SET|ADD|REMOVE|NONE), active (object name).
    shade: smooth (bool), angle (degrees, for auto-smooth by angle)."""
    cmd = {"delete": "object_delete", "duplicate": "object_duplicate", "parent": "object_parent", "origin": "object_origin",
           "apply_transform": "object_apply_transform", "join": "object_join", "visibility": "object_visibility",
           "select": "object_select", "shade": "shade"}[action]
    p = {"names": names, **(options or {})}
    if action == "parent":                                  # names = the children; no options.parent = unparent
        p = {"children": names, **{k: v for k, v in p.items() if k != "names"}}
    return dumps(await call(cmd, p))


@mcp.tool(annotations=READ)
async def blender_find_objects(type: str | None = None, name_contains: str | None = None, name_regex: str | None = None,
                               collection: str | None = None, material: str | None = None, has_modifier: str | None = None,
                               parent: str | None = None, min_faces: int | None = None, visible_only: bool = False,
                               limit: int = 100) -> str:
    """Query objects by type, name, collection, material, modifier, parent or face count. Cheaper than scene_tree on big scenes."""
    return dumps(await call("find_objects", _clean({"type": type, "name_contains": name_contains, "name_regex": name_regex,
                                                    "collection": collection, "material": material, "has_modifier": has_modifier,
                                                    "parent": parent, "min_faces": min_faces, "visible_only": visible_only,
                                                    "limit": limit})))


@mcp.tool(annotations=WRITE)
async def blender_collection(action: Literal["create", "delete", "move_objects", "link_objects", "hide", "show", "exclude", "include",
                                             "list"], name: str | None = None,
                             objects: list[str] | None = None, parent: str | None = None, keep_objects: bool = True) -> str:
    """Manage collections. create(name, parent?), delete(name, keep_objects=true moves contents to the parent),
    move_objects(name, objects) moves objects into it, link_objects(name, objects) also keeps their other collections,
    hide/show (viewport) and exclude/include (view layer) a collection by name, list shows the tree."""
    return dumps(await call("collection_op", _clean({"action": action, "name": name, "objects": objects, "parent": parent,
                                                     "keep_objects": keep_objects})))


@mcp.tool(annotations=WRITE)
async def blender_batch_rename(names: list[str], find: str | None = None, replace: str | None = None, prefix: str | None = None,
                               suffix: str | None = None, pattern: str | None = None, regex: bool = False,
                               rename_data: bool = False, dry_run: bool = True) -> str:
    """Rename many objects at once. Either find/replace (regex=true for patterns), prefix/suffix, or pattern
    like 'Wall_{n:02d}'. dry_run=true (default) shows the plan without changing anything; collisions are reported."""
    return dumps(await call("batch_rename", _clean({"names": names, "find": find, "replace": replace, "prefix": prefix,
                                                    "suffix": suffix, "pattern": pattern, "regex": regex,
                                                    "rename_data": rename_data, "dry_run": dry_run})))


@mcp.tool(annotations=WRITE)
async def blender_properties(action: Literal["get", "set"], target: str, values: dict[str, Any] | None = None,
                             filter: str | None = None, writable_only: bool = False, strict: bool = False, limit: int = 120) -> str:
    """Read or write any RNA property by path, with validation (enum values are listed on a wrong guess, colours accept '#rrggbb').
    target examples: 'objects["Cube"]', 'objects["Sun"].data', 'scene.render', 'materials["Wood"]', 'worlds["World"]'.
    set: values {'location': [0,0,1], 'data.energy': 500}. strict=true fails everything if any key is invalid."""
    if action == "get":
        return dumps(await call("props_get", _clean({"target": target, "filter": filter, "writable_only": writable_only,
                                                     "limit": limit})))
    if not values:
        raise ToolError("set needs `values`")
    return dumps(await call("props_set", {"target": target, "values": values, "strict": strict}))


# ------------------------------------------------------------------ materials
@mcp.tool(annotations=WRITE)
async def blender_material_create(name: str, color: str | list[float] | None = None, rough: float | None = None,
                                  metal: float | None = None, emit: str | list[float] | None = None,
                                  emit_strength: float | None = None, alpha: float | None = None,
                                  transmission: float | None = None, ior: float | None = None,
                                  textures: dict[str, str] | None = None, uv_scale: float | None = None,
                                  blend: str | None = None) -> str:
    """Create (or update) a Principled PBR material. color '#rrggbb' (sRGB). `textures` maps slots to image paths:
    base_color|albedo, roughness, metallic, normal, ao, height|bump, emission, opacity - data maps are set to Non-Color,
    normal maps get a Normal Map node, AO is multiplied into the colour. blend: OPAQUE|CLIP|BLEND|HASHED."""
    return dumps(await call("material_create", _clean({"name": name, "color": color, "rough": rough, "metal": metal, "emit": emit,
                                                       "emit_strength": emit_strength, "alpha": alpha, "transmission": transmission,
                                                       "ior": ior, "textures": textures, "uv_scale": uv_scale, "blend": blend})))


@mcp.tool(annotations=WRITE)
async def blender_material(action: Literal["preset", "edit", "assign", "list", "cleanup", "delete"], name: str | None = None,
                           options: dict[str, Any] | None = None) -> str:
    """Material operations. `options` per action:
    preset (name=new material name): preset = wood|brick|concrete|metal|glass|plastic|emissive|fabric|wall_paint|planks|leaf|rubber|ground,
      color, scale, strength  (procedural, no image files needed).
    edit (name): settings {'Base Color': '#aa3322', 'Roughness': 0.4, ...} by Principled socket name, or values {...}.
    assign: objects [names], material (name), mode replace|append|slot, slot (index).
    list: no options.  cleanup: merge_duplicates (merges Wood.001 into Wood), remove_unused.  delete (name)."""
    cmd = {"preset": "material_preset", "edit": "material_edit", "assign": "material_assign", "list": "material_list",
           "cleanup": "material_cleanup", "delete": "material_delete"}[action]
    p = dict(options or {})
    if name is not None:
        p["name"] = name
    if action == "assign" and "names" not in p and "objects" in p:
        p["names"] = p["objects"]
    return dumps(await call(cmd, p))


# ------------------------------------------------------------------ node graphs
@mcp.tool(annotations=WRITE)
async def blender_node_tree(action: Literal["get", "edit", "create", "types"], target: dict[str, str] | None = None,
                            options: dict[str, Any] | None = None) -> str:
    """Inspect and edit shader / world / compositor / geometry node graphs.
    target: {'material': 'Wood'} | {'world': 'World'} | {'node_group': 'MyGroup'} | {'compositor': 'scene'}.
    get: full (bool), limit.   types: tree (SHADER|GEOMETRY|COMPOSITOR|WORLD), query (substring).
    edit: nodes [{name, type, location, inputs:{socket: value}, props:{...}}], links [{from:'Noise.Fac', to:'Principled.Roughness'}],
          set {'Node.Socket': value}, remove [names], clear (bool). Socket names are checked against this Blender version and
          wrong ones list the valid sockets; a failed edit leaves nothing half-added.
    create (geometry node group): name, inputs [{name, type}], outputs [...], passthrough (bool).
    Use blender_node_sockets(node_type) to see real socket names first."""
    cmd = {"get": "node_tree_get", "edit": "node_tree_edit", "create": "node_tree_create", "types": "node_types"}[action]
    p = dict(options or {})
    if target:
        p["target"] = target
    return dumps(await call(cmd, p))


@mcp.tool(annotations=WRITE)
async def blender_geonodes_assign(object: str, group: str, inputs: dict[str, Any] | None = None,
                                  modifier: str | None = None) -> str:
    """Attach a geometry node group to an object as a modifier and set its inputs by name. Returns the inputs the
    modifier actually has, so a typo is visible immediately."""
    return dumps(await call("geonodes_assign", _clean({"object": object, "group": group, "inputs": inputs, "modifier": modifier})))


# ------------------------------------------------------------------ modifiers
@mcp.tool(annotations=WRITE)
async def blender_modifier(action: Literal["add", "list", "edit", "remove", "apply", "move"], object: str | None = None,
                           name: str | None = None, type: str | None = None, settings: dict[str, Any] | None = None,
                           index: int | None = None, all: bool = False, objects: list[str] | None = None,
                           detail: bool = False) -> str:
    """Modifier stack operations.
    add(object, type, name?, settings?): type accepts friendly names (bevel, subsurf/subdivision, array, mirror, solidify,
      decimate, weld, boolean, wireframe, displace, shrinkwrap, simple_deform, triangulate, remesh, screw, ...) or Blender ids.
      Settings are validated and the add is all-or-nothing, e.g. {'width': 0.02, 'segments': 3}.
    list(object, detail?), edit(object, name, settings), remove(object, name | all=true),
    apply(object|objects, name | all=true) bakes into the mesh, move(object, name, index)."""
    if action == "apply":
        return dumps(await call("modifier_apply", _clean({"object": object, "objects": objects, "name": name, "all": all or None})))
    cmd = {"add": "modifier_add", "list": "modifier_list", "edit": "modifier_edit", "remove": "modifier_remove",
           "move": "modifier_move"}[action]
    return dumps(await call(cmd, _clean({"object": object, "name": name, "type": type, "settings": settings, "index": index,
                                         "all": all or None, "detail": detail or None})))
