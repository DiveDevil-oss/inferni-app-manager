"""The file bridge that lets Inferni MCP see and control the panel."""
import json
import os
import time
from types import SimpleNamespace

from manager.bridge import MAX_EVENTS, PanelBridge, app_snapshot


def _request(root, req_id, **req):
    d = root / ".requests"
    d.mkdir(exist_ok=True)
    (d / f"{req_id}.json").write_text(json.dumps(req), encoding="utf-8")


def _response(root, req_id):
    return json.loads((root / ".responses" / f"{req_id}.json").read_text(encoding="utf-8"))


def test_state_file_has_apps_events_and_pid(tmp_path):
    b = PanelBridge(tmp_path)
    b.record([SimpleNamespace(bot="bot1", kind="crashed", message="bot1 crashed (exit 1)")])
    assert b.write_state({"bot1": {"state": "crashed"}}, force=True)
    data = json.loads((tmp_path / ".panel_state.json").read_text(encoding="utf-8"))
    assert data["pid"] == os.getpid() and data["closed"] is False
    assert data["apps"]["bot1"]["state"] == "crashed"
    assert data["events"][0]["kind"] == "crashed" and data["events"][0]["ts"] <= time.time()


def test_write_is_throttled_unless_forced_or_closing(tmp_path):
    b = PanelBridge(tmp_path)
    assert b.write_state({}, force=True)
    assert not b.due()
    assert not b.write_state({})
    assert b.write_state({}, closed=True)
    assert json.loads((tmp_path / ".panel_state.json").read_text(encoding="utf-8"))["closed"] is True


def test_event_history_survives_a_restart_and_is_capped(tmp_path):
    b = PanelBridge(tmp_path)
    b.record([SimpleNamespace(bot="b", kind="crashed", message=f"#{i}") for i in range(MAX_EVENTS + 20)])
    b.write_state({}, force=True)
    again = PanelBridge(tmp_path)
    assert len(again.events) == MAX_EVENTS
    assert again.events[-1]["message"] == f"#{MAX_EVENTS + 19}"


def test_requests_are_run_answered_and_removed(tmp_path):
    calls = []
    b = PanelBridge(tmp_path)
    _request(tmp_path, "r1", action="restart", bot="bot1", created=time.time())
    done = b.handle_requests(lambda a, n: (calls.append((a, n)) or (True, "Restarting…")), ["bot1"])
    assert calls == [("restart", "bot1")]
    assert done == [("restart", "bot1", True, "Restarting…")]
    assert _response(tmp_path, "r1") == {"ok": True, "message": "Restarting…", "ts": _response(tmp_path, "r1")["ts"]}
    assert not list((tmp_path / ".requests").iterdir())


def test_unknown_bot_bad_action_and_expired_requests_are_refused(tmp_path):
    b = PanelBridge(tmp_path)
    _request(tmp_path, "a", action="start", bot="nope")
    _request(tmp_path, "b", action="delete", bot="bot1")
    _request(tmp_path, "c", action="start", bot="bot1", created=time.time() - 3600)
    called = []
    b.handle_requests(lambda a, n: called.append(n) or (True, ""), ["bot1"])
    assert called == []
    assert "Unknown bot" in _response(tmp_path, "a")["message"]
    assert "Unknown action" in _response(tmp_path, "b")["message"]
    assert "expired" in _response(tmp_path, "c")["message"]


def test_bad_files_and_handler_errors_never_raise(tmp_path):
    b = PanelBridge(tmp_path)
    (tmp_path / ".requests").mkdir()
    (tmp_path / ".requests" / "junk.json").write_text("{not json", encoding="utf-8")
    _request(tmp_path, "boom", action="stop", bot="bot1")

    def handler(action, name):
        raise RuntimeError("kaboom")

    b.handle_requests(handler, ["bot1"])
    assert _response(tmp_path, "junk")["ok"] is False
    assert "kaboom" in _response(tmp_path, "boom")["message"]


def test_app_snapshot_rounds_cpu_and_keeps_paths(tmp_path):
    spec = SimpleNamespace(restart_limit=10, restart_policy="on-failure", entry="main.py")
    snap = app_snapshot("bot1", spec, {"state": "running", "pid": 42, "last_start_ts": 1.0,
                                       "last_exit_code": None, "restarts": 2}, (3.14159, 2048), tmp_path)
    assert snap["cpu_percent"] == 3.1 and snap["memory_bytes"] == 2048
    assert snap["dir"] == str(tmp_path) and snap["restart_limit"] == 10
    assert app_snapshot("b", spec, {"state": "stopped"}, None, tmp_path)["cpu_percent"] is None
