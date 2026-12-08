"""Scene, render settings, world, camera, lights, and viewport control."""
import math

import bpy
from mathutils import Vector

from .. import helpers as h
from ..cmdutil import get_collection, get_obj, get_objs, lookup, set_props, to_plain, vec, world_bbox
from ..core.registry import CommandError, command
from ..util import find_ui, ui_override


# ---------------------------------------------------------------- scenes
@command("scene_list")
def scene_list(params):
    return {"current": bpy.context.scene.name,
            "scenes": [{"name": s.name, "objects": len(s.objects), "camera": s.camera.name if s.camera else None,
                        "engine": s.render.engine} for s in bpy.data.scenes]}


@command("scene_new")
def scene_new(params):
    name = params.get("name") or "Scene"
    sc = bpy.data.scenes.new(name)
    if params.get("switch", True):
        _switch(sc)
    return {"scene": sc.name, "current": bpy.context.scene.name}


def _switch(sc):
    wins = list(bpy.context.window_manager.windows)
    if not wins:
        raise CommandError("NoWindow", "cannot switch scenes without a window (headless Blender has none); "
                           "the scene was created but the current scene is unchanged")
    wins[0].scene = sc


@command("scene_switch")
def scene_switch(params):
    sc = lookup(bpy.data.scenes, params.get("name"), "Scene")
    _switch(sc)
    return {"current": bpy.context.scene.name}


@command("scene_settings")
def scene_settings(params):
    """Unit system/scale, gravity, frame rate, name. Frame range lives in anim_settings."""
    sc = bpy.context.scene
    s = params.get("settings") or {k: v for k, v in params.items() if k in ("unit_system", "unit_scale", "length_unit", "name")}
    flat = {}
    for k, v in s.items():
        flat[{"unit_system": "unit_settings.system", "unit_scale": "unit_settings.scale_length",
              "length_unit": "unit_settings.length_unit"}.get(k, k)] = v
    res = set_props(sc, flat)
    return {"scene": sc.name, **res, "units": {"system": sc.unit_settings.system, "scale": sc.unit_settings.scale_length,
                                                "length": sc.unit_settings.length_unit}}


# ---------------------------------------------------------------- render
@command("render_settings_get")
def render_settings_get(params):
    sc = bpy.context.scene
    r = sc.render
    out = {"engine": r.engine, "available_engines": h.available_engines(),
           "resolution": [r.resolution_x, r.resolution_y], "resolution_percentage": r.resolution_percentage,
           "fps": r.fps, "frame_range": [sc.frame_start, sc.frame_end], "film_transparent": r.film_transparent,
           "output": {"format": r.image_settings.file_format, "color_mode": r.image_settings.color_mode,
                      "color_depth": r.image_settings.color_depth, "path": r.filepath},
           "color_management": {"view_transform": sc.view_settings.view_transform, "look": sc.view_settings.look,
                                "exposure": sc.view_settings.exposure, "gamma": sc.view_settings.gamma,
                                "display_device": sc.display_settings.display_device},
           "camera": sc.camera.name if sc.camera else None}
    if "CYCLES" in r.engine.upper() and hasattr(sc, "cycles"):
        out["cycles"] = {"samples": sc.cycles.samples, "denoise": sc.cycles.use_denoising, "device": sc.cycles.device}
    if "EEVEE" in r.engine.upper() and hasattr(sc, "eevee"):
        out["eevee"] = {k: to_plain(getattr(sc.eevee, k)) for k in ("taa_render_samples", "taa_samples") if hasattr(sc.eevee, k)}
    if params.get("enums"):
        from ..cmdutil import _enum_items
        vs = sc.view_settings
        out["valid"] = {"view_transform": _enum_items(vs.bl_rna.properties["view_transform"], vs),
                        "look": _enum_items(vs.bl_rna.properties["look"], vs),
                        "file_format": [e.identifier for e in r.image_settings.bl_rna.properties["file_format"].enum_items]}
    return out


