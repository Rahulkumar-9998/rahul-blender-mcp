"""Animation: timeline, keyframes, interpolation, cycles, procedural presets, actions."""
import math

import bpy

from .. import helpers as h
from ..cmdutil import get_obj, get_objs, lookup, need, resolve_target, vec
from ..core.registry import CommandError, command

INTERP = ["CONSTANT", "LINEAR", "BEZIER", "SINE", "QUAD", "CUBIC", "QUART", "QUINT", "EXPO", "CIRC", "BACK", "BOUNCE", "ELASTIC"]


def _frames(params):
    f = params.get("frames", params.get("frame"))
    if f is None:
        return [bpy.context.scene.frame_current]
    return [float(x) for x in (f if isinstance(f, (list, tuple)) else [f])]


@command("anim_settings")
def anim_settings(params):
    sc = bpy.context.scene
    if params.get("start") is not None:
        sc.frame_start = int(params["start"])
    if params.get("end") is not None:
        sc.frame_end = int(params["end"])
    if params.get("fps") is not None:
        sc.render.fps = int(params["fps"])
        sc.render.fps_base = 1.0
    if params.get("current") is not None:
        sc.frame_set(int(params["current"]))
    return {"start": sc.frame_start, "end": sc.frame_end, "current": sc.frame_current, "fps": sc.render.fps,
            "duration_s": round((sc.frame_end - sc.frame_start + 1) / sc.render.fps, 3)}


def _split_path(owner, path):
    """('location', 'objects[..]') -> parent struct + property name, for setting a value before keying."""
    if "." in path:
        head, prop = path.rsplit(".", 1)
        return owner.path_resolve(head), prop
    return owner, path


@command("keyframe_insert")
def keyframe_insert(params):
    """Key a property. Either {object, data_path:'location'|'pose.bones["b"].rotation_euler'|...} or
    {target:'objects["Sun"].data', prop:'energy'}. Optional `value` is assigned at each frame (list = per-frame values)."""
    if params.get("target"):
        owner, path = resolve_target(params["target"]), params.get("prop")
        if not path:
            raise CommandError("BadParams", "`prop` is required with `target`")
        keyer, setter_owner, prop = owner, owner, path
    else:
        obj = get_obj(params.get("object"))
        path = params.get("data_path")
        if not path:
            raise CommandError("BadParams", "`data_path` is required (e.g. 'location', 'rotation_euler', 'scale')")
        keyer = obj
        try:
            setter_owner, prop = _split_path(obj, path)
        except (ValueError, KeyError) as e:
            raise CommandError("BadDataPath", f"cannot resolve {path!r} on {obj.name!r}: {e}")
    frames = _frames(params)
    values = params.get("values", params.get("value"))
    per_frame = isinstance(values, list) and len(values) == len(frames) and (len(frames) > 1 or not isinstance(values[0], (int, float)))
    index = int(params.get("index", -1))
    n = 0
    for i, f in enumerate(frames):
        if values is not None:
            v = values[i] if per_frame else values
            if params.get("degrees") and isinstance(v, (list, tuple)):
                v = [math.radians(x) for x in v]
            elif params.get("degrees"):
                v = math.radians(v)
            try:
                if index >= 0 and hasattr(getattr(setter_owner, prop), "__len__"):
                    getattr(setter_owner, prop)[index] = v
                else:
                    setattr(setter_owner, prop, v)
            except (AttributeError, TypeError, ValueError) as e:
                raise CommandError("BadValue", f"cannot assign {v!r} to {prop}: {e}")
        try:
            keyer.keyframe_insert(data_path=prop if params.get("target") else path, index=index, frame=f)
        except (TypeError, RuntimeError, ValueError) as e:
            raise CommandError("KeyframeFailed", f"cannot key {path or prop!r}: {e}",
                               hint="the property must be animatable (floats/ints/bools/vectors)")
        n += 1
    if params.get("interpolation"):
        _set_interp(keyer if not params.get("target") else keyer, str(params["interpolation"]).upper(), None)
    return {"keyed": n, "frames": frames, "path": path or prop}


def _set_interp(owner, interp, easing):
    if interp not in INTERP:
        raise CommandError("BadInterpolation", f"unknown interpolation {interp!r}", valid=INTERP)
    n = 0
    for fc in h.fcurves(owner.id_data if hasattr(owner, "id_data") else owner):
        for kp in fc.keyframe_points:
            kp.interpolation = interp
            if easing:
                kp.easing = easing
            n += 1
    return n


@command("keyframes_list")
def keyframes_list(params):
    obj = get_obj(params.get("object"))
    limit = int(params.get("limit_per_curve", 30))
    out = []
    for fc in h.fcurves(obj):
        kps = [{"frame": kp.co[0], "value": round(kp.co[1], 5), "interp": kp.interpolation} for kp in fc.keyframe_points]
        out.append({"data_path": fc.data_path, "index": fc.array_index, "count": len(kps), "keys": kps[:limit],
                    "cyclic": any(m.type == "CYCLES" for m in fc.modifiers)})
    ad = obj.animation_data
    return {"object": obj.name, "action": ad.action.name if ad and ad.action else None, "fcurves": len(out), "curves": out}


