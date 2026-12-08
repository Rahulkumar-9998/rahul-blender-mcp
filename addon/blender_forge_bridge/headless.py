"""Run the bridge without Blender's UI: `blender -b scene.blend --python tools/forge_headless.py -- --port 9877`.

`bpy.app.timers` do not run in background mode, so this module drives the pump loop itself on the main thread.
It also works from a plain Python process that imported the `bpy` module (used by the test-suite).
"""
import os
import signal
import time

import bpy

from . import _on_load
from .core.registry import COMMANDS
from .core.server import BridgeServer
from .state import state


def serve(port=9877, token=None, host="127.0.0.1", stop_file=None, ready_file=None, max_seconds=None):
    """Blocking server loop. Stops on SIGTERM/SIGINT, when `stop_file` appears, or after `max_seconds`."""
    from . import commands  # noqa: F401  (registers every command)
    from .commands.session import meta
    token = token if token is not None else os.environ.get("BLENDER_FORGE_TOKEN", "")
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)
    srv = BridgeServer(COMMANDS, host, port, token, meta=meta, log=lambda m: print("[forge]", m, flush=True),
                       jobs=state.jobs)
    srv.start()
    state.server = srv
    if ready_file:
        with open(ready_file, "w") as f:
            f.write(str(srv.port))
    stopping = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, lambda *_: stopping.append(1))
        except ValueError:  # not in the main thread
            pass
    t_end = time.monotonic() + max_seconds if max_seconds else None
    try:
        while not stopping:
            delay = srv.pump()
            if stop_file and os.path.exists(stop_file):
                break
            if t_end and time.monotonic() > t_end:
                break
            time.sleep(min(delay, 0.01))
    finally:
        srv.stop()
        state.server = None
    return srv.port
