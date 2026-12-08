"""Infrastructure checks against a REAL Blender (bpy) running the REAL add-on code over the REAL protocol."""
import time

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def test_session_info_on_real_blender(blender):
    d = blender.call("session_info")
    assert d["blender_version"].startswith("5.") and d["total_objects"] == 0 and d["file"] is None
    assert d["api_notes_for_this_version"] > 0


def test_reset_does_not_look_like_a_surprise_reset(blender):
    blender.call("execute", code="h.box('X',(0,0,0),(1,1,1))")
    e0 = blender.meta()["epoch"]
    blender.reset()
    assert blender.meta()["epoch"] == e0 and blender.call("session_info")["total_objects"] == 0


def test_reset_requires_confirmation_and_checkpoints(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("session_reset")
    assert ei.value.type == "ConfirmRequired"
    blender.call("execute", code="h.box('Keep',(0,0,0),(1,1,1))")
    d = blender.call("session_reset", confirm=True)
    assert blender.call("session_info")["total_objects"] == 0
    blender.call("checkpoint_restore", id=d["checkpoint"])
    assert blender.call("session_info")["total_objects"] == 1


def test_job_lifecycle_progress_and_result(blender):
    j = blender.call("job_demo", steps=6, delay=0.03)
    seen = set()
    for _ in range(200):
        s = blender.call("job_status", id=j["id"])
        seen.add(s["progress"])
        if s["state"] == "done":
            break
        time.sleep(0.03)
    assert s["state"] == "done" and s["result"] == {"steps_done": 6} and len(seen) >= 3


def test_job_can_be_cancelled(blender):
    j = blender.call("job_demo", steps=200, delay=0.05)
    time.sleep(0.2)
    blender.call("job_cancel", id=j["id"])
    time.sleep(0.4)
    assert blender.call("job_status", id=j["id"])["state"] == "cancelled"


def test_ping_reports_active_jobs_and_stays_responsive(blender):
    j = blender.call("job_demo", steps=100, delay=0.05)
    time.sleep(0.2)
    p = blender.conn.ping()
    assert [a["id"] for a in p["active_jobs"]] == [j["id"]]
    blender.call("job_cancel", id=j["id"])


def test_unknown_job_is_a_clear_error(blender):
    with pytest.raises(BridgeError) as ei:
        blender.call("job_status", id="job999")
    assert ei.value.type == "NoSuchJob"
