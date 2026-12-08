"""Final renders and long render jobs (animation, turntable) that report progress and can be cancelled between frames."""
import math
import os
import time

import bpy
from mathutils import Vector

from .. import helpers as h
from ..cmdutil import get_objs, world_bbox
from ..core.registry import CommandError, command
from ..state import state
from .render import _render_settings

EXT = {"PNG": ".png", "JPEG": ".jpg", "OPEN_EXR": ".exr", "TIFF": ".tif", "BMP": ".bmp", "WEBP": ".webp"}


def lighting_warnings(sc):
    """A scene with no lights and a black/missing world renders pure black: say so instead of returning a black image."""
    if any(o.type == "LIGHT" and not o.hide_render for o in sc.objects):
        return []
    w = sc.world
    if w is not None:
        emits = False
        if getattr(w, "use_nodes", False) and w.node_tree:
            for n in w.node_tree.nodes:
                if n.type in ("BACKGROUND", "TEX_SKY", "TEX_ENVIRONMENT") or n.type == "BACKGROUND":
                    if n.type != "BACKGROUND" or (n.inputs["Strength"].default_value > 0 and (
                            any(l.to_node == n for l in w.node_tree.links) or max(n.inputs["Color"].default_value[:3]) > 0.01)):
                        emits = True
        elif max(w.color) > 0.01:
            emits = True
        if emits:
            return []
    return ["scene has no lights and the world is black or missing, so the render will be black: "
            "use light_rig and/or world_set before rendering"]


def _out_dir(path, default_name):
    p = os.path.abspath(bpy.path.abspath(path)) if path else os.path.join(state.tmp_dir("renders"), default_name)
    os.makedirs(p, exist_ok=True)
    return p


def _fmt(params, scene):
    f = str(params.get("format", "PNG")).upper()
    if f not in EXT:
        raise CommandError("BadFormat", f"unsupported image format {f!r}", valid=sorted(EXT))
    return f


@command("render_final")
def render_final(params):
    """Render one frame with the scene's own settings (override with width/height/samples/engine/camera/format)
    and write it to `path` (default: temp folder). Blocks Blender while rendering."""
    sc = bpy.context.scene
    if sc.camera is None and not params.get("camera"):
        raise CommandError("NoCamera", "Scene has no active camera; pass `camera` or create one.")
    fmt = _fmt(params, sc)
    path = params.get("path")
    if not path:
        path = os.path.join(state.tmp_dir("renders"), f"final_{int(time.time())}{EXT[fmt]}")
    path = os.path.abspath(bpy.path.abspath(path))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    r = sc.render
    keep = (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage, r.filepath, r.image_settings.file_format,
            sc.camera, bpy.context.preferences.view.render_display_type, sc.frame_current)
    t0 = time.perf_counter()
    try:
        from ..cmdutil import set_props
        if params.get("engine"):
            r.engine = h.engine_id(str(params["engine"]), fallback=False)
        if params.get("width"):
            r.resolution_x = int(params["width"])
        if params.get("height"):
            r.resolution_y = int(params["height"])
        if params.get("percentage"):
            r.resolution_percentage = int(params["percentage"])
        if params.get("samples"):
            if "CYCLES" in r.engine.upper():
                sc.cycles.samples = int(params["samples"])
            elif hasattr(sc.eevee, "taa_render_samples"):
                sc.eevee.taa_render_samples = int(params["samples"])
        if params.get("camera"):
            sc.camera = get_objs(params["camera"], {"CAMERA"})[0]
        if params.get("frame") is not None:
            sc.frame_set(int(params["frame"]))
        r.image_settings.file_format = fmt
        r.filepath = path
        bpy.context.preferences.view.render_display_type = "NONE"
        bpy.ops.render.render(write_still=True)
        w, hgt = r.resolution_x * r.resolution_percentage // 100, r.resolution_y * r.resolution_percentage // 100
        engine = r.engine
    finally:
        (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage, r.filepath, r.image_settings.file_format,
         sc.camera, bpy.context.preferences.view.render_display_type, frame) = keep
        sc.frame_set(frame)
    if not os.path.exists(path):
        raise CommandError("RenderFailed", f"render finished but {path} was not written")
    return {"path": path, "bytes": os.path.getsize(path), "width": w, "height": hgt, "engine": engine,
            "elapsed_s": round(time.perf_counter() - t0, 2), "warnings": lighting_warnings(sc)}


def _frame_list(params, sc):
    start = int(params.get("start", sc.frame_start))
    end = int(params.get("end", sc.frame_end))
    step = max(1, int(params.get("step", 1)))
    if end < start:
        raise CommandError("BadParams", f"end ({end}) is before start ({start})")
    return list(range(start, end + 1, step))


