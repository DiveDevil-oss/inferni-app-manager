"""Shows and controls the instances of an AMP panel (CubeCoders) next to the local apps.

The login lives only in ``.amp_login.json`` (git-ignored), written by ``setup_web_panel.py``:
``{"url": "https://amp.example.com/", "user": "...", "password": "...", "control": ["Instance01"]}``.
Every instance the AMP user may see is shown. Only the ones named in ``control`` can be started,
stopped or restarted from here; the check is made here, not in the web page.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

LOGIN_FILE = ".amp_login.json"
CACHE_S = 5.0
REFUSED_WAIT_S = 3600.0  # wrong logins in a row could lock the AMP user
TIMEOUT_S = 15.0
CALLS = {"start": "ADSModule/StartInstance", "stop": "ADSModule/StopInstance",
         "restart": "ADSModule/RestartInstance"}
STATES = {0: "stopped", 5: "starting", 7: "starting", 10: "starting", 20: "running", 30: "restarting",
          40: "stopping", 45: "sleeping", 50: "sleeping", 60: "waiting", 70: "installing", 75: "updating",
          80: "waiting for input", 100: "failed", 200: "suspended", 250: "maintenance"}


class Refused(Exception):
    """AMP answered, but did not accept the login or the call."""


def api_url(url: str) -> str:
    """The API address of a panel. Plain http is only accepted on this PC: the password goes over it."""
    url = url.strip()
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("The AMP address must start with https://")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("The AMP address must use https:// unless AMP runs on this PC")
    base = url.rstrip("/")
    return (base if base.lower().endswith("/api") else base + "/API") + "/"


def tidy(targets: List[dict], control: List[str]) -> List[dict]:
    """Only what the page needs. Addresses and settings stay out."""
    found = []
    for target in targets:
        for item in target.get("AvailableInstances") or []:
            name = item.get("InstanceName")
            if not name:
                continue
            metrics = item.get("Metrics") or {}
            memory = (metrics.get("Memory Usage") or {}).get("RawValue")
            users = metrics.get("Active Users") or {}
            running = bool(item.get("Running"))
            found.append({
                "name": name,
                "title": item.get("FriendlyName") or name,
                "state": STATES.get(item.get("AppState"), "unknown") if running else "stopped",
                "memory_bytes": int(memory * 1048576) if running and memory else None,
                "users": f"{users.get('RawValue', 0)} of {users['MaxValue']}" if users.get("MaxValue") else None,
                "can_control": name in control,
            })
    return sorted(found, key=lambda i: str(i["title"]).lower())


class AmpClient:
    def __init__(self, root: Path) -> None:
        self.path = root / LOGIN_FILE
        self._lock = threading.Lock()
        self._session: Optional[str] = None
        self._stamp: Optional[int] = None
        self._refused_until = 0.0
        self._next_look = 0.0
        self._answer: Dict[str, object] = {}

    def _login(self) -> Optional[dict]:
        """The saved login, or None when AMP is not set up. A changed file starts afresh."""
        try:
            stamp = self.path.stat().st_mtime_ns
            data = json.loads(self.path.read_text(encoding="utf-8"))
            login = {"url": api_url(data["url"]), "user": str(data["user"]), "password": str(data["password"]),
                     "control": [str(n) for n in data.get("control") or []]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
        if stamp != self._stamp:
            self._stamp, self._session = stamp, None
            self._refused_until = self._next_look = 0.0
        return login

    @staticmethod
    def _ask(login: dict, call: str, values: dict) -> object:
        request = urllib.request.Request(login["url"] + call, json.dumps(values).encode("utf-8"), {
            "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "InferniAppManager"})
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as answer:
            data = json.load(answer)
        if isinstance(data, dict) and "result" in data and len(data) == 1:
            data = data["result"]
        if isinstance(data, dict) and data.get("Title") and "StackTrace" in data:
            raise Refused(str(data.get("Message") or data["Title"]))
        return data

    def _call(self, login: dict, call: str, **values: object) -> object:
        """Make a call, signing in first when needed and once more when the session has run out."""
        if time.time() < self._refused_until:
            raise Refused("AMP refused the login. Run setup_web_panel.py again.")
        if self._session:
            try:
                return self._ask(login, call, {**values, "SESSIONID": self._session})
            except Refused:
                self._session = None
        answer = self._ask(login, "Core/Login", {"username": login["user"], "password": login["password"],
                                                 "token": "", "rememberMe": False})
        if not isinstance(answer, dict) or not answer.get("success") or not answer.get("sessionID"):
            self._refused_until = time.time() + REFUSED_WAIT_S
            raise Refused("AMP refused the login. Run setup_web_panel.py again.")
        self._session = answer["sessionID"]
        return self._ask(login, call, {**values, "SESSIONID": self._session})

    def look(self) -> Dict[str, object]:
        """{"set_up", "problem", "instances"}; asked from AMP at most every CACHE_S seconds."""
        with self._lock:
            login = self._login()
            if login is None:
                problem = "The AMP login file is not valid. Run setup_web_panel.py again." if self.path.exists() else None
                return {"set_up": self.path.exists(), "problem": problem, "instances": []}
            if time.time() < self._next_look:
                return self._answer
            problem, instances = None, []
            try:
                targets = self._call(login, "ADSModule/GetInstances")
                if not isinstance(targets, list):
                    raise Refused("This AMP user may not see the instance list")
                instances = tidy(targets, login["control"])
            except Refused as e:
                problem = str(e)
            except Exception:  # no answer, or one that makes no sense
                problem = "AMP did not answer"
            self._answer = {"set_up": True, "problem": problem, "instances": instances}
            self._next_look = time.time() + CACHE_S
            return self._answer

    def act(self, action: str, name: str) -> Tuple[bool, str]:
        if action not in CALLS:
            return False, "Unknown action"
        with self._lock:
            login = self._login()
            if login is None:
                return False, "AMP is not set up"
            if name not in login["control"]:
                return False, f"{name} is view-only here"
            try:
                result = self._call(login, CALLS[action], InstanceName=name)
            except Refused as e:
                return False, f"AMP said no: {e}"
            except Exception:
                return False, "AMP did not answer. Check the state before trying again."
            finally:
                self._next_look = 0.0
            if isinstance(result, dict) and result.get("Status") is False:
                return False, f"AMP said no: {result.get('Reason') or 'no reason given'}"
            return True, f"AMP accepted: {action}"
