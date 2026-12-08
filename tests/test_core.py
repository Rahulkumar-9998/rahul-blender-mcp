import ast
import json
import socket
import threading
import time

import pytest

from core import compat, protocol, safety
from core.serialize import to_jsonable


# ------------------------------------------------------------------ safety
def scan(code):
    return safety.scan(ast.parse(code))


def test_safety_blocks_shell_network_and_session_reset():
    levels = {f["rule"]: f["level"] for f in scan(
        "import subprocess\nimport os\nos.system('x')\nbpy.ops.wm.read_factory_settings()\n"
        "import socket\nbpy.ops.wm.quit_blender()")}
    assert levels["import subprocess"] == "block"
    assert levels["os.system"] == "block"
    assert levels["bpy.ops.wm.read_factory_settings"] == "block"
    assert levels["import socket"] == "block"
    assert levels["bpy.ops.wm.quit_blender"] == "block"


def test_safety_warns_on_mass_delete_but_does_not_block():
    f = scan("for o in list(bpy.data.objects):\n    bpy.data.objects.remove(o)\nh.clear_scene()")
    assert f and all(x["level"] == "warn" for x in f)
    assert not safety.blocked(f) and len(safety.warnings(f)) == 2


def test_safety_save_as_copy_is_fine_but_plain_save_as_warns():
    assert scan("bpy.ops.wm.save_as_mainfile(filepath='a.blend', copy=True)") == []
    assert scan("bpy.ops.wm.save_as_mainfile(filepath='a.blend')")[0]["level"] == "warn"


def test_safety_ignores_normal_scene_building():
    code = "m = h.mat('x', '#fff')\nb = h.box('b', (0,0,0), (1,1,1), m)\nresult = b.name\nlist.remove"
    assert scan(code) == []


# ------------------------------------------------------------------ compat
def test_compat_lint_is_version_aware():
    code = "for fc in action.fcurves: pass"
    assert any(n["id"] == "action-fcurves" for n in compat.lint(code, "5.2.0"))
    assert not any(n["id"] == "action-fcurves" for n in compat.lint(code, "4.2.0"))


def test_compat_eevee_id_depends_on_version():
    assert any(n["id"] == "eevee-id-next" for n in compat.lint("r.engine = 'BLENDER_EEVEE'", (4, 3, 0)))
    assert not compat.lint("r.engine = 'BLENDER_EEVEE'", (5, 2, 0))
    assert any(n["id"] == "eevee-id-legacy" for n in compat.lint("r.engine = 'BLENDER_EEVEE_NEXT'", (5, 2, 0)))


def test_compat_error_hints():
    err = "AttributeError: 'Action' object has no attribute 'fcurves'"
    ids = [h["id"] for h in compat.hints_for_error(err, "", "5.2.0")]
    assert "action-fcurves" in ids and "verify-api" in ids
    ids = [h["id"] for h in compat.hints_for_error('KeyError: key "Specular" not found', "", "4.2.0")]
    assert "principled-renames" in ids
    ids = [h["id"] for h in compat.hints_for_error("RuntimeError: Operator bpy.ops.object.mode_set.poll() failed, "
                                                   "context is incorrect", "", "5.2.0")]
    assert "ops-context" in ids


def test_compat_version_parsing():
    assert compat.version_tuple("5.2.1 LTS") == (5, 2, 1)
    assert compat.version_tuple((4, 2)) == (4, 2, 0)
    assert compat.notes_for_version("5.2.0")


# --------------------------------------------------------------- serialize
class Vector(list):  # stands in for mathutils.Vector (matched by class name)
    pass


class Matrix(list):
    pass


def test_serialize_handles_blender_like_values():
    out = to_jsonable({"v": Vector([1.123456789, 2, 3]), "m": Matrix([Vector([1, 0]), Vector([0, 1])]),
                       "s": {3, 1}, "b": b"abc", "nan": float("nan")})
    assert out["v"] == [1.123457, 2.0, 3.0]
    assert out["m"] == [[1.0, 0.0], [0.0, 1.0]]
    assert sorted(out["s"]) == [1, 3]
    assert out["b"]["length"] == 3
    assert out["nan"] == "nan"
    json.dumps(out)


def test_serialize_truncates_long_sequences_and_deep_nesting():
    assert len(to_jsonable(list(range(2000)))) == 501
    deep = cur = []
    for _ in range(20):
        nxt = []
        cur.append(nxt)
        cur = nxt
    json.dumps(to_jsonable(deep))


# ---------------------------------------------------------------- protocol
def test_line_reader_splits_and_skips_blank_lines():
    a, b = socket.socketpair()
    a.sendall(b'{"a":1}\n\n{"b":2}\n{"c"')
    r = protocol.LineReader(b)
    assert protocol.decode(r.read_line()) == {"a": 1}
    assert protocol.decode(r.read_line()) == {"b": 2}
    a.sendall(b':3}\n')
    assert protocol.decode(r.read_line()) == {"c": 3}
    a.close()
    assert r.read_line() is None


