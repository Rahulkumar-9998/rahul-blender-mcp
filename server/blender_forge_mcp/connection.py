"""Client side of the bridge protocol with reconnect and session-change detection."""
import itertools
import json
import socket
import threading

from .config import Config


class BridgeError(Exception):
    """Error reported by (or while reaching) the Blender bridge."""

    def __init__(self, type_, message, details=None, meta=None):
        super().__init__(message)
        self.type, self.message = type_, message
        self.details = details or {}
        self.meta = meta or {}


class BlenderConnection:
    def __init__(self, cfg=None):
        self.cfg = cfg or Config.from_env()
        self._sock = None
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self.last_meta = {}
        self._seen = None  # (session_id, epoch) as of the previous response
        self.warnings = []  # session-change warnings pending for the next tool result

    # ------------------------------------------------------------ transport
    def _connect(self):
        try:
            s = socket.create_connection((self.cfg.host, self.cfg.port), timeout=self.cfg.connect_timeout)
        except OSError as e:
            raise BridgeError(
                "NotConnected",
                f"Cannot reach the Blender bridge at {self.cfg.host}:{self.cfg.port} ({e}).",
                {"fix": "In Blender: 3D Viewport sidebar (N) > Forge tab > Start Server, "
                        "or enable the 'Forge Bridge' add-on. Check BLENDER_FORGE_PORT matches."})
        s.settimeout(None)
        self._sock, self._buf = s, bytearray()

    def close(self):
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None

    def _send(self, payload):
        """Send, reconnecting once if the old socket is dead (safe: nothing was executed yet)."""
        for attempt in (0, 1):
            if self._sock is None:
                self._connect()
            try:
                self._sock.sendall(payload)
                return
            except OSError:
                self.close()
                if attempt:
                    raise BridgeError("ConnectionLost", "Lost connection to Blender while sending.")

    def _read_line(self, timeout):
        self._sock.settimeout(timeout)
        while True:
            i = self._buf.find(b"\n")
            if i >= 0:
                line = bytes(self._buf[:i])
                del self._buf[: i + 1]
                return line
            chunk = self._sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("closed")
            self._buf.extend(chunk)

    # -------------------------------------------------------------- request
    def request(self, cmd, params=None, timeout=None):
        """Send one command. Returns (data, meta). Raises BridgeError."""
        timeout = float(timeout or self.cfg.timeout)
        rid = f"r{next(self._ids)}"
        msg = {"id": rid, "cmd": cmd, "params": params or {}, "timeout": timeout}
        if self.cfg.token:
            msg["token"] = self.cfg.token
        payload = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
        with self._lock:
            self._send(payload)
            try:
                while True:  # skip stale responses from earlier timed-out requests
                    resp = json.loads(self._read_line(timeout + 10).decode("utf-8"))
                    if resp.get("id") == rid or resp.get("id") is None:
                        break
            except (OSError, ConnectionError, ValueError) as e:
                self.close()
                raise BridgeError(
                    "ConnectionLost",
                    f"Connection to Blender dropped while waiting for '{cmd}' ({e}). The command may or may "
                    "not have run: call blender_session_info before retrying.")
        meta = resp.get("meta") or {}
        self._track_session(meta)
        if not resp.get("ok"):
            err = dict(resp.get("error") or {})
            raise BridgeError(err.pop("type", "Error"), err.pop("message", "unknown error"), err, meta)
        return resp.get("data"), meta

    def ping(self):
        data, meta = self.request("ping", timeout=5)
        return data

    # ------------------------------------------------------------- sessions
    def _track_session(self, meta):
        self.last_meta = meta
        cur = (meta.get("session_id"), meta.get("epoch"))
        if cur[0] is None:
            return
        if self._seen is not None and cur != self._seen:
            if cur[0] != self._seen[0]:
                self.warnings.append("Blender was restarted (new session). The scene you built earlier is gone "
                                     "unless the file was saved; call blender_session_info.")
            else:
                self.warnings.append(f"The Blender file was reloaded or reset (epoch {self._seen[1]} -> {cur[1]}). "
                                     "Earlier scene state and persistent variables are gone; "
                                     "call blender_session_info / blender_scene_tree.")
        self._seen = cur

    def take_warnings(self):
        w, self.warnings = self.warnings, []
        return w
