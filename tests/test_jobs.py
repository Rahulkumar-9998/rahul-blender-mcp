import time

import pytest

from core.jobs import JobManager


def counter(n):
    def gen(job, p):
        for i in range(n):
            yield {"progress": i + 1, "total": n, "message": f"s{i}"}
        return {"done": n}
    return gen


def test_job_runs_to_completion_and_reports_progress():
    m = JobManager()
    j = m.start("t", counter(5))
    assert j.state == "queued"
    seen = []
    while m.tick(0.001):
        seen.append(j.progress)
    s = j.snapshot()
    assert s["state"] == "done" and s["result"] == {"done": 5} and s["percent"] == 100.0
    assert seen == sorted(seen) and not m.active()


def test_tick_respects_budget_but_always_makes_progress():
    m = JobManager()
    def slow(job, p):
        for _ in range(20):
            time.sleep(0.02)
            yield {}
    j = m.start("slow", slow)
    t0 = time.monotonic()
    assert m.tick(0.05) is True               # returns long before the job finishes
    assert time.monotonic() - t0 < 0.25 and j.steps >= 1 and j.active


def test_cancel_runs_generator_cleanup():
    m = JobManager()
    cleaned = []
    def gen(job, p):
        try:
            for _ in range(100):
                time.sleep(0.005)             # real work per step, so the cancel lands mid-run
                yield {}
        finally:
            cleaned.append(1)                 # e.g. restore render settings
    j = m.start("c", gen)
    m.tick(0.001)
    assert j.active and j.steps >= 1          # started, not finished
    m.cancel(j.id)
    m.tick(0.01)
    assert j.state == "cancelled" and cleaned == [1] and not m.active()


def test_exception_marks_job_failed_with_details():
    m = JobManager()
    def gen(job, p):
        yield {}
        raise RuntimeError("render exploded")
    j = m.start("f", gen)
    while m.tick(0.01):
        pass
    s = j.snapshot()
    assert s["state"] == "failed" and s["error"]["type"] == "RuntimeError" and "exploded" in s["error"]["message"]


def test_jobs_interleave_round_robin():
    m = JobManager()
    order = []
    def mk(tag):
        def gen(job, p):
            for _ in range(3):
                order.append(tag)
                yield {}
        return gen
    m.start("a", mk("A")); m.start("b", mk("B"))
    while m.tick(1.0):
        pass
    assert order[:4] == ["A", "B", "A", "B"]


def test_finished_jobs_are_trimmed():
    m = JobManager(keep=3)
    for _ in range(10):
        m.start("x", counter(1))
        while m.tick(0.01):
            pass
    assert len(m.jobs) <= 4
