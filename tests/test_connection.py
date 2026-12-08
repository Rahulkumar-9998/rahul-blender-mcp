import pytest

from blender_forge_mcp.config import Config
from blender_forge_mcp.connection import BlenderConnection, BridgeError
from conftest import Bridge


def make(bridge, **kw):
    return BlenderConnection(Config(host="127.0.0.1", port=bridge.port, timeout=5, connect_timeout=1, **kw))


def test_request_roundtrip_and_meta(bridge):
    c = make(bridge)
    data, meta = c.request("echo", {"a": 1})
    assert data == {"a": 1} and meta["session_id"] == "sess-A" and meta["blender"] == "5.2.0"
    assert c.take_warnings() == []


def test_errors_become_bridge_errors_with_details(bridge):
    c = make(bridge)
    with pytest.raises(BridgeError) as ei:
        c.request("execute_fail")
    e = ei.value
    assert e.type == "ExecutionError" and e.details["line"] == 3 and e.details["rolled_back"]


def test_epoch_change_is_reported_once(bridge):
    c = make(bridge)
    c.request("echo")
    assert c.take_warnings() == []
    bridge.epoch += 1                       # file reloaded / reset inside Blender
    c.request("echo")
    w = c.take_warnings()
    assert len(w) == 1 and "reloaded or reset" in w[0]
    c.request("echo")
    assert c.take_warnings() == []          # not repeated


def test_new_session_id_means_blender_restarted(bridge):
    c = make(bridge)
    c.request("echo")
    bridge.session = "sess-B"
    c.request("echo")
    assert "restarted" in c.take_warnings()[0]


def test_not_connected_has_actionable_message():
    c = BlenderConnection(Config(host="127.0.0.1", port=1, connect_timeout=0.5))
    with pytest.raises(BridgeError) as ei:
        c.request("echo")
    assert ei.value.type == "NotConnected" and "Start Server" in ei.value.details["fix"]


def test_reconnects_after_blender_restarts_the_server(bridge):
    c = make(bridge)
    c.request("echo")
    port = bridge.port
    bridge.close()
    b2 = Bridge(port=port, session="sess-B")
    try:
        # first call after the restart: stale socket is detected, a fresh one is used
        try:
            c.request("echo")
        except BridgeError as e:   # at worst one ConnectionLost, never a hang
            assert e.type == "ConnectionLost"
            c.request("echo")
        assert "restarted" in " ".join(c.take_warnings())
    finally:
        b2.close()


def test_timeout_surfaces_as_error_not_hang(bridge):
    c = make(bridge)
    bridge.pumping = False
    with pytest.raises(BridgeError) as ei:
        c.request("echo", timeout=0.4)
    assert ei.value.type == "Timeout"
    bridge.pumping = True
    assert c.request("echo", {"ok": 1})[0] == {"ok": 1}   # connection still usable afterwards


def test_token_is_sent():
    b = Bridge(token="abc")
    try:
        c = BlenderConnection(Config(port=b.port, token="abc", timeout=5))
        assert c.request("echo", {"x": 1})[0] == {"x": 1}
        bad = BlenderConnection(Config(port=b.port, token="nope", timeout=5))
        with pytest.raises(BridgeError) as ei:
            bad.request("echo")
        assert ei.value.type == "AuthFailed"
    finally:
        b.close()
