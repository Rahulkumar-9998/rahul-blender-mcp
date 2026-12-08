import os
import time

import pytest

from blender_forge_mcp.connection import BridgeError
from conftest import needs_bpy

pytestmark = needs_bpy


def wait(b, job, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = b.call("job_status", id=job["id"])
        if s["state"] in ("done", "failed", "cancelled"):
            return s
        time.sleep(0.1)
    raise AssertionError("job did not finish")


@pytest.fixture
def stage(blender):
    blender.call("object_create", kind="cube", name="Hero", material={"name": "Red", "color": "#cc2222"})
    blender.call("object_create", kind="camera", name="Cam", location=[4, -4, 3])
    blender.call("camera_frame", objects=["Hero"], camera="Cam")
    blender.call("render_settings_set", engine="EEVEE", width=96, height=64, samples=1)
    blender.call("world_set", mode="color", color="#808890", strength=1.0)
    blender.call("light_rig", preset="three_point", target=[0, 0, 0], scale=4)
    return blender


def test_black_render_is_flagged(blender, tmp_path):
    blender.call("object_create", kind="cube", name="Hero")
    blender.call("object_create", kind="camera", name="Cam", location=[4, -4, 3])
    blender.call("camera_frame", objects=["Hero"], camera="Cam")
    blender.call("render_settings_set", engine="EEVEE", width=64, height=48, samples=1)
    d = blender.call("render_final", path=str(tmp_path / "dark.png"))
    assert d["warnings"] and "light" in d["warnings"][0]
    blender.call("world_set", mode="color", color="#ffffff")
    assert blender.call("render_final", path=str(tmp_path / "lit.png"))["warnings"] == []


def test_render_final_writes_file_and_restores_settings(stage, tmp_path):
    p = str(tmp_path / "out" / "shot.png")
    d = stage.call("render_final", path=p, width=80, height=48)
    assert os.path.getsize(p) > 200 and d["width"] == 80 and d["height"] == 48
    assert stage.call("render_settings_get")["resolution"] == [96, 64]                  # overrides were temporary
    with pytest.raises(BridgeError) as ei:
        stage.call("render_final", path=p, format="TGAX")
    assert ei.value.type == "BadFormat"


def test_render_animation_job_writes_sequence_with_progress(stage, tmp_path):
    stage.call("anim_preset", object="Hero", kind="spin", length=12, step=6)
    out = str(tmp_path / "seq")
    job = stage.call("render_animation", path=out, start=1, end=4, width=64, height=48, samples=1)
    assert job["kind"] == "render_animation"
    s = wait(stage, job)
    assert s["state"] == "done", s
    files = sorted(os.listdir(out))
    assert files == ["frame_0001.png", "frame_0002.png", "frame_0003.png", "frame_0004.png"]
    assert s["result"]["frames"] == 4 and s["progress"] == 4
    assert stage.call("render_settings_get")["resolution"] == [96, 64]
    with pytest.raises(BridgeError):
        stage.call("render_animation", start=10, end=2)


def test_render_animation_cancel_keeps_written_frames(stage, tmp_path):
    out = str(tmp_path / "cancel")
    job = stage.call("render_animation", path=out, start=1, end=200, width=48, height=32, samples=1)
    while stage.call("job_status", id=job["id"])["progress"] < 1:
        time.sleep(0.05)
    stage.call("job_cancel", id=job["id"])
    s = wait(stage, job)
    assert s["state"] == "cancelled"
    n = len(os.listdir(out))
    assert 1 <= n < 200
    assert stage.call("render_settings_get")["resolution"] == [96, 64]                  # restored even though cancelled


def test_turntable_orbits_and_cleans_up(stage, tmp_path):
    out = str(tmp_path / "turn")
    cams_before = stage.run("sorted(o.name for o in bpy.data.objects if o.type=='CAMERA')")["value"]
    job = stage.call("turntable", path=out, frames=6, width=64, height=48, samples=1, objects=["Hero"])
    s = wait(stage, job)
    assert s["state"] == "done", s
    assert len(os.listdir(out)) == 6
    # the 6 frames must actually differ (the camera moved around a cube)
    sizes = {os.path.getsize(os.path.join(out, f)) for f in os.listdir(out)}
    assert len(sizes) >= 2, sizes
    assert stage.run("sorted(o.name for o in bpy.data.objects if o.type=='CAMERA')")["value"] == cams_before
    assert stage.run("bpy.context.scene.camera.name")["value"] == "Cam"


def test_turntable_cleans_up_on_cancel(stage, tmp_path):
    job = stage.call("turntable", path=str(tmp_path / "t2"), frames=200, width=48, height=32, samples=1)
    while stage.call("job_status", id=job["id"])["progress"] < 1:
        time.sleep(0.05)
    stage.call("job_cancel", id=job["id"])
    assert wait(stage, job)["state"] == "cancelled"
    assert stage.run("'_forge_turntable_cam' in bpy.data.objects")["value"] is False
    assert stage.run("bpy.context.scene.camera.name")["value"] == "Cam"