@command("render_settings_set")
def render_settings_set(params):
    """Friendly keys: engine, width, height, percentage, samples, film_transparent, format, color_mode, color_depth, path,
    view_transform, look, exposure, gamma, denoise. Raw RNA paths also work via `settings` (e.g. 'eevee.use_gtao')."""
    sc = bpy.context.scene
    r = sc.render
    notes, flat = [], {}
    if params.get("engine"):
        want = str(params["engine"]).upper()
        eng = h.engine_id(want, fallback=False) if any(want in e for e in h.available_engines()) else None
        if eng is None:
            raise CommandError("BadEngine", f"engine {params['engine']!r} is not available in this Blender",
                               valid=h.available_engines())
        r.engine = eng
    for friendly, path in (("width", "render.resolution_x"), ("height", "render.resolution_y"),
                           ("percentage", "render.resolution_percentage"), ("film_transparent", "render.film_transparent"),
                           ("format", "render.image_settings.file_format"), ("color_mode", "render.image_settings.color_mode"),
                           ("color_depth", "render.image_settings.color_depth"), ("path", "render.filepath"),
                           ("view_transform", "view_settings.view_transform"), ("look", "view_settings.look"),
                           ("exposure", "view_settings.exposure"), ("gamma", "view_settings.gamma")):
        if params.get(friendly) is not None:
            flat[path] = params[friendly]
    if params.get("samples") is not None:
        n = int(params["samples"])
        if "CYCLES" in r.engine.upper():
            flat["cycles.samples"] = n
        elif hasattr(sc.eevee, "taa_render_samples"):
            flat["eevee.taa_render_samples"] = n
        else:
            notes.append("samples ignored: current engine has no sample setting")
    if params.get("denoise") is not None:
        if hasattr(sc, "cycles"):
            flat["cycles.use_denoising"] = bool(params["denoise"])
    flat.update(params.get("settings") or {})
    res = set_props(sc, flat)
    # `format` before `color_mode`/`color_depth`: depth is validated against the format, so a failed first pass retries
    for k in list(res["errors"]):
        if k in ("render.image_settings.color_mode", "render.image_settings.color_depth"):
            again = set_props(sc, {k: flat[k]})
            if not again["errors"]:
                res["set"].update(again["set"])
                del res["errors"][k]
    return {**res, "notes": notes, "engine": r.engine, "resolution": [r.resolution_x, r.resolution_y]}


# ---------------------------------------------------------------- world
@command("world_set")
def world_set(params):
    """Set the world background. Modes: color (+strength) | sky (Nishita/Hosek) | hdri (image path, optional rotation) |
    gradient (top/bottom)."""
    sc = bpy.context.scene
    w = sc.world or bpy.data.worlds.new("World")
    sc.world = w
    mode = str(params.get("mode", "color")).lower()
    if hasattr(w, "use_nodes") and not w.use_nodes:
        w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    strength = float(params.get("strength", 1.0))
    bg.inputs["Strength"].default_value = strength
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    if mode == "color":
        bg.inputs["Color"].default_value = (*h.srgb(params.get("color", "#404040")), 1.0)
    elif mode == "sky":
        sky = nt.nodes.new("ShaderNodeTexSky")
        for t in ("NISHITA", "HOSEK_WILKIE", "SINGLE_SCATTERING", "MULTIPLE_SCATTERING", "PREETHAM"):
            try:
                sky.sky_type = t
                break
            except TypeError:
                continue
        if params.get("sun_elevation") is not None and hasattr(sky, "sun_elevation"):
            sky.sun_elevation = math.radians(float(params["sun_elevation"]))
        if params.get("sun_rotation") is not None and hasattr(sky, "sun_rotation"):
            sky.sun_rotation = math.radians(float(params["sun_rotation"]))
        nt.links.new(sky.outputs[0], bg.inputs["Color"])
    elif mode == "hdri":
        path = params.get("path")
        if not path:
            raise CommandError("BadParams", "hdri mode needs `path`")
        import os
        if not os.path.exists(bpy.path.abspath(path)):
            raise CommandError("FileNotFound", f"HDRI not found: {path}")
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(bpy.path.abspath(path), check_existing=True)
        mp, tc = nt.nodes.new("ShaderNodeMapping"), nt.nodes.new("ShaderNodeTexCoord")
        mp.inputs["Rotation"].default_value[2] = math.radians(float(params.get("rotation", 0)))
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    elif mode == "gradient":
        tc, sep = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeSeparateXYZ")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].color = (*h.srgb(params.get("bottom", "#202830")), 1.0)
        ramp.color_ramp.elements[1].color = (*h.srgb(params.get("top", "#7fa8d8")), 1.0)
        nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
        nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"] if "Fac" in ramp.inputs else ramp.inputs[0])
        nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    else:
        raise CommandError("BadMode", f"unknown world mode {mode!r}", valid=["color", "sky", "hdri", "gradient"])
    return {"world": w.name, "mode": mode, "strength": strength}


# ---------------------------------------------------------------- camera
def _cam_obj(name):
    if name:
        return get_obj(name, {"CAMERA"})
    cam = bpy.context.scene.camera
    if cam is None:
        raise CommandError("NoCamera", "the scene has no active camera; give `camera` or create one with object_create kind=camera")
    return cam


