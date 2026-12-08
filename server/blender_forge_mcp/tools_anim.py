"""Typed tools for animation, rigging, scene/render settings, world, camera, lighting and the viewport."""
from typing import Any, Literal

from .app import DESTRUCTIVE, READ, WRITE, ToolError, _clean, call, dumps, mcp

Vec3 = list[float]


# ------------------------------------------------------------------ animation
@mcp.tool(annotations=WRITE)
async def blender_animation(action: Literal["settings", "keyframe", "keyframes", "delete_keys", "interpolation", "cycles", "clear",
                                            "preset", "actions", "assign_action"],
                            object: str | None = None, options: dict[str, Any] | None = None) -> str:
    """Timeline, keyframes and procedural motion. `options` per action:
    settings: start, end, fps, current -> returns duration in seconds.
    keyframe: data_path ('location'|'rotation_euler'|'scale'|'pose.bones[\"b\"].rotation_euler'|...), frames [..],
      values [per-frame values], index (single axis), degrees (rotation values given in degrees), interpolation.
      For non-object data: target 'objects[\"Sun\"].data' + prop 'energy'.
    keyframes (list): limit_per_curve.   delete_keys: data_path?, frames?.
    interpolation: interpolation CONSTANT|LINEAR|BEZIER|SINE|QUAD|CUBIC|QUART|QUINT|EXPO|CIRC|BACK|BOUNCE|ELASTIC, easing.
    cycles: enable (true makes every curve loop forever).   clear: removes all animation from the object.
    preset: kind sway|spin|bob|pulse, length (frames), step, amplitude, axis, start; for sway on an armature add
      bones [base->tip], growth, lag (amplitude grows and phase lags up the chain: wind on a tree or tail). Loops seamlessly.
    actions: list actions.   assign_action: action (name)."""
    o = dict(options or {})
    if action == "settings":
        return dumps(await call("anim_settings", o))
    if action == "actions":
        return dumps(await call("action_list"))
    if not object:
        raise ToolError(f"action={action!r} needs `object`")
    cmd = {"keyframe": "keyframe_insert", "keyframes": "keyframes_list", "delete_keys": "keyframe_delete",
           "interpolation": "anim_interpolation", "cycles": "anim_cycles", "clear": "anim_clear", "preset": "anim_preset",
           "assign_action": "action_assign"}[action]
    return dumps(await call(cmd, {"object": object, **o}))


# ------------------------------------------------------------------ rigging
@mcp.tool(annotations=WRITE)
async def blender_armature_create(name: str, bones: list[dict[str, Any]], location: Vec3 | None = None,
                                  display: str | None = None, collection: str | None = None) -> str:
    """Build an armature from a bone list: [{name, head:[x,y,z], tail:[x,y,z], parent?, connect?, roll?, deform?}].
    Coordinates are relative to the armature object. Parent order does not matter. Zero-length bones, unknown parents and
    duplicate names are rejected before anything is created. Then use blender_rig(action='bind')."""
    return dumps(await call("armature_create", _clean({"name": name, "bones": bones, "location": location, "display": display,
                                                       "collection": collection})))


@mcp.tool(annotations=WRITE)
async def blender_rig(action: Literal["bind", "pose", "reset_pose", "info", "constraint_add", "constraint_remove"],
                      armature: str | None = None, options: dict[str, Any] | None = None) -> str:
    """Skinning, posing and constraints. `options` per action:
    bind: meshes [names], method auto (automatic weights) | envelope | empty | rigid (+ bone). Warns when auto weights fail.
    pose: poses {bone: {rotation:[deg], location:[..], scale:[..]}}, frame (also keys it). Rotation is in the bone's LOCAL
      axes: local Y runs along the bone, so rotate about X or Z to bend and Y to twist.
    reset_pose: bones? (default all).   info: bones, parents, lengths, constraints, skinned meshes.
    constraint_add: object (name; an armature + bone for a bone constraint), bone?, type (TRACK_TO|COPY_ROTATION|COPY_LOCATION|
      LIMIT_ROTATION|IK|CHILD_OF|DAMPED_TRACK|FOLLOW_PATH|...), target, subtarget, settings {...}.
    constraint_remove: object, bone?, name | all=true."""
    o = dict(options or {})
    if action in ("constraint_add", "constraint_remove"):
        if armature and "object" not in o:
            o["object"] = armature
        cmd = "constraint_add" if action == "constraint_add" else "constraint_remove"
        return dumps(await call(cmd, o))
    if not armature:
        raise ToolError(f"action={action!r} needs `armature`")
    cmd = {"bind": "rig_bind", "pose": "pose_set", "reset_pose": "pose_reset", "info": "rig_info"}[action]
    return dumps(await call(cmd, {"armature": armature, **o}))


# ------------------------------------------------------------------ scene & render settings
@mcp.tool(annotations=WRITE)
async def blender_scene(action: Literal["list", "new", "switch", "settings"], name: str | None = None,
                        settings: dict[str, Any] | None = None) -> str:
    """Scenes. list; new(name) switches to it; switch(name); settings {'unit_system': 'METRIC', 'unit_scale': 1.0,
    'length_unit': 'METERS'} (set the unit scale before modelling for UE5/Unity)."""
    if action == "list":
        return dumps(await call("scene_list"))
    if action == "settings":
        return dumps(await call("scene_settings", {"settings": settings or {}}))
    if not name:
        raise ToolError(f"action={action!r} needs `name`")
    return dumps(await call("scene_new" if action == "new" else "scene_switch", {"name": name}))


