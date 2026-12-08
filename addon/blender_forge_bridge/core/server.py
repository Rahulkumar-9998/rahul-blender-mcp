"""Threaded socket server + main-thread dispatcher.

Blender's API is not thread-safe, so socket threads never touch `bpy`.  They
parse requests, enqueue a Job and wait.  `BridgeServer.pump()` is called from a
`bpy.app.timers` callback on the main thread and runs the queued jobs there.

`ping` is answered on the socket thread, so a client can tell "Blender is busy
with a long job" apart from "Blender is gone".
"""
import hmac
import queue
import socket
import threading
import time
import traceback

from . import protocol
from .registry import CommandError, suggest


class _Job:
    __slots__ = ("id", "cmd", "params", "event", "response", "cancelled", "started")

    def __init__(self, rid, cmd, params):
        self.id, self.cmd, self.params = rid, cmd, params
        self.event = threading.Event()
        self.response = None
        self.cancelled = False
        self.started = None


class BridgeServer:
    def __init__(self, commands, host="127.0.0.1", port=9877, token="",
                 meta=None, default_timeout=120.0, log=None, jobs=None):
        self.commands = commands
        self.jobs = jobs
        self.host, self.port = host, port
        self.token = token or ""
        self.meta_provider = meta
        self.default_timeout = default_timeout
        self.log = log or (lambda *_: None)
        self.queue = queue.Queue()
        self.current = None
        self.requests = 0
        self.last_command = None
        self.started_at = time.time()
        self.last_pump = time.monotonic()
        self._sock = None
        self._stop = threading.Event()
        self._accept_thread = None
        self._conns = set()
        self._conns_lock = threading.Lock()

    # ------------------------------------------------------------ lifecycle
    @property
    def running(self):
        return self._sock is not None and not self._stop.is_set()

    def start(self):
        if self.running:
            return self.port
        self._stop.clear()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.port))
        s.listen(8)
        s.settimeout(0.1)
        self._sock = s
        self.port = s.getsockname()[1]
        self._accept_thread = threading.Thread(target=self._accept_loop, name="forge-accept", daemon=True)
        self._accept_thread.start()
        self.log(f"listening on {self.host}:{self.port}")
        return self.port

    def stop(self):
        self._stop.set()
        s, self._sock = self._sock, None
        if s:
            try:
                s.close()
            except OSError:
                pass
        # wait for the accept loop so the port is really free for an immediate restart
        t, self._accept_thread = self._accept_thread, None
        if t and t is not threading.current_thread():
            t.join(2.0)
        # release clients that are waiting on queued jobs, and give them a moment to receive the answer
        released = False
        while True:
            try:
                job = self.queue.get_nowait()
            except queue.Empty:
                break
            job.response = self._error(job.id, "ServerStopped", "Bridge server stopped")
            job.event.set()
            released = True
        if released:
            time.sleep(0.2)
        with self._conns_lock:  # then drop the connections so idle clients notice the shutdown
            conns, self._conns = list(self._conns), set()
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass

    # ----------------------------------------------------------- socket side
    def _accept_loop(self):
        sock = self._sock
        while not self._stop.is_set():
            try:
                conn, addr = sock.accept()
            except socket.timeout:
                continue
            except (OSError, AttributeError):
                break
            conn.settimeout(None)
            with self._conns_lock:
                self._conns.add(conn)
            t = threading.Thread(target=self._client_loop, args=(conn, addr),
                                 name="forge-client", daemon=True)
            t.start()

    def _client_loop(self, conn, addr):
        reader = protocol.LineReader(conn)
        try:
            while not self._stop.is_set():
                try:
                    line = reader.read_line()
                except (OSError, ValueError):
                    break
                if line is None:
                    break
                try:
                    msg = protocol.decode(line)
                except Exception as e:  # malformed JSON
                    resp = self._error(None, "BadRequest", f"Invalid message: {e}")
                else:
                    resp = self._handle(msg)
                try:
                    conn.sendall(protocol.encode(resp))
                except OSError:
                    break
        finally:
            with self._conns_lock:
                self._conns.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def _handle(self, msg):
        rid, cmd = msg.get("id"), msg.get("cmd")
        params = msg.get("params") or {}
        if self.token and not hmac.compare_digest(str(msg.get("token") or ""), self.token):
            return self._error(rid, "AuthFailed", "Invalid or missing bridge token")
        self.requests += 1
        if cmd == "ping":
            return {"id": rid, "ok": True, "data": self._ping(), "meta": self._meta(0.0)}
        fn = self.commands.get(cmd)
        if fn is None:
            sug = suggest(cmd, self.commands)
            return self._error(rid, "UnknownCommand", f"Unknown command {cmd!r}",
                               suggestions=sug)
        job = _Job(rid, cmd, params)
        self.queue.put(job)
        timeout = float(msg.get("timeout") or self.default_timeout)
        if not job.event.wait(timeout):
            job.cancelled = True
            running = job.started is not None
            return self._error(
                rid, "Timeout",
                f"No result within {timeout:.0f}s" +
                (" (the command is still running in Blender; its result is discarded)"
                 if running else " (Blender's main thread was busy; command was not run)"),
                started=running)
        return job.response

    def _ping(self):
        busy = self.current is not None
        return {
            "protocol": protocol.PROTOCOL_VERSION,
            "uptime_s": round(time.time() - self.started_at, 1),
            "busy": busy,
            "busy_for_s": round(time.monotonic() - self.current.started, 1) if busy else 0.0,
            "queue_depth": self.queue.qsize(),
            "requests": self.requests,
            "last_command": self.last_command,
            "main_thread_idle_s": round(time.monotonic() - self.last_pump, 2),
            "active_jobs": [j.snapshot(False) for j in self.jobs.jobs.values() if j.active] if self.jobs else [],
        }

    # ------------------------------------------------------- main-thread side
    def pump(self, budget=0.05):
        """Run queued commands (then a slice of background jobs) on the calling (main) thread.

        Returns the number of seconds until it should be called again.
        """
        now = time.monotonic()
        self.last_pump = now
        end = now + budget
        while time.monotonic() < end:
            try:
                job = self.queue.get_nowait()
            except queue.Empty:
                break
            if job.cancelled:
                continue
            job.started = time.monotonic()
            self.current = job
            self.last_command = job.cmd
            try:
                job.response = self._run(job)
            finally:
                self.current = None
                self.last_pump = time.monotonic()
                job.event.set()
        working = False
        if self.jobs is not None and self.jobs.active():
            try:
                working = self.jobs.tick(min(0.04, budget))
            except Exception as e:  # noqa: BLE001 - never let a job kill the pump
                self.log(f"job tick failed: {e}")
            self.last_pump = time.monotonic()
        return 0.005 if (working or not self.queue.empty()) else 0.02

    def _run(self, job):
        t0 = time.perf_counter()
        try:
            data = self.commands[job.cmd](job.params)
            resp = {"id": job.id, "ok": True, "data": data}
        except CommandError as e:
            resp = {"id": job.id, "ok": False,
                    "error": {"type": e.type, "message": e.message, **e.details}}
        except Exception as e:
            resp = {"id": job.id, "ok": False,
                    "error": {"type": type(e).__name__, "message": str(e),
                              "traceback": traceback.format_exc(limit=8)}}
        resp["meta"] = self._meta((time.perf_counter() - t0) * 1000.0)
        return resp

    # ---------------------------------------------------------------- helpers
    def _meta(self, elapsed_ms):
        meta = {}
        if self.meta_provider:
            try:
                meta = dict(self.meta_provider())
            except Exception:
                meta = {}
        meta["elapsed_ms"] = round(elapsed_ms, 2)
        return meta

    def _error(self, rid, type_, message, **details):
        return {"id": rid, "ok": False,
                "error": {"type": type_, "message": message, **details},
                "meta": self._meta(0.0)}