@command("camera_set")
def camera_set(params):
    cam = _cam_obj(params.get("camera"))
    cd = cam.data
    if params.get("location") is not None:
        cam.location = vec(params["location"], 3, "location")
    if params.get("look_at") is not None:
        h.update()
        h.look_at(cam, vec(params["look_at"], 3, "look_at"))
    if params.get("rotation") is not None:
        cam.rotation_euler = [math.radians(x) for x in vec(params["rotation"], 3, "rotation")]
    flat = {}
    for k, path in (("lens", "lens"), ("fov", None), ("sensor", "sensor_width"), ("clip_start", "clip_start"),
                    ("clip_end", "clip_end"), ("ortho_scale", "ortho_scale"), ("shift_x", "shift_x"), ("shift_y", "shift_y")):
        if params.get(k) is not None and path:
            flat[path] = params[k]
    if params.get("fov") is not None:
        cd.lens_unit = "FOV"
        cd.angle = math.radians(float(params["fov"]))
    if params.get("type"):
        flat["type"] = str(params["type"]).upper()
    dof = params.get("dof")
    if dof:
        cd.dof.use_dof = True
        if dof.get("focus_object"):
            cd.dof.focus_object = get_obj(dof["focus_object"])
        if dof.get("distance") is not None:
            cd.dof.focus_distance = float(dof["distance"])
        if dof.get("fstop") is not None:
            cd.dof.aperture_fstop = float(dof["fstop"])
    res = set_props(cd, flat)
    if params.get("make_active", True) or params.get("camera") is None:
        bpy.context.scene.camera = cam
    h.update()
    return {"camera": cam.name, "location": [round(x, 3) for x in cam.location],
            "lens": round(cd.lens, 2), "fov_deg": round(math.degrees(cd.angle), 2), "type": cd.type, **res}


@command("camera_frame")
def camera_frame(params):
    """Place the camera so the given objects (default: all visible meshes) fill the frame.
    direction: where the camera sits relative to the subject, e.g. [1,-1,0.6] (default a 3/4 view)."""
    objs = get_objs(params["objects"]) if params.get("objects") else [o for o in bpy.context.scene.objects
                                                                         if o.type in {"MESH", "CURVE", "FONT"} and not o.hide_viewport]
    if not objs:
        raise CommandError("EmptyScene", "nothing to frame")
    h.update()
    lo, hi = world_bbox(objs)
    center = (Vector(lo) + Vector(hi)) / 2
    radius = max((Vector(hi) - Vector(lo)).length / 2, 0.01)
    if params.get("camera"):
        cam = get_obj(params["camera"], {"CAMERA"})
    elif bpy.context.scene.camera:
        cam = bpy.context.scene.camera
    else:
        cam = h.camera("Camera", (0, -5, 2))
    sc = bpy.context.scene
    aspect = sc.render.resolution_x / max(1, sc.render.resolution_y)
    # cam.data.angle follows the sensor fit (horizontal for landscape); the subject must fit the NARROWER axis
    h_half = cam.data.angle / 2
    half = min(h_half, math.atan(math.tan(h_half) / aspect)) if aspect >= 1 else min(h_half, math.atan(math.tan(h_half) * aspect))
    if cam.data.type == "ORTHO":
        cam.data.ortho_scale = radius * 2 * float(params.get("margin", 1.15))
        dist = radius * 4
    else:
        dist = radius / math.sin(max(half, 1e-3)) * float(params.get("margin", 1.1))
    d = Vector(vec(params.get("direction"), 3, "direction", (1, -1, 0.6))).normalized()
    cam.location = center + d * dist
    h.update()
    h.look_at(cam, center)
    cam.data.clip_end = max(cam.data.clip_end, dist + radius * 2)
    sc.camera = cam
    h.update()
    return {"camera": cam.name, "location": [round(x, 3) for x in cam.location], "target": [round(x, 3) for x in center],
            "distance": round(dist, 3), "framed": [o.name for o in objs][:40]}


# ---------------------------------------------------------------- lights
def _add_light(name, kind, loc, energy, color, size, target, coll):
    return h.light(name, kind, loc, energy, color, size, target=target, collection=coll)


