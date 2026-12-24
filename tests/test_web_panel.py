"""The web panel: login, address checks, app control through the bridge, and AMP."""
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from manager.amp import LOGIN_FILE, AmpClient, api_url
from manager.bridge import PanelBridge
from manager.web_panel import ACTION_LOG, CONFIG_FILE, WebPanel, hash_password

PASSWORD = "correct horse battery"


class Client:
    def __init__(self, port):
        self.base, self.cookie = f"http://127.0.0.1:{port}", ""

    def __call__(self, path, body=None, **headers):
        if body is not None:
            headers = {"Content-Type": "application/json", "Origin": self.base, **headers}
            body = json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, body, {"Cookie": self.cookie, **headers})
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                if answer.headers.get("Set-Cookie"):
                    self.cookie_line = answer.headers["Set-Cookie"]
                    self.cookie = self.cookie_line.split(";")[0]
                raw = answer.read()
                return answer.status, json.loads(raw) if path.startswith("/api") else raw.decode()
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


@pytest.fixture
def web(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / "bot.log").write_text("hello\ntoken is s3cret-token\n", encoding="utf-8")
    bridge = PanelBridge(tmp_path)
    bridge.write_state({"demo": {"state": "running", "dir": str(app), "pid": 1}}, force=True)
    (tmp_path / CONFIG_FILE).write_text(json.dumps({"port": 0, "password": hash_password(PASSWORD)}), "utf-8")
    panel = WebPanel(tmp_path, lambda name: ["s3cret-token"])
    assert panel.ensure()[0]
    panel.bridge = bridge
    yield panel
    panel.stop()


@pytest.fixture
def client(web):
    c = Client(web.port)
    assert c("/api/login", {"password": PASSWORD})[0] == 200
    return c


def test_off_until_set_up(tmp_path):
    panel = WebPanel(tmp_path)
    assert panel.ensure() is None
    (tmp_path / CONFIG_FILE).write_text("{}", encoding="utf-8")
    assert panel.ensure()[0] is False
    assert panel.ensure() is None  # says it once


def test_needs_login(web):
    c = Client(web.port)
    assert c("/")[0] == 200
    for path in ("/api/apps", "/api/amp", "/api/log?name=demo"):
        assert c(path)[0] == 401
    assert c("/api/action", {"kind": "app", "action": "stop", "name": "demo"})[0] == 401


def test_open_link_works_once(web):
    path = web.open_link().split(str(web.port), 1)[1]
    c = Client(web.port)
    assert c("/open?key=wrong")[0] == 200 and c("/api/apps")[0] == 401
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    opener.open(c.base + path, timeout=30).read()
    assert opener.open(c.base + "/api/apps", timeout=30).status == 200
    c(path)
    assert c("/api/apps")[0] == 401


def test_old_open_link_is_refused(web, monkeypatch):
    monkeypatch.setattr("manager.web_panel.LINK_S", -1)
    assert web.use_link(web.open_link().split("key=")[1]) is None


def test_open_link_switches_the_panel_on(tmp_path, monkeypatch):
    monkeypatch.setattr("manager.web_panel.DEFAULT_PORT", 0)
    panel = WebPanel(tmp_path)
    try:
        assert panel.use_link(panel.open_link().split("key=")[1])
    finally:
        panel.stop()


def test_wrong_passwords_lock(web):
    c = Client(web.port)
    for _ in range(5):
        assert c("/api/login", {"password": "nope"})[0] == 403
    status, data = c("/api/login", {"password": PASSWORD})
    assert status == 403 and "Wait" in data["error"]


def test_cookie_and_sign_out(client):
    assert "HttpOnly" in client.cookie_line and "SameSite=Strict" in client.cookie_line
    old = client.cookie
    client("/api/logout", {})
    client.cookie = old
    assert client("/api/apps")[0] == 401


def test_new_password_ends_sessions(web, client):
    web.config_path.write_text(json.dumps({"port": 0, "password": hash_password("another password")}), "utf-8")
    assert client("/api/apps")[0] == 401


def test_other_sites_are_refused(client):
    action = {"kind": "app", "action": "stop", "name": "demo"}
    assert client("/api/apps", Host="evil.example")[0] == 403
    assert client("/api/action", action, Origin="https://evil.example")[0] == 403
    assert client("/api/action", action, Origin="")[0] == 403
    assert client("/api/action", action, **{"Content-Type": "text/plain"})[0] == 415


def test_overview_and_log_hide_paths_and_secrets(client):
    status, data = client("/api/apps")
    assert status == 200 and data["alive"] and data["apps"][0]["state"] == "running"
    assert "dir" not in data["apps"][0]
    text = client("/api/log?name=demo")[1]["text"]
    assert "hello" in text and "s3cret" not in text
    assert client("/api/log?name=../demo")[0] == 404


