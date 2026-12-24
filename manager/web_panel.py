"""A small web page on this PC to see and control the apps (and AMP instances, see manager/amp.py).

Off until ``.web_panel.json`` holds a port and a password hash. App Manager's own Open web page button
writes it with a random password nobody knows, and signs the browser in with a link that works once;
``setup_web_panel.py`` sets a password you choose.
It listens on 127.0.0.1 only. The web threads never touch the window or the processes: they read
the state file of manager/bridge.py and drop requests there, exactly like Inferni MCP does.
"""
from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import secrets
import subprocess
import threading
import time
import uuid
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from manager.amp import AmpClient
from manager.bridge import ACTIONS, REQUEST_DIR, RESPONSE_DIR, STATE_FILE, _write_json_atomic
from manager.process_manager import LOG_FILE
from manager.web_page import CSS, HTML, JS

CONFIG_FILE = ".web_panel.json"
ACTION_LOG = ".web_actions.log"
ACTION_LOG_MAX = 1_000_000
HOST = "127.0.0.1"
DEFAULT_PORT = 8795
COOKIE = "inferni_panel"
SESSION_S = 12 * 3600
LINK_S = 60.0
SESSION_COOKIE = f"{COOKIE}={{}}; Path=/; HttpOnly; SameSite=Strict; Max-Age={SESSION_S}"
MAX_BODY = 4096
MAX_FAILS = 5
LOCK_S = 60.0
STALE_S = 15.0
ANSWER_WAIT_S = 20.0
LOG_TAIL = 64 * 1024
MIN_PASSWORD = 10


def hash_password(password: str, salt: Optional[str] = None) -> Dict[str, str]:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
    return {"salt": salt, "hash": digest.hex()}


def save_private(path: Path, data: dict) -> None:
    """Write a file only this Windows user and the system can read."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("", encoding="utf-8")
    if os.name == "nt":
        user = f"{os.environ.get('USERDOMAIN', '.')}\\{getpass.getuser()}"
        done = subprocess.run(["icacls", str(tmp), "/inheritance:r", "/grant:r", f"{user}:F", "*S-1-5-18:F"],
                              capture_output=True,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        if done.returncode:
            tmp.unlink()
            raise OSError(f"Could not protect {path.name}")
    else:
        tmp.chmod(0o600)
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def mask(text: str, values: Iterable[str]) -> str:
    """Hide the app's own secrets, should it print them. Short values would hide ordinary words."""
    for value in sorted({v for v in values if len(v) >= 6}, key=len, reverse=True):
        text = text.replace(value, "••••••")
    return text