@command("render_animation")
def render_animation(params):
    """Start a job that renders an image sequence (frame_0001.png ...), the right input for After Effects / Premiere.
    Poll with job_status; stop with job_cancel (frames already written stay on disk)."""
    sc = bpy.context.scene
    if sc.camera is None:
        raise CommandError("NoCamera", "Scene has no active camera.")
    fmt = _fmt(params, sc)
    frames = _frame_list(params, sc)
    if len(frames) > 20000:
        raise CommandError("TooManyFrames", f"{len(frames)} frames requested (max 20000)")
    out = _out_dir(params.get("path"), f"anim_{int(time.time())}")
    prefix = str(params.get("prefix", "frame_"))
    scene_name = sc.name
    opts = {k: params.get(k) for k in ("width", "height", "samples", "engine")}

    def gen(job, p):
        s = bpy.data.scenes[scene_name]
        written = []
        keep_frame = s.frame_current
        with _settings(s, opts, fmt):
            for i, f in enumerate(frames):
                path = os.path.join(out, f"{prefix}{f:04d}{EXT[fmt]}")
                if params.get("skip_existing") and os.path.exists(path):
                    yield {"progress": i + 1, "total": len(frames), "message": f"frame {f} exists, skipped"}
                    continue
                s.frame_set(f)
                s.render.filepath = path
                bpy.ops.render.render(write_still=True)
                if not os.path.exists(path):
                    raise CommandError("RenderFailed", f"frame {f} was not written to {path}")
                written.append(path)
                yield {"progress": i + 1, "total": len(frames), "message": f"rendered frame {f}"}
        s.frame_set(keep_frame)
        return {"directory": out, "frames": len(written), "first": written[0] if written else None,
                "last": written[-1] if written else None, "format": fmt, "fps": s.render.fps,
                "warnings": lighting_warnings(s)}

    return state.jobs.start("render_animation", gen, {"frames": len(frames), "directory": out}).snapshot()


class _settings:
    """Apply render overrides for the duration of a job and restore them even if the job is cancelled."""

    def __init__(self, sc, opts, fmt):
        self.sc, self.opts, self.fmt = sc, opts, fmt

    def __enter__(self):
        r = self.sc.render
        self.keep = (r.engine, r.resolution_x, r.resolution_y, r.filepath, r.image_settings.file_format,
                     bpy.context.preferences.view.render_display_type)
        o = self.opts
        if o.get("engine"):
            r.engine = h.engine_id(str(o["engine"]), fallback=True)
        if o.get("width"):
            r.resolution_x = int(o["width"])
        if o.get("height"):
            r.resolution_y = int(o["height"])
        if o.get("samples"):
            if "CYCLES" in r.engine.upper():
                self.sc.cycles.samples = int(o["samples"])
            elif hasattr(self.sc.eevee, "taa_render_samples"):
                self.sc.eevee.taa_render_samples = int(o["samples"])
        r.image_settings.file_format = self.fmt
        bpy.context.preferences.view.render_display_type = "NONE"
        return self

    def __exit__(self, *a):
        r = self.sc.render
        (r.engine, r.resolution_x, r.resolution_y, r.filepath, r.image_settings.file_format,
         bpy.context.preferences.view.render_display_type) = self.keep


@command("turntable")
def turntable(params):
    """Start a job that orbits a temporary camera 360 degrees around `objects` (default: all meshes) and writes an
    image sequence. The scene camera, and everything else, is restored afterwards (also on cancel)."""
    sc = bpy.context.scene
    objs = get_objs(params["objects"]) if params.get("objects") else [o for o in sc.objects if o.type in {"MESH", "CURVE", "FONT"}
                                                                       and not o.hide_viewport]
    if not objs:
        raise CommandError("EmptyScene", "nothing to render")
    frames = max(4, min(int(params.get("frames", 36)), 720))
    fmt = _fmt(params, sc)
    out = _out_dir(params.get("path"), f"turntable_{int(time.time())}")
    elevation = math.radians(float(params.get("elevation", 20)))
    lens = float(params.get("lens", 50))
    margin = float(params.get("margin", 1.15))
    lo, hi = world_bbox(objs)
    center = (Vector(lo) + Vector(hi)) / 2
    radius = max((Vector(hi) - Vector(lo)).length / 2, 0.01)
    scene_name = sc.name
    opts = {k: params.get(k) for k in ("width", "height", "samples", "engine")}
    opts.setdefault("width", None)

    def gen(job, p):
        s = bpy.data.scenes[scene_name]
        prev_cam = s.camera
        cam = h.camera("_forge_turntable_cam", (0, 0, 0), None, lens, make_active=True)
        try:
            aspect = (opts["width"] or s.render.resolution_x) / max(1, (opts["height"] or s.render.resolution_y))
            h_half = cam.data.angle / 2
            half = min(h_half, math.atan(math.tan(h_half) / aspect)) if aspect >= 1 else min(h_half, math.atan(math.tan(h_half) * aspect))
            dist = radius / math.sin(max(half, 1e-3)) * margin
            cam.data.clip_end = max(cam.data.clip_end, dist + radius * 3)
            written = []
            with _settings(s, opts, fmt):
                for i in range(frames):
                    ang = math.tau * i / frames
                    cam.location = center + Vector((math.sin(ang) * math.cos(elevation), -math.cos(ang) * math.cos(elevation),
                                                    math.sin(elevation))) * dist
                    h.update()
                    h.look_at(cam, center)
                    path = os.path.join(out, f"turn_{i:04d}{EXT[fmt]}")
                    s.render.filepath = path
                    bpy.ops.render.render(write_still=True)
                    written.append(path)
                    yield {"progress": i + 1, "total": frames, "message": f"angle {math.degrees(ang):.0f} deg"}
            return {"directory": out, "frames": len(written), "format": fmt, "first": written[0], "last": written[-1],
                    "warnings": lighting_warnings(s)}
        finally:                                              # runs on completion, error and cancel
            s = bpy.data.scenes.get(scene_name)
            if s is not None:
                s.camera = prev_cam if prev_cam and prev_cam.name in bpy.data.objects else None
            c = bpy.data.objects.get("_forge_turntable_cam")
            if c is not None:
                data = c.data
                bpy.data.objects.remove(c)
                if data.users == 0:
                    bpy.data.cameras.remove(data)

    return state.jobs.start("turntable", gen, {"frames": frames, "directory": out}).snapshot()