def test_action_goes_through_the_panel(web, client):
    asked = []

    def handler(action, name):
        asked.append((action, name))
        return True, "done"

    def panel_loop():
        end = time.time() + 10
        while not asked and time.time() < end:
            web.bridge.handle_requests(handler, ["demo"])
            time.sleep(0.05)

    loop = threading.Thread(target=panel_loop)
    loop.start()
    assert client("/api/action", {"kind": "app", "action": "restart", "name": "demo"})[1] == {
        "ok": True, "message": "done"}
    loop.join()
    assert asked == [("restart", "demo")]
    assert "app restart demo: ok" in (web.root / ACTION_LOG).read_text("utf-8")
    assert client("/api/action", {"kind": "app", "action": "delete", "name": "demo"})[1]["ok"] is False
    assert client("/api/action", {"kind": "app", "action": "stop", "name": "other"})[1]["ok"] is False


def test_unanswered_request_is_taken_back(web, client, monkeypatch):
    monkeypatch.setattr("manager.web_panel.ANSWER_WAIT_S", 0.3)
    assert client("/api/action", {"kind": "app", "action": "stop", "name": "demo"})[1]["ok"] is False
    assert web.bridge.pending_requests() == []


# ---- AMP ----
class FakeAmp(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        s = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        call = self.path.removeprefix("/API/")
        s.calls.append((call, body.get("InstanceName")))
        if call == "Core/Login":
            good = body["password"] == "good"
            s.session = f"s{len(s.calls)}"
            answer = {"success": good, "sessionID": s.session if good else None}
        elif body.get("SESSIONID") != s.session:
            answer = {"Title": "Unauthorized Access", "Message": "No session", "StackTrace": ""}
        elif call == "ADSModule/GetInstances":
            answer = [{"AvailableInstances": [
                {"InstanceName": "Bot01", "FriendlyName": "Bot", "Running": True, "AppState": 20,
                 "Metrics": {"Memory Usage": {"RawValue": 100}, "Active Users": {"RawValue": 1, "MaxValue": 5}}},
                {"InstanceName": "Site01", "FriendlyName": "Site", "Running": False, "AppState": 0}]}]
        else:
            answer = {"Status": s.accept, "Reason": "" if s.accept else "Busy"}
        raw = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def amp(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAmp)
    server.calls, server.session, server.accept = [], None, True
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def client(password="good"):
        (tmp_path / LOGIN_FILE).write_text(json.dumps({
            "url": f"http://127.0.0.1:{server.server_address[1]}", "user": "u", "password": password,
            "control": ["Bot01"]}), "utf-8")
        return AmpClient(tmp_path)

    client.server = server
    yield client
    server.shutdown()
    server.server_close()


def test_amp_not_set_up(tmp_path):
    client = AmpClient(tmp_path)
    assert client.look() == {"set_up": False, "problem": None, "instances": []}
    assert client.act("stop", "Bot01")[0] is False


def test_amp_list(amp):
    bot, site = amp().look()["instances"]
    assert (bot["state"], bot["memory_bytes"], bot["users"], bot["can_control"]) == (
        "running", 100 * 1048576, "1 of 5", True)
    assert (site["state"], site["can_control"]) == ("stopped", False)


def test_amp_controls_only_the_named_instances(amp):
    client = amp()
    assert client.act("restart", "Bot01")[0]
    assert ("ADSModule/RestartInstance", "Bot01") in amp.server.calls
    before = len(amp.server.calls)
    assert client.act("stop", "Site01") == (False, "Site01 is view-only here")
    assert client.act("delete", "Bot01")[0] is False
    assert len(amp.server.calls) == before
    amp.server.accept = False
    assert client.act("stop", "Bot01") == (False, "AMP said no: Busy")


def test_amp_signs_in_again_when_the_session_ends(amp):
    client = amp()
    assert client.act("start", "Bot01")[0]
    amp.server.session = "gone"
    assert client.act("start", "Bot01")[0]


def test_amp_wrong_password_is_tried_once(amp):
    client = amp("bad")
    assert "refused" in client.look()["problem"]
    client._next_look = 0.0
    client.look()
    client.act("start", "Bot01")
    assert [c for c, _ in amp.server.calls] == ["Core/Login"]


def test_amp_address():
    assert api_url("https://amp.example.com/") == "https://amp.example.com/API/"
    assert api_url("https://amp.example.com/API/") == "https://amp.example.com/API/"
    for bad in ("http://amp.example.com", "amp.example.com", "ftp://x"):
        with pytest.raises(ValueError):
            api_url(bad)