@command("light_rig")
def light_rig(params):
    """Preset lighting around `target` (default scene centre): three_point | studio | sun_sky | softbox.
    `scale` follows the subject size, `intensity` is a multiplier."""
    preset = str(params.get("preset", "three_point")).lower()
    valid = ["three_point", "studio", "sun_sky", "softbox"]
    if preset not in valid:
        raise CommandError("BadPreset", f"unknown preset {preset!r}", valid=valid)
    objs = [o for o in bpy.context.scene.objects if o.type in {"MESH", "CURVE", "FONT"} and not o.hide_viewport]
    h.update()
    if params.get("target") is not None:
        c = Vector(vec(params["target"], 3, "target"))
        scale = float(params.get("scale", 4))
    elif objs:
        lo, hi = world_bbox(objs)
        c = (Vector(lo) + Vector(hi)) / 2
        scale = float(params.get("scale", max((Vector(hi) - Vector(lo)).length, 2.0)))
    else:
        c, scale = Vector((0, 0, 0)), float(params.get("scale", 4))
    k = float(params.get("intensity", 1.0))
    coll = get_collection(params.get("collection", "Lights"), create=True)
    prefix = params.get("prefix", "Rig")
    for o in [o for o in bpy.data.objects if o.name.startswith(prefix + "_")]:
        bpy.data.objects.remove(o)                              # idempotent: re-running replaces the rig
    made = []
    if preset == "three_point":
        specs = [("Key", "AREA", (1, -1, 0.9), 800, "#fff1e0", scale * 0.5), ("Fill", "AREA", (-1.2, -0.8, 0.4), 250, "#dbe8ff", scale * 0.7),
                 ("Rim", "AREA", (0, 1.3, 0.8), 500, "#ffffff", scale * 0.3)]
    elif preset == "studio":
        specs = [("Key", "AREA", (1, -1, 1), 1000, "#ffffff", scale * 0.6), ("Fill", "AREA", (-1.2, -0.6, 0.5), 400, "#ffffff", scale * 0.8),
                 ("Top", "AREA", (0, 0, 1.6), 500, "#ffffff", scale * 0.8), ("Back", "AREA", (0, 1.3, 0.6), 400, "#ffffff", scale * 0.4)]
    elif preset == "softbox":
        specs = [("Soft", "AREA", (0.4, -1, 1.2), 1200, "#fff8f0", scale * 1.2)]
    else:
        specs = [("Sun", "SUN", (1, -0.6, 1.4), 4.0, "#fff2dd", None)]
    for nm, kind, d, energy, color, size in specs:
        loc = c + Vector(d) * scale
        ob = _add_light(f"{prefix}_{nm}", kind, tuple(loc), energy * k * (scale / 4) ** 2 if kind == "AREA" else energy * k,
                        color, size, tuple(c), coll)
        made.append(ob.name)
    if preset == "sun_sky":
        world_set({"mode": "sky", "strength": float(params.get("sky_strength", 1.0))})
    h.update()
    return {"preset": preset, "lights": made, "centre": [round(x, 2) for x in c]}


# ---------------------------------------------------------------- GUI viewport
@command("view3d_set")
def view3d_set(params):
    """Control the 3D viewport of the live Blender UI: shading (WIREFRAME|SOLID|MATERIAL|RENDERED), view
    (FRONT|BACK|LEFT|RIGHT|TOP|BOTTOM|CAMERA|PERSP), frame (selected|all), overlays, xray."""
    ui = find_ui("VIEW_3D")
    if ui is None:
        raise CommandError("NoViewport", "no 3D viewport exists (headless Blender or all areas changed); this tool needs the GUI")
    win, area, region = ui
    sp = area.spaces.active
    done = {}
    if params.get("shading"):
        s = str(params["shading"]).upper()
        valid = [e.identifier for e in sp.shading.bl_rna.properties["type"].enum_items]
        if s not in valid:
            raise CommandError("BadShading", f"unknown shading {s!r}", valid=valid)
        sp.shading.type = s
        done["shading"] = s
    if params.get("overlays") is not None:
        sp.overlay.show_overlays = bool(params["overlays"])
        done["overlays"] = bool(params["overlays"])
    if params.get("xray") is not None:
        sp.shading.show_xray = bool(params["xray"])
        done["xray"] = bool(params["xray"])
    with bpy.context.temp_override(window=win, area=area, region=region):
        if params.get("view"):
            v = str(params["view"]).upper()
            if v == "CAMERA":
                bpy.ops.view3d.view_camera()
            elif v == "PERSP":
                sp.region_3d.view_perspective = "PERSP"
            else:
                valid = ["FRONT", "BACK", "LEFT", "RIGHT", "TOP", "BOTTOM"]
                if v not in valid:
                    raise CommandError("BadView", f"unknown view {v!r}", valid=valid + ["CAMERA", "PERSP"])
                bpy.ops.view3d.view_axis(type=v)
            done["view"] = v
        if params.get("frame"):
            (bpy.ops.view3d.view_selected if params["frame"] == "selected" else bpy.ops.view3d.view_all)()
            done["frame"] = params["frame"]
    area.tag_redraw()
    return done
