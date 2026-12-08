"""Session identity, undo/redo, saving, and file checkpoints."""
import hashlib
import os
import time

import bpy

from ..core.registry import CommandError, command
from ..core import compat
from ..state import state
from ..util import ui_override, version

MAX_CHECKPOINTS = 20


def fingerprint():
    """Cheap hash of the scene's object layout; changes when the scene changes."""
    h = hashlib.md5()
    for o in sorted(bpy.context.scene.objects, key=lambda o: o.name):
        d = o.data.name if getattr(o, "data", None) else ""
        h.update(("%s|%s|%s|%s|%s|%s|%d" % (
            o.name, o.type, d,
            [round(v, 3) for v in o.location], [round(v, 3) for v in o.rotation_euler],
            [round(v, 3) for v in o.scale], len(o.modifiers))).encode())
    h.update(("%d|%d" % (len(bpy.data.materials), len(bpy.data.meshes))).encode())
    return h.hexdigest()[:12]


def meta():
    """Attached to every response so clients can detect resets/restarts."""
    return {"epoch": state.epoch, "session_id": state.session_id,
            "blender": bpy.app.version_string}


@command("session_info")
def session_info(params):
    sc = bpy.context.scene
    counts = {}
    for o in sc.objects:
        counts[o.type] = counts.get(o.type, 0) + 1
    try:
        mode = bpy.context.mode
    except Exception:
        mode = None
    srv = state.server
    try:
        act = bpy.context.view_layer.objects.active
        active = act.name if act else None
        selected = [o.name for o in bpy.context.selected_objects][:50]
    except Exception:
        active, selected = None, []
    return {
        "blender_version": bpy.app.version_string,
        "version": list(version()),
        "file": bpy.data.filepath or None,
        "unsaved_changes": bpy.data.is_dirty,
        "scene": sc.name,
        "scenes": [s.name for s in bpy.data.scenes],
        "render_engine": sc.render.engine,
        "resolution": [sc.render.resolution_x, sc.render.resolution_y],
        "frame": {"start": sc.frame_start, "end": sc.frame_end, "current": sc.frame_current,
                  "fps": sc.render.fps},
        "units": {"system": sc.unit_settings.system, "scale": sc.unit_settings.scale_length},
        "camera": sc.camera.name if sc.camera else None,
        "object_counts": counts,
        "total_objects": len(sc.objects),
        "collections": [c.name for c in sc.collection.children],
        "active_object": active,
        "selected": selected,
        "mode": mode,
        "fingerprint": fingerprint(),
        "epoch": state.epoch,
        "session_id": state.session_id,
        "uptime_s": round(time.time() - state.started, 1),
        "checkpoints": [{"id": c["id"], "name": c["name"], "age_s": round(time.time() - c["time"])}
                        for c in state.checkpoints.values()],
        "api_notes_for_this_version": len(compat.notes_for_version(version())),
        "server": {"requests": srv.requests, "queue_depth": srv.queue.qsize()} if srv else None,
    }


# ---------------------------------------------------------------- undo/redo
@command("undo")
def undo(params):
    steps = max(1, int(params.get("steps", 1)))
    redo = bool(params.get("redo", False))
    before = fingerprint()
    done = 0
    try:
        with ui_override("VIEW_3D"):
            for _ in range(steps):
                (bpy.ops.ed.redo if redo else bpy.ops.ed.undo)()
                done += 1
    except Exception as e:
        if done == 0:
            raise CommandError("UndoFailed", f"{'redo' if redo else 'undo'} failed: {e}")
    state.namespace.clear()  # object references from before are stale now
    return {"steps_done": done, "fingerprint_before": before, "fingerprint_after": fingerprint(),
            "namespace_reset": True}


# ------------------------------------------------------------------- saving
@command("save")
def save(params):
    path = params.get("filepath")
    copy = bool(params.get("copy", bool(path)))
    if path:
        path = bpy.path.abspath(path)
        if not path.lower().endswith(".blend"):
            path += ".blend"
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=copy)
    elif bpy.data.filepath:
        bpy.ops.wm.save_mainfile()
        path = bpy.data.filepath
    else:
        raise CommandError("NoFilepath", "The file has never been saved; pass filepath.")
    return {"saved": path, "copy": copy, "size_bytes": os.path.getsize(path)}


