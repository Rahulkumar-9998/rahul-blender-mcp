import os
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Import the add-on's pure-Python core as top-level package `core` (no bpy needed).
sys.path.insert(0, os.path.join(ROOT, "addon", "blender_forge_bridge"))
sys.path.insert(0, os.path.join(ROOT, "server"))

from core.registry import CommandError  # noqa: E402
from core.server import BridgeServer  # noqa: E402


class Bridge:
    """A real BridgeServer with fake handlers and a thread that plays Blender's main thread."""

    def __init__(self, token="", epoch=1, session="sess-A", port=0):
        self.epoch, self.session = epoch, session
        self.calls = []
        self.pumping = True
        self.commands = {
            "echo": lambda p: p,
            "session_info": lambda p: {"scene": "Scene", "epoch": self.epoch},
            "boom": self._boom,
            "slow": self._slow,
            "execute_fail": self._exec_fail,
            "render_preview": lambda p: {"png_base64": PNG_B64, "width": 2, "height": 2,
                                          "engine": "FAKE", "camera": "Camera", "elapsed_ms": 1},
            "render_views": lambda p: {"images": [{"view": v, "png_base64": PNG_B64} for v in (p.get("views") or ["front"])],
                                        "width": 2, "height": 2, "radius": 1.0, "center": [0, 0, 0], "elapsed_ms": 1},
            "execute": lambda p: {"stdout": "hi\n", "result": {"n": 1}, "value": None,
                                  "changes": {"created": 1}, "changed": True, "lint": [], "warnings": [],
                                  "checkpoint": None, "elapsed_ms": 1.0},
        }
        self.server = BridgeServer(self.commands, "127.0.0.1", port, token,
                                   meta=lambda: {"epoch": self.epoch, "session_id": self.session,
                                                 "blender": "5.2.0"})
        self.port = self.server.start()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        while not self._stop.is_set():
            if self.pumping:
                self.server.pump()
            time.sleep(0.005)

    def _boom(self, p):
        raise ValueError("kaput")

    def _slow(self, p):
        time.sleep(float(p.get("s", 0.5)))
        return "done"

    def _exec_fail(self, p):
        raise CommandError("ExecutionError", "NameError: name 'x' is not defined", line=3,
                           source_line="y = x + 1", rolled_back=True, rollback_verified=True,
                           namespace_reset=True, stdout="partial\n",
                           hints=[{"id": "t", "problem": "P", "fix": "F"}])

    def close(self):
        self._stop.set()
        self.server.stop()


# 1x1 transparent PNG
PNG_B64 = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


@pytest.fixture
def bridge():
    b = Bridge()
    yield b
    b.close()


# ======================================================================== real-Blender fixtures
import socket as _socket
import subprocess
import tempfile

ADDON_DIR = os.path.join(ROOT, "addon")

try:
    import bpy  # noqa: F401
    HAVE_BPY = True
except Exception:  # pragma: no cover
    HAVE_BPY = False

needs_bpy = pytest.mark.skipif(not HAVE_BPY, reason="bpy module not installed")


class Live:
    """Client for a real bridge running on a real Blender (the `bpy` module) in a subprocess."""

    def __init__(self, port, token=""):
        from blender_forge_mcp.config import Config
        from blender_forge_mcp.connection import BlenderConnection
        self.port = port
        self.conn = BlenderConnection(Config(port=port, token=token, timeout=120, connect_timeout=2))

    def call(self, cmd, timeout=120, **params):
        return self.conn.request(cmd, params, timeout=timeout)[0]

    def meta(self, cmd="session_info", **params):
        return self.conn.request(cmd, params)[1]

    def run(self, code, **kw):
        return self.call("execute", code=code, **kw)

    def reset(self):
        return self.call("session_reset", confirm=True, empty=True)


@pytest.fixture(scope="session")
def live():
    if not HAVE_BPY:
        pytest.skip("bpy module not installed")
    with _socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tmp = tempfile.mkdtemp(prefix="forge_live_")
    ready, stop = os.path.join(tmp, "ready"), os.path.join(tmp, "stop")
    code = ("import sys; sys.path.insert(0, %r); from blender_forge_bridge.headless import serve; "
            "serve(%d, token='', ready_file=%r, stop_file=%r)" % (ADDON_DIR, port, ready, stop))
    log = open(os.path.join(tmp, "blender.log"), "w")
    proc = subprocess.Popen([sys.executable, "-I", "-c", code], stdout=log, stderr=subprocess.STDOUT)
    t0 = time.time()
    while not os.path.exists(ready):
        if proc.poll() is not None or time.time() - t0 > 90:
            log.flush()
            raise RuntimeError("headless bridge failed to start:\n" + open(os.path.join(tmp, "blender.log")).read()[-2000:])
        time.sleep(0.1)
    lv = Live(port)
    lv.tmp = tmp
    lv.reset()
    yield lv
    open(stop, "w").close()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture
def blender(live):
    """A clean, empty scene for every test."""
    live.reset()
    return live
