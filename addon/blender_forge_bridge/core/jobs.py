"""Cooperative, time-sliced background jobs for long work (animation renders, turntables, batch exports).

A job is a generator function `fn(job, params)`. Each `yield` is one unit of work finished; the yielded value may be
a dict {"progress": n, "total": N, "message": "..."} (all optional). The generator's return value is the job result.
`JobManager.tick()` is called from the main-thread pump, so a job never blocks Blender for longer than one step, the
UI redraws between steps, `ping` stays responsive and a job can be cancelled between steps.
"""
import itertools
import time
import traceback


class Job:
    def __init__(self, jid, kind, params):
        self.id, self.kind, self.params = jid, kind, params
        self.state = "queued"          # queued | running | done | failed | cancelled
        self.progress = 0.0
        self.total = None
        self.message = ""
        self.result = None
        self.error = None
        self.cancel_requested = False
        self.created = time.time()
        self.started = None
        self.finished = None
        self.steps = 0
        self._gen = None

    @property
    def active(self):
        return self.state in ("queued", "running")

    def snapshot(self, with_result=True):
        end = self.finished or time.time()
        d = {"id": self.id, "kind": self.kind, "state": self.state, "progress": self.progress, "total": self.total,
             "message": self.message, "steps": self.steps,
             "elapsed_s": round(end - (self.started or self.created), 2), "cancel_requested": self.cancel_requested}
        if self.total:
            d["percent"] = round(100.0 * self.progress / self.total, 1)
        if with_result and self.state == "done":
            d["result"] = self.result
        if self.state == "failed":
            d["error"] = self.error
        return d


class JobManager:
    def __init__(self, keep=50):
        self._ids = itertools.count(1)
        self.jobs = {}
        self.keep = keep

    # --------------------------------------------------------------- control
    def start(self, kind, fn, params=None):
        job = Job(f"job{next(self._ids)}", kind, params or {})
        job._gen = fn(job, job.params)
        self.jobs[job.id] = job
        self._trim()
        return job

    def get(self, jid):
        return self.jobs.get(jid)

    def cancel(self, jid):
        job = self.jobs.get(jid)
        if job is None:
            return None
        if job.active:
            job.cancel_requested = True
        return job

    def active(self):
        return any(j.active for j in self.jobs.values())

    def list(self):
        return [j.snapshot(with_result=False) for j in self.jobs.values()]

    def _trim(self):
        done = [j for j in self.jobs.values() if not j.active]
        for j in done[: max(0, len(self.jobs) - self.keep)]:
            self.jobs.pop(j.id, None)

    # ------------------------------------------------------------------ tick
    def tick(self, budget=0.04):
        """Advance active jobs round-robin for roughly `budget` seconds (at least one step). True if work remains."""
        end = time.monotonic() + budget
        ran = False
        while True:
            pending = [j for j in self.jobs.values() if j.active]
            if not pending:
                return False
            for job in pending:
                if ran and time.monotonic() >= end:
                    return True
                self._step(job)
                ran = True
            if time.monotonic() >= end:
                return any(j.active for j in self.jobs.values())

    def _step(self, job):
        if job.started is None:
            job.started = time.time()
        job.state = "running"
        if job.cancel_requested:
            return self._finish(job, "cancelled")
        try:
            info = next(job._gen)
        except StopIteration as stop:
            job.result = stop.value
            if job.total:
                job.progress = job.total
            return self._finish(job, "done")
        except BaseException as e:  # noqa: BLE001
            job.error = {"type": type(e).__name__, "message": str(e),
                         "traceback": traceback.format_exc(limit=6)}
            return self._finish(job, "failed")
        job.steps += 1
        if isinstance(info, dict):
            job.progress = info.get("progress", job.progress)
            job.total = info.get("total", job.total)
            job.message = info.get("message", job.message)

    def _finish(self, job, state):
        if state == "cancelled" and job._gen is not None:
            try:
                job._gen.close()          # runs the generator's `finally:` so it can restore Blender settings
            except Exception:             # noqa: BLE001
                pass
        job.state = state
        job.finished = time.time()
        job._gen = None
