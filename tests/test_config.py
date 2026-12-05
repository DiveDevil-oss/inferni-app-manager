import json
import sys

from manager.envfile import invalid_lines, mask_env, parse_env
from manager.process_manager import BotSpec, ProcessManager, panel_python
from ui.alerts import Alerter, valid_webhook


# ---------------------------------------------------------------- .env
def test_parse_env_handles_comments_quotes_and_export():
    text = """
# comment
DISCORD_TOKEN=abc.def.ghi
export MODE=prod
QUOTED="hello world"
SINGLE='keep $raw'
INLINE=value # trailing comment
EMPTY=
not a line
1BAD=x
"""
    assert parse_env(text) == {
        "DISCORD_TOKEN": "abc.def.ghi",
        "MODE": "prod",
        "QUOTED": "hello world",
        "SINGLE": "keep $raw",
        "INLINE": "value",
        "EMPTY": "",
    }


def test_invalid_lines_and_masking():
    assert invalid_lines("A=1\n# ok\n\nnope\n2X=3\n") == [4, 5]
    masked = mask_env("TOKEN=supersecretvalue\n# keep comments\nEMPTY=")
    assert "supersecret" not in masked
    assert masked.splitlines()[0].startswith("TOKEN=•")
    assert masked.splitlines()[1] == "# keep comments"
    assert masked.splitlines()[2] == "EMPTY="


# ---------------------------------------------------------------- bots.json
def test_old_path_schema_still_loads():
    spec = BotSpec.from_json("old", {"path": "bots/old/main.py"})
    assert (spec.working_dir, spec.entry) == ("bots/old", "main.py")
    assert spec.python == "" and spec.watchdog_sec == 0 and spec.log_max_mb == 5.0


def test_save_and_load_roundtrip(tmp_path):
    reg = tmp_path / "bots.json"
    pm = ProcessManager(tmp_path)
    spec = BotSpec("a", "bots/a", "main.py", auto_start=True, restart_policy="always", restart_limit=4,
                   restart_backoff_sec=1.5, python="C:/py/python.exe", watchdog_sec=30, log_max_mb=2, log_backups=1)
    pm.save_specs(reg, {"a": spec})
    assert pm.load_specs(reg)["a"] == spec
    assert json.loads(reg.read_text())["a"]["watchdog_sec"] == 30


def test_invalid_entry_is_skipped_and_reported(tmp_path):
    reg = tmp_path / "bots.json"
    reg.write_text(json.dumps({"good": {"working_dir": "x", "entry": "m.py"}, "bad": {"nope": 1}}))
    pm = ProcessManager(tmp_path)
    assert list(pm.load_specs(reg)) == ["good"]
    assert [e.kind for e in pm.tick()] == ["error"]


def test_unknown_restart_policy_falls_back_to_never():
    assert BotSpec.from_json("x", {"working_dir": "x", "entry": "m.py", "restart_policy": "sometimes"}
                             ).restart_policy == "never"


# ---------------------------------------------------------------- python selection
def test_bot_venv_is_preferred(tmp_path):
    pm = ProcessManager(tmp_path)
    spec = BotSpec("v", "bots/v", "main.py")
    venv_py = tmp_path / "bots/v/.venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    venv_py.parent.mkdir(parents=True)
    venv_py.write_text("")
    cmd, desc = pm.resolve_python(spec)
    assert cmd == [str(venv_py)] and ".venv" in desc


def test_missing_custom_python_is_a_clear_error(tmp_path):
    pm = ProcessManager(tmp_path)
    (tmp_path / "bots/c").mkdir(parents=True)
    (tmp_path / "bots/c/main.py").write_text("print(1)")
    reg = tmp_path / "bots.json"
    pm.save_specs(reg, {"c": BotSpec("c", "bots/c", "main.py", python="C:/does/not/exist/python.exe")})
    pm.load_specs(reg)
    ok, msg = pm.start("c")
    assert not ok and "Python not found" in msg


def test_packaged_app_finds_python_on_path(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    found = {"python": None, "python3": None, "py": "C:/Windows/py.exe"}
    monkeypatch.setattr("manager.process_manager.shutil.which", lambda name: found.get(name))
    assert panel_python() == ["C:/Windows/py.exe", "-3"]
    found["python"] = "C:/Users/me/AppData/Local/Microsoft/WindowsApps/python.exe"  # Store stub: skipped
    assert panel_python() == ["C:/Windows/py.exe", "-3"]
    found["python"] = "C:/Python311/python.exe"
    assert panel_python() == ["C:/Python311/python.exe"]


# ---------------------------------------------------------------- alerts
def test_webhook_validation():
    assert valid_webhook("https://discord.com/api/webhooks/123/abc")
    assert not valid_webhook("https://example.com/hook")


def test_alerts_are_rate_limited_per_bot():
    sent = []
    a = Alerter(lambda title, msg: sent.append((title, msg)) or True)
    a.alert("bot1", "crashed")
    a.alert("bot1", "crashed again")  # within a minute: suppressed
    a.alert("bot2", "crashed")
    assert [t for t, _ in sent] == ["Inferni App Manager · bot1", "Inferni App Manager · bot2"]
    a.alert("bot1", "gave up", urgent=True)  # urgent alerts skip the limit
    assert sent[-1] == ("Inferni App Manager · bot1", "gave up")
    sent.pop()
    a.desktop_enabled = False
    a.alert("bot3", "x")
    assert len(sent) == 2


def test_log_classification():
    from ui.control_panel import classify_log
    lines = ["2026-01-01 00:00:00 INFO ok", "WARNING: low disk", "Traceback (most recent call last):",
             '  File "x.py", line 1', "ValueError: boom", "after"]
    assert [tag for _, tag in classify_log(lines)] == ["", "warn", "err", "err", "err", ""]
