"""Visual feedback: camera renders, multi-angle views, and viewport capture.

Rendering runs on Blender's main thread and restores every setting it touches.
"""
import base64
import contextlib
import math
import os
import time

import bpy
from mathutils import Vector

from .. import helpers
from ..core.registry import CommandError, command
from ..state import state
from ..util import ui_override

VIEWS = {  # direction from target towards the camera
    "front": (0, -1, 0), "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0),
    "top": (0, 0, 1), "bottom": (0, 0, -1), "iso": (1, -1, 0.7), "iso_back": (-1, 1, 0.7),
}


@contextlib.contextmanager
def _render_settings(scene, width, height, samples, engine, extra=None):
    r = scene.render
    saved = {
        "engine": r.engine, "rx": r.resolution_x, "ry": r.resolution_y, "pct": r.resolution_percentage,
        "path": r.filepath, "fmt": r.image_settings.file_format, "cmode": r.image_settings.color_mode,
        "camera": scene.camera,
        "display": bpy.context.preferences.view.render_display_type,
    }
    sh = scene.display.shading
    saved_sh = (sh.light, sh.color_type, sh.show_cavity, sh.show_shadows)
    eevee_samples = getattr(scene.eevee, "taa_render_samples", None)
    cycles_samples = getattr(getattr(scene, "cycles", None), "samples", None)
    try:
        if engine:
            r.engine = helpers.engine_id(engine, fallback=True)
        r.resolution_x, r.resolution_y, r.resolution_percentage = width, height, 100
        r.image_settings.file_format, r.image_settings.color_mode = "PNG", "RGB"
        bpy.context.preferences.view.render_display_type = "NONE"  # no pop-up render window
        if samples:
            if eevee_samples is not None:
                scene.eevee.taa_render_samples = samples
            if cycles_samples is not None:
                scene.cycles.samples = samples
        if "WORKBENCH" in r.engine:
            sh.light, sh.color_type, sh.show_cavity, sh.show_shadows = "STUDIO", "MATERIAL", False, False
        yield r
    finally:
        r.engine = saved["engine"]
        r.resolution_x, r.resolution_y, r.resolution_percentage = saved["rx"], saved["ry"], saved["pct"]
        r.filepath, r.image_settings.file_format = saved["path"], saved["fmt"]
        r.image_settings.color_mode = saved["cmode"]
        scene.camera = saved["camera"]
        bpy.context.preferences.view.render_display_type = saved["display"]
        sh.light, sh.color_type, sh.show_cavity, sh.show_shadows = saved_sh
        if eevee_samples is not None:
            scene.eevee.taa_render_samples = eevee_samples
        if cycles_samples is not None:
            scene.cycles.samples = cycles_samples


def _render_png(scene, tag):
    path = os.path.join(state.tmp_dir("renders"), f"{tag}_{int(time.time() * 1000)}.png")
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    if not os.path.exists(path):  # some builds ignore the extension rule
        img = bpy.data.images.get("Render Result")
        if img is None:
            raise CommandError("RenderFailed", "Render produced no image")
        img.save_render(path)
    with open(path, "rb") as f:
        data = f.read()
    try:
        os.remove(path)
    except OSError:
        pass
    return data


def _size(scene, width, height):
    width = max(64, min(int(width or 960), 4096))
    aspect = scene.render.resolution_y / max(1, scene.render.resolution_x)
    return width, max(64, min(int(height or round(width * aspect)), 4096))