# -------------------------------------------------------------- checkpoints
def create_checkpoint(name="checkpoint", auto=False):
    state.checkpoint_seq += 1
    cid = f"ck{state.checkpoint_seq}"
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)[:40]
    path = os.path.join(state.tmp_dir("checkpoints"), f"{cid}_{safe}.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True, compress=True)
    info = {"id": cid, "name": name, "path": path, "time": time.time(), "auto": auto,
            "fingerprint": fingerprint(), "size_bytes": os.path.getsize(path)}
    state.checkpoints[cid] = info
    while len(state.checkpoints) > MAX_CHECKPOINTS:  # drop the oldest
        old = state.checkpoints.pop(next(iter(state.checkpoints)))
        try:
            os.remove(old["path"])
        except OSError:
            pass
    return info


@command("checkpoint_create")
def checkpoint_create(params):
    return create_checkpoint(str(params.get("name") or "checkpoint"))


@command("checkpoint_list")
def checkpoint_list(params):
    return [{k: v for k, v in c.items() if k != "path"} | {"age_s": round(time.time() - c["time"])}
            for c in state.checkpoints.values()]


@command("checkpoint_restore")
def checkpoint_restore(params):
    cid = params.get("id")
    c = state.checkpoints.get(cid)
    if c is None:
        raise CommandError("NoSuchCheckpoint", f"No checkpoint {cid!r}",
                           available=list(state.checkpoints))
    state.expect_reload = True
    try:
        bpy.ops.wm.open_mainfile(filepath=c["path"], load_ui=False)
    except Exception as e:
        state.expect_reload = False
        raise CommandError("RestoreFailed", str(e))
    return {"restored": cid, "fingerprint": fingerprint(), "matches_checkpoint": fingerprint() == c["fingerprint"],
            "warning": "Blender now has the checkpoint file open: the scene is restored, but its file path is the "
                       "temporary checkpoint. Use `save` with a filepath (Save As) to keep the work."}


@command("checkpoint_delete")
def checkpoint_delete(params):
    c = state.checkpoints.pop(params.get("id"), None)
    if c is None:
        raise CommandError("NoSuchCheckpoint", f"No checkpoint {params.get('id')!r}")
    try:
        os.remove(c["path"])
    except OSError:
        pass
    return {"deleted": c["id"]}


# --------------------------------------------------------------------- jobs
def _job(params):
    j = state.jobs.get(params.get("id"))
    if j is None:
        raise CommandError("NoSuchJob", f"No job {params.get('id')!r}",
                           available=[x["id"] for x in state.jobs.list()])
    return j


@command("job_status")
def job_status(params):
    return _job(params).snapshot()


@command("job_cancel")
def job_cancel(params):
    j = _job(params)
    state.jobs.cancel(j.id)
    return j.snapshot()


@command("job_list")
def job_list(params):
    return state.jobs.list()


# -------------------------------------------------------------------- reset
@command("session_reset")
def session_reset(params):
    """Replace the session with an empty (or default) scene. Always checkpoints first; requires confirm=True."""
    if params.get("confirm") is not True:
        raise CommandError("ConfirmRequired", "session_reset discards the open scene; pass confirm=true.",
                           hint="A checkpoint is taken automatically, so the scene can be restored.")
    ck = create_checkpoint("auto-before-reset", auto=True)
    state.expect_reload = True
    try:
        bpy.ops.wm.read_factory_settings(use_empty=bool(params.get("empty", True)))
    except Exception as e:
        state.expect_reload = False
        raise CommandError("ResetFailed", str(e))
    return {"reset": True, "empty": bool(params.get("empty", True)), "checkpoint": ck["id"],
            "fingerprint": fingerprint()}


@command("job_demo")
def job_demo(params):
    """Start a harmless job of N steps (diagnostics: verifies progress, cancellation and the pump)."""
    steps, delay = max(1, int(params.get("steps", 5))), float(params.get("delay", 0.05))

    def gen(job, p):
        for i in range(steps):
            time.sleep(delay)
            yield {"progress": i + 1, "total": steps, "message": f"step {i + 1}/{steps}"}
        return {"steps_done": steps}

    return state.jobs.start("demo", gen, {"steps": steps}).snapshot()