@command("keyframe_delete")
def keyframe_delete(params):
    obj = get_obj(params.get("object"))
    path = params.get("data_path")
    frames = params.get("frames")
    n = 0
    for fc in list(h.fcurves(obj)):
        if path and fc.data_path != path:
            continue
        for kp in list(fc.keyframe_points):
            if frames is None or kp.co[0] in [float(f) for f in frames]:
                fc.keyframe_points.remove(kp)
                n += 1
    return {"deleted": n}


@command("anim_interpolation")
def anim_interpolation(params):
    objs = get_objs(params.get("objects") or params.get("object"))
    n = sum(_set_interp(o, str(params.get("interpolation", "BEZIER")).upper(), params.get("easing")) for o in objs)
    return {"keyframes_changed": n}


@command("anim_cycles")
def anim_cycles(params):
    objs = get_objs(params.get("objects") or params.get("object"))
    enable = bool(params.get("enable", True))
    n = 0
    for o in objs:
        for fc in h.fcurves(o):
            has = [m for m in fc.modifiers if m.type == "CYCLES"]
            if enable and not has:
                fc.modifiers.new("CYCLES")
                n += 1
            elif not enable:
                for m in has:
                    fc.modifiers.remove(m)
                    n += 1
    return {"curves_changed": n, "enabled": enable}


@command("anim_clear")
def anim_clear(params):
    objs = get_objs(params.get("objects") or params.get("object"))
    for o in objs:
        o.animation_data_clear()
    return {"cleared": [o.name for o in objs]}


@command("anim_preset")
def anim_preset(params):
    """Looping procedural motion. kind: sway | spin | bob | pulse.
    sway on an armature: `bones` listed base->tip; amplitude grows and phase lags up the chain (wind on a tree/tail)."""
    obj = get_obj(params.get("object"))
    kind = str(params.get("kind", "sway")).lower()
    if kind not in ("sway", "spin", "bob", "pulse"):
        raise CommandError("BadKind", f"unknown preset {kind!r}", valid=["sway", "spin", "bob", "pulse"])
    start = int(params.get("start", bpy.context.scene.frame_start))
    length = int(params.get("length", 120))
    step = max(1, int(params.get("step", 5)))
    amp = float(params.get("amplitude", 3.0 if kind == "sway" else 0.2 if kind in ("bob", "pulse") else 360.0))
    axis = {"x": 0, "y": 1, "z": 2}[str(params.get("axis", "z" if kind == "spin" else "x")).lower()]
    keyed = 0

    def key(owner, path, index, fn):
        nonlocal keyed
        for f in list(range(0, length, step)) + [length]:
            t = 2 * math.pi * f / length
            cur = list(getattr(owner, path))
            cur[index] = fn(t, f)
            setattr(owner, path, cur)
            owner.keyframe_insert(data_path=path, index=index, frame=start + f)
            keyed += 1

    if kind == "sway":
        targets = [obj.pose.bones[b] for b in params["bones"]] if params.get("bones") else [obj]
        for i, tb in enumerate(targets):
            if hasattr(tb, "rotation_mode"):
                tb.rotation_mode = "XYZ"
            a = math.radians(amp * (1 + i * float(params.get("growth", 0.6))))
            lag = i * float(params.get("lag", 0.35))
            key(tb, "rotation_euler", 0, lambda t, f, a=a, lag=lag: a * math.sin(t - lag))
            key(tb, "rotation_euler", 1, lambda t, f, a=a, lag=lag: 0.6 * a * math.sin(t - lag + 1.2))
    elif kind == "spin":
        key(obj, "rotation_euler", axis, lambda t, f: math.radians(amp) * f / length)
    elif kind == "bob":
        base = obj.location[2]
        key(obj, "location", 2, lambda t, f: base + amp * math.sin(t))
    elif kind == "pulse":
        base = list(obj.scale)[0]
        for i in range(3):
            key(obj, "scale", i, lambda t, f, b=list(obj.scale)[i]: b * (1 + amp * math.sin(t)))
    # make loops seamless and (for spin) constant-speed
    for fc in h.fcurves(obj):
        if not any(m.type == "CYCLES" for m in fc.modifiers):
            fc.modifiers.new("CYCLES")
        if kind == "spin":
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
    return {"kind": kind, "keys": keyed, "frames": [start, start + length], "looping": True}


@command("action_list")
def action_list(params):
    return {"actions": [{"name": a.name, "users": a.users, "fake_user": a.use_fake_user,
                         "frame_range": list(a.frame_range)} for a in bpy.data.actions]}


@command("action_assign")
def action_assign(params):
    obj = get_obj(params.get("object"))
    act = lookup(bpy.data.actions, params.get("action"), "Action")
    if obj.animation_data is None:
        obj.animation_data_create()
    obj.animation_data.action = act
    slot = getattr(obj.animation_data, "action_slot", "n/a")
    if slot is None and getattr(act, "slots", None):          # Blender 5.x slotted actions
        try:
            obj.animation_data.action_slot = act.slots[0]
        except Exception:  # noqa: BLE001
            pass
    return {"object": obj.name, "action": act.name}