@mcp.tool(annotations=WRITE)
async def blender_render_settings(action: Literal["get", "set"] = "get", engine: str | None = None, width: int | None = None,
                                  height: int | None = None, percentage: int | None = None, samples: int | None = None,
                                  denoise: bool | None = None, film_transparent: bool | None = None,
                                  format: str | None = None, color_mode: str | None = None, color_depth: str | None = None,
                                  path: str | None = None, view_transform: str | None = None, look: str | None = None,
                                  exposure: float | None = None, gamma: float | None = None,
                                  settings: dict[str, Any] | None = None, include_choices: bool = False) -> str:
    """Read or change render settings. engine EEVEE|CYCLES|WORKBENCH (only engines present in this Blender are accepted),
    samples applies to the active engine, format PNG|JPEG|OPEN_EXR|TIFF|BMP|WEBP. view_transform / look values depend on
    the colour-management config: a wrong value returns the real list. `settings` accepts raw RNA paths such as
    {'eevee.use_gtao': true}. include_choices=true on get lists the valid enums."""
    if action == "get":
        return dumps(await call("render_settings_get", {"enums": include_choices}))
    return dumps(await call("render_settings_set", _clean({
        "engine": engine, "width": width, "height": height, "percentage": percentage, "samples": samples, "denoise": denoise,
        "film_transparent": film_transparent, "format": format, "color_mode": color_mode, "color_depth": color_depth,
        "path": path, "view_transform": view_transform, "look": look, "exposure": exposure, "gamma": gamma,
        "settings": settings})))


@mcp.tool(annotations=WRITE)
async def blender_world(mode: Literal["color", "sky", "hdri", "gradient"] = "color", color: str | None = None,
                        strength: float = 1.0, path: str | None = None, rotation: float | None = None,
                        sun_elevation: float | None = None, sun_rotation: float | None = None, top: str | None = None,
                        bottom: str | None = None) -> str:
    """Set the world (background and ambient light). color: flat colour '#rrggbb' + strength. sky: physical sky with
    sun_elevation/sun_rotation in degrees. hdri: image `path` + rotation (degrees). gradient: top and bottom colours.
    Without any light or world, renders are black."""
    return dumps(await call("world_set", _clean({"mode": mode, "color": color, "strength": strength, "path": path,
                                                 "rotation": rotation, "sun_elevation": sun_elevation,
                                                 "sun_rotation": sun_rotation, "top": top, "bottom": bottom})))


@mcp.tool(annotations=WRITE)
async def blender_camera(action: Literal["set", "frame"] = "set", camera: str | None = None, location: Vec3 | None = None,
                         look_at: Vec3 | None = None, rotation: Vec3 | None = None, lens: float | None = None,
                         fov: float | None = None, sensor: float | None = None, clip_start: float | None = None,
                         clip_end: float | None = None, type: Literal["PERSP", "ORTHO", "PANO"] | None = None,
                         ortho_scale: float | None = None, dof: dict[str, Any] | None = None,
                         objects: list[str] | None = None, direction: Vec3 | None = None, margin: float | None = None,
                         make_active: bool = True) -> str:
    """Camera control. set: place/aim (location, look_at point or rotation in degrees), lens (mm) or fov (degrees), clip,
    ORTHO + ortho_scale, dof {distance|focus_object, fstop}. frame: position the camera so `objects` (default every mesh)
    fill the view from `direction` (e.g. [1,-1,0.6] for a 3/4 view) with `margin`; uses the narrower axis so portrait and
    landscape both fit. Create the camera first with blender_object_create(kind='camera')."""
    if action == "frame":
        return dumps(await call("camera_frame", _clean({"camera": camera, "objects": objects, "direction": direction,
                                                        "margin": margin})))
    return dumps(await call("camera_set", _clean({"camera": camera, "location": location, "look_at": look_at,
                                                  "rotation": rotation, "lens": lens, "fov": fov, "sensor": sensor,
                                                  "clip_start": clip_start, "clip_end": clip_end, "type": type,
                                                  "ortho_scale": ortho_scale, "dof": dof, "make_active": make_active})))


@mcp.tool(annotations=WRITE)
async def blender_light_rig(preset: Literal["three_point", "studio", "sun_sky", "softbox"] = "three_point",
                            target: Vec3 | None = None, scale: float | None = None, intensity: float = 1.0,
                            sky_strength: float | None = None, prefix: str = "Rig") -> str:
    """One-call lighting around the scene (or `target`): three_point (key/fill/rim), studio (4 area lights), softbox
    (one big soft light), sun_sky (sun + physical sky). Sized from the scene bounds; `intensity` multiplies power.
    Re-running with the same prefix replaces the previous rig instead of stacking lights."""
    return dumps(await call("light_rig", _clean({"preset": preset, "target": target, "scale": scale, "intensity": intensity,
                                                 "sky_strength": sky_strength, "prefix": prefix})))


@mcp.tool(annotations=WRITE)
async def blender_viewport(shading: Literal["WIREFRAME", "SOLID", "MATERIAL", "RENDERED"] | None = None,
                           view: Literal["FRONT", "BACK", "LEFT", "RIGHT", "TOP", "BOTTOM", "CAMERA", "PERSP"] | None = None,
                           frame: Literal["all", "selected"] | None = None, overlays: bool | None = None,
                           xray: bool | None = None) -> str:
    """Drive the user's live 3D Viewport: shading mode, standard views, frame all/selected, overlays, x-ray. Pair with
    blender_viewport_capture to see the result."""
    return dumps(await call("view3d_set", _clean({"shading": shading, "view": view, "frame": frame, "overlays": overlays,
                                                  "xray": xray})))