class WebPanel:
    def __init__(self, root: Path, secrets_for: Callable[[str], Iterable[str]] = lambda name: ()) -> None:
        self.root = root
        self.config_path = root / CONFIG_FILE
        self.secrets_for = secrets_for
        self.amp = AmpClient(root)
        self.port = 0
        self._server: Optional[ThreadingHTTPServer] = None
        self._tried: Optional[int] = None
        self._sessions: Dict[str, Tuple[float, str]] = {}  # token -> (ends, salt of the password used)
        self._links: Dict[str, float] = {}  # one-time key -> ends
        self._fails: List[float] = []
        self._lock = threading.Lock()

    # ---- life cycle ----
    def config(self) -> Optional[dict]:
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            port, password = int(data.get("port", DEFAULT_PORT)), data["password"]
            bytes.fromhex(password["salt"]), bytes.fromhex(password["hash"])
            if not 0 <= port <= 65535:
                raise ValueError("port")
            return {"port": port, "password": password}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def ensure(self) -> Optional[Tuple[bool, str]]:
        """Start once the set-up file is there. Returns (ok, message) only when something happened."""
        if self._server is not None:
            return None
        try:
            stamp = self.config_path.stat().st_mtime_ns
        except OSError:
            return None
        if stamp == self._tried:
            return None
        self._tried = stamp
        config = self.config()
        if config is None:
            return False, f"Web panel: {CONFIG_FILE} is not valid. Run setup_web_panel.py again."
        try:
            server = _Server((HOST, config["port"]), _Handler)
        except OSError as e:
            return False, f"Web panel could not use port {config['port']}: {e}"
        server.panel = self
        self._server, self.port = server, server.server_address[1]
        threading.Thread(target=server.serve_forever, name="web-panel", daemon=True).start()
        return True, f"Web panel: http://{HOST}:{self.port}"

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    # ---- login ----
    def sign_in(self, password: str) -> Tuple[Optional[str], str]:
        config = self.config()
        if config is None:
            return None, "The web panel is not set up"
        with self._lock:  # also keeps guesses one at a time
            now = time.time()
            self._fails = [t for t in self._fails if now - t < LOCK_S]
            if len(self._fails) >= MAX_FAILS:
                return None, "Too many wrong passwords. Wait a minute."
            saved = config["password"]
            if not hmac.compare_digest(hash_password(password, saved["salt"])["hash"], saved["hash"]):
                self._fails.append(now)
                return None, "Wrong password"
            self._fails.clear()
            return self._new_session(now, saved["salt"]), "Signed in"

    def _new_session(self, now: float, salt: str) -> str:
        """Call with the lock held."""
        self._sessions = {t: s for t, s in self._sessions.items() if s[0] > now}
        token = secrets.token_urlsafe(32)
        self._sessions[token] = (now + SESSION_S, salt)
        return token

    def open_link(self) -> str:
        """For App Manager's own window: an address that signs the browser in once, within a minute."""
        if not self.config_path.exists():
            save_private(self.config_path, {"port": DEFAULT_PORT, "password": hash_password(secrets.token_urlsafe(32))})
        if self._server is None:
            self._tried = None  # the port may be free by now
            started = self.ensure()
            if started and not started[0]:
                raise OSError(started[1])
        key, now = secrets.token_urlsafe(32), time.time()
        with self._lock:
            self._links = {k: ends for k, ends in self._links.items() if ends > now}
            self._links[key] = now + LINK_S
        return f"http://{HOST}:{self.port}/open?key={key}"

    def use_link(self, key: str) -> Optional[str]:
        config, now = self.config(), time.time()
        with self._lock:
            if config is None or self._links.pop(key, 0.0) < now:
                return None
            return self._new_session(now, config["password"]["salt"])

    def signed_in(self, token: str) -> bool:
        config = self.config()
        with self._lock:
            ends, salt = self._sessions.get(token, (0.0, ""))
        return config is not None and time.time() < ends and salt == config["password"]["salt"]

    def sign_out(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    # ---- apps ----
    def _state(self) -> dict:
        for _ in range(3):  # the panel may be replacing the file right now
            try:
                data = json.loads((self.root / STATE_FILE).read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                time.sleep(0.05)
        return {}

    def overview(self) -> dict:
        data = self._state()
        keep = ("state", "started", "restarts", "last_exit_code", "cpu_percent", "memory_bytes")
        apps = [{"name": name, **{k: app.get(k) for k in keep}} for name, app in (data.get("apps") or {}).items()]
        events, hidden = [], {}  # type: ignore[var-annotated]
        for ev in (data.get("events") or [])[-30:]:
            bot = str(ev.get("bot"))
            if bot not in hidden:
                hidden[bot] = list(self.secrets_for(bot))
            events.append({**ev, "message": mask(str(ev.get("message", "")), hidden[bot])})
        alive = not data.get("closed") and time.time() - float(data.get("updated") or 0) < STALE_S
        return {"alive": alive, "now": time.time(), "apps": sorted(apps, key=lambda a: a["name"].lower()),
                "events": events[::-1]}

    def act(self, action: str, name: str) -> Tuple[bool, str]:
        """Ask the panel through its request folder and wait for the answer."""
        if action not in ACTIONS:
            return False, "Unknown action"
        if name not in (self._state().get("apps") or {}):
            return False, "Unknown app"
        req_id = "web-" + uuid.uuid4().hex
        request = self.root / REQUEST_DIR / f"{req_id}.json"
        response = self.root / RESPONSE_DIR / f"{req_id}.json"
        try:
            request.parent.mkdir(exist_ok=True)
            _write_json_atomic(request, {"action": action, "bot": name, "created": time.time()})
        except OSError as e:
            return False, f"Could not reach the panel: {e}"
        end = time.time() + ANSWER_WAIT_S
        while time.time() < end:
            try:
                answer = json.loads(response.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(0.1)
                continue
            try:
                response.unlink()
            except OSError:
                pass
            return bool(answer.get("ok")), str(answer.get("message", ""))
        try:
            request.unlink()  # not picked up: don't let it run later
        except OSError:
            return False, "No answer yet. Check the state before trying again."
        return False, "The panel did not answer"

    def log(self, name: str) -> Optional[str]:
        app = (self._state().get("apps") or {}).get(name)
        if app is None:
            return None
        try:
            with open(Path(app["dir"]) / LOG_FILE, "rb") as f:
                size = f.seek(0, 2)
                f.seek(max(0, size - LOG_TAIL))
                data = f.read()
        except OSError:
            return ""
        if size > LOG_TAIL:
            data = data.split(b"\n", 1)[-1]
        return mask(data.decode("utf-8", errors="replace"), self.secrets_for(name))

    def note(self, line: str) -> None:
        """Who pressed what, in .web_actions.log."""
        path = self.root / ACTION_LOG
        with self._lock:
            try:
                if path.exists() and path.stat().st_size > ACTION_LOG_MAX:
                    path.replace(path.with_name(ACTION_LOG + ".1"))
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(line.split())}\n")
            except OSError:
                pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows, reuse would let two programs share the port
    panel: WebPanel

    def handle_error(self, request, client_address) -> None:  # a closed browser tab is no error
        pass


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    server_version = "InferniAppManager"
    sys_version = ""
    timeout = 15

    def log_message(self, *args) -> None:
        pass

    def _send(self, code: int, body: bytes, kind: str, cookie: Optional[str] = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
                         "frame-ancestors 'none'")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: dict, code: int = 200, cookie: Optional[str] = None) -> None:
        self._send(code, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8", cookie)

    def _own_host(self) -> bool:
        """Only our own address, so another site can't reach us through its own domain name."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _token(self) -> str:
        try:
            morsel = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        return morsel.value if morsel else ""

    def do_GET(self) -> None:
        if not self._own_host():
            return self._json({"error": "Wrong address"}, 403)
        url, panel = urlsplit(self.path), self.server.panel
        pages = {"/": (HTML, "text/html"), "/app.js": (JS, "text/javascript"), "/style.css": (CSS, "text/css")}
        if url.path in pages:
            text, kind = pages[url.path]
            return self._send(200, text.encode("utf-8"), f"{kind}; charset=utf-8")
        if url.path == "/open":
            new = panel.use_link(parse_qs(url.query).get("key", [""])[0])
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if new:
                self.send_header("Set-Cookie", SESSION_COOKIE.format(new))
            return self.end_headers()
        if not panel.signed_in(self._token()):
            return self._json({"error": "Sign in first"}, 401)
        if url.path == "/api/apps":
            return self._json(panel.overview())
        if url.path == "/api/amp":
            return self._json(panel.amp.look())
        if url.path == "/api/log":
            text = panel.log(parse_qs(url.query).get("name", [""])[0])
            return self._json({"error": "Unknown app"}, 404) if text is None else self._json({"text": text})
        self._json({"error": "Not found"}, 404)

    def do_POST(self) -> None:
        if not self._own_host() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self._json({"error": "Wrong address"}, 403)
        if self.headers.get_content_type() != "application/json":
            return self._json({"error": "JSON only"}, 415)
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 <= length <= MAX_BODY:
                return self._json({"error": "Too big"}, 413)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("not an object")
        except ValueError:
            return self._json({"error": "Bad request"}, 400)
        panel, token = self.server.panel, self._token()
        if self.path == "/api/login":
            new, message = panel.sign_in(str(body.get("password", "")))
            panel.note(f"login: {message}")
            if new is None:
                return self._json({"error": message}, 403)
            return self._json({"ok": True}, cookie=SESSION_COOKIE.format(new))
        if not panel.signed_in(token):
            return self._json({"error": "Sign in first"}, 401)
        if self.path == "/api/logout":
            panel.sign_out(token)
            return self._json({"ok": True}, cookie=f"{COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
        if self.path == "/api/action":
            kind, action, name = (str(body.get(k, "")) for k in ("kind", "action", "name"))
            if kind not in ("app", "amp"):
                return self._json({"error": "Unknown kind"}, 400)
            ok, message = (panel.act if kind == "app" else panel.amp.act)(action, name)
            panel.note(f"{kind} {action} {name}: {'ok' if ok else 'failed'}, {message}")
            return self._json({"ok": ok, "message": message})
        self._json({"error": "Not found"}, 404)
