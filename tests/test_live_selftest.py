import pytest

from conftest import needs_bpy

pytestmark = needs_bpy


def test_selftest_passes_every_check_and_leaves_no_trace(blender):
    before = blender.run("result = sorted(o.name for o in bpy.data.objects)")["result"]
    d = blender.call("selftest", timeout=300)
    bad = [r for r in d["report"] if not r["ok"]]
    assert not bad, bad
    assert d["passed"] >= 24
    assert blender.run("result = sorted(o.name for o in bpy.data.objects)")["result"] == before
    assert blender.run("result = [s.name for s in bpy.data.scenes if s.name.startswith('__forge')]")["result"] == []