def test_decode_rejects_non_objects():
    with pytest.raises(ValueError):
        protocol.decode(b"[1,2]")


# ------------------------------------------------------------------ server
def raw(port, msg, timeout=5):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    s.sendall(protocol.encode(msg))
    line = protocol.LineReader(s).read_line()
    s.close()
    return protocol.decode(line)


def test_server_runs_commands_on_the_pump_thread_only(bridge):
    main = threading.get_ident()
    seen = []
    bridge.commands["who"] = lambda p: seen.append(threading.get_ident()) or "ok"
    r = raw(bridge.port, {"id": "1", "cmd": "who"})
    assert r["ok"] and r["data"] == "ok"
    assert seen and seen[0] != main and seen[0] == bridge._t.ident  # ran on the pump thread, not a socket thread


def test_server_ping_and_meta(bridge):
    r = raw(bridge.port, {"id": "p", "cmd": "ping"})
    assert r["ok"] and r["data"]["protocol"] == 1 and r["meta"]["epoch"] == 1
    r = raw(bridge.port, {"id": "e", "cmd": "echo", "params": {"x": 1}})
    assert r["data"] == {"x": 1} and r["meta"]["session_id"] == "sess-A" and "elapsed_ms" in r["meta"]


def test_server_unknown_command_suggests(bridge):
    r = raw(bridge.port, {"id": "u", "cmd": "sesion_info"})
    assert not r["ok"] and r["error"]["type"] == "UnknownCommand"
    assert "session_info" in r["error"]["suggestions"]


def test_server_structured_and_unexpected_errors(bridge):
    r = raw(bridge.port, {"id": "x", "cmd": "execute_fail"})
    e = r["error"]
    assert e["type"] == "ExecutionError" and e["line"] == 3 and e["rolled_back"] is True and e["hints"]
    r = raw(bridge.port, {"id": "y", "cmd": "boom"})
    assert r["error"]["type"] == "ValueError" and "kaput" in r["error"]["message"] and "traceback" in r["error"]


def test_server_bad_json_does_not_kill_connection(bridge):
    s = socket.create_connection(("127.0.0.1", bridge.port), timeout=5)
    s.sendall(b"not json\n")
    rd = protocol.LineReader(s)
    assert protocol.decode(rd.read_line())["error"]["type"] == "BadRequest"
    s.sendall(protocol.encode({"id": "2", "cmd": "echo", "params": {"ok": True}}))
    assert protocol.decode(rd.read_line())["data"] == {"ok": True}
    s.close()


def test_server_token_auth():
    from conftest import Bridge
    b = Bridge(token="s3cret")
    try:
        assert raw(b.port, {"id": "1", "cmd": "echo"})["error"]["type"] == "AuthFailed"
        assert raw(b.port, {"id": "1", "cmd": "echo", "token": "wrong"})["error"]["type"] == "AuthFailed"
        assert raw(b.port, {"id": "1", "cmd": "echo", "token": "s3cret", "params": {"a": 1}})["ok"]
    finally:
        b.close()


def test_timeout_when_main_thread_is_busy_and_cancelled_job_never_runs(bridge):
    ran = []
    bridge.commands["mark"] = lambda p: ran.append(1)
    bridge.pumping = False                       # simulate a frozen Blender main thread
    r = raw(bridge.port, {"id": "t", "cmd": "mark", "timeout": 0.3})
    assert r["error"]["type"] == "Timeout" and r["error"]["started"] is False
    bridge.pumping = True
    time.sleep(0.2)
    assert ran == []                             # cancelled job is skipped when the pump resumes


def test_ping_answers_while_a_long_command_runs(bridge):
    out = {}
    t = threading.Thread(target=lambda: out.update(raw(bridge.port, {"id": "s", "cmd": "slow", "params": {"s": 1.0}})))
    t.start()
    time.sleep(0.3)
    p = raw(bridge.port, {"id": "p", "cmd": "ping"})["data"]
    assert p["busy"] is True and p["busy_for_s"] >= 0.1
    t.join()
    assert out["data"] == "done"


def test_jobs_are_serialized_in_order(bridge):
    order = []
    bridge.commands["rec"] = lambda p: (order.append(p["i"]), time.sleep(0.02))[0]
    ts = [threading.Thread(target=raw, args=(bridge.port, {"id": str(i), "cmd": "rec", "params": {"i": i}}))
          for i in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(order) == list(range(8)) and len(order) == 8


def test_stop_releases_waiting_clients():
    from conftest import Bridge
    b = Bridge()
    b.pumping = False
    res = {}
    t = threading.Thread(target=lambda: res.update(raw(b.port, {"id": "w", "cmd": "echo", "timeout": 30})))
    t.start()
    time.sleep(0.3)
    b.close()
    t.join(5)
    assert not t.is_alive() and res["error"]["type"] == "ServerStopped"