@command("render_preview")
def render_preview(params):
    scene = bpy.context.scene
    cam = params.get("camera")
    if cam:
        co = bpy.data.objects.get(cam)
        if co is None or co.type != "CAMERA":
            raise CommandError("NoSuchCamera", f"No camera object {cam!r}",
                               available=[o.name for o in scene.objects if o.type == "CAMERA"])
    elif scene.camera is None:
        raise CommandError("NoCamera", "Scene has no active camera; pass `camera` or create one with h.camera().")
    w, hgt = _size(scene, params.get("width", 960), params.get("height"))
    t0 = time.perf_counter()
    with _render_settings(scene, w, hgt, params.get("samples", 16), params.get("engine")):
        if cam:
            scene.camera = bpy.data.objects[cam]
        engine = scene.render.engine
        png = _render_png(scene, "preview")
    return {"png_base64": base64.b64encode(png).decode(), "width": w, "height": hgt, "engine": engine,
            "camera": cam or (scene.camera.name if scene.camera else None),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000)}


@command("render_views")
def render_views(params):
    scene = bpy.context.scene
    views = params.get("views") or ["front", "right", "top", "iso"]
    bad = [v for v in views if v not in VIEWS]
    if bad:
        raise CommandError("BadView", f"Unknown views {bad}", valid=list(VIEWS))
    names = params.get("objects")
    objs = [bpy.data.objects[n] for n in names if n in bpy.data.objects] if names else None
    bb = helpers.bbox(objs)
    if bb is None:
        raise CommandError("EmptyScene", "Nothing to frame (no mesh objects).")
    _mn, _mx, center, radius = bb
    radius = max(radius, 0.01)
    w, hgt = _size(scene, params.get("width", 640), params.get("height") or params.get("width", 640))
    ortho = bool(params.get("orthographic", False))
    margin = float(params.get("margin", 1.15))
    lens = float(params.get("lens", 50))
    cd = bpy.data.cameras.new("__forge_cam__")
    cd.lens = lens
    if ortho:
        cd.type, cd.ortho_scale = "ORTHO", 2 * radius * margin
    cam = bpy.data.objects.new("__forge_cam__", cd)
    scene.collection.objects.link(cam)
    images = []
    t0 = time.perf_counter()
    try:
        fov = 2 * math.atan(cd.sensor_width / (2 * lens))  # applies to the longer image side
        short, long_ = min(w, hgt), max(w, hgt)
        fov = 2 * math.atan(math.tan(fov / 2) * short / long_)  # use the tighter (shorter-side) FOV
        dist = radius * margin / math.sin(fov / 2)
        with _render_settings(scene, w, hgt, params.get("samples", 8), params.get("engine", "WORKBENCH")):
            scene.camera = cam
            for v in views:
                d = Vector(VIEWS[v]).normalized()
                cam.location = center + d * dist
                if v in ("top", "bottom"):  # straight down/up: avoid degenerate up-vector
                    cam.rotation_euler = (0, 0, 0) if v == "top" else (math.pi, 0, 0)
                else:
                    cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
                bpy.context.view_layer.update()
                png = _render_png(scene, f"view_{v}")
                images.append({"view": v, "png_base64": base64.b64encode(png).decode()})
    finally:
        bpy.data.objects.remove(cam, do_unlink=True)
        bpy.data.cameras.remove(cd)
    return {"images": images, "width": w, "height": hgt, "center": [round(c, 3) for c in center],
            "radius": round(radius, 3), "elapsed_ms": round((time.perf_counter() - t0) * 1000)}


@command("viewport_capture")
def viewport_capture(params):
    scene = bpy.context.scene
    w, hgt = _size(scene, params.get("width", 960), params.get("height"))
    t0 = time.perf_counter()
    with _render_settings(scene, w, hgt, None, None):
        path = os.path.join(state.tmp_dir("renders"), f"viewport_{int(time.time() * 1000)}.png")
        scene.render.filepath = path
        with ui_override("VIEW_3D") as ui:
            if ui is None:
                raise CommandError("NoViewport", "No 3D Viewport is open in Blender.")
            try:
                bpy.ops.render.opengl(write_still=True, view_context=True)
            except Exception as e:
                raise CommandError("CaptureFailed", str(e))
        with open(path, "rb") as f:
            data = f.read()
        os.remove(path)
    return {"png_base64": base64.b64encode(data).decode(), "width": w, "height": hgt,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
