"""Lets other programs (such as Inferni MCP) see and control the running panel.

The panel owns the bot processes, so nothing else should start or stop them behind its
back. Instead it shares what it knows through plain files in the project folder:

- ``.panel_state.json``: rewritten every couple of seconds with every bot's state and the
  recent event history (crashes, restarts, ...). It survives a panel restart, so the
  history does too.
- ``.requests/<id>.json``: another program drops ``{"action": "start", "bot": "name"}``
  here. The panel carries it out on its next poll and answers in
  ``.responses/<id>.json`` with ``{"ok": true, "message": "Started PID 1234"}``.

Everything here is UI-free so it can be tested without a window.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple

STATE_FILE = ".panel_state.json"
REQUEST_DIR = ".requests"
RESPONSE_DIR = ".responses"
STATE_VERSION = 1
MAX_EVENTS = 200
WRITE_EVERY_S = 2.0
STALE_REQUEST_S = 60.0        # requests older than this are answered with an error, not run
ACTIONS = ("start", "stop", "restart")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _now_ms() -> float:
    """Current time in seconds, cut (not rounded) to milliseconds so it is never in the future."""
    return time.time_ns() // 1_000_000 / 1000


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


class PanelBridge:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.state_path = root / STATE_FILE
        self.request_dir = root / REQUEST_DIR
        self.response_dir = root / RESPONSE_DIR
        self.events: Deque[dict] = deque(maxlen=MAX_EVENTS)
        self._last_write = 0.0
        self._load_history()

    def _load_history(self) -> None:
        """Keep the event history from the previous panel session."""
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            for ev in data.get("events", [])[-MAX_EVENTS:]:
                if isinstance(ev, dict) and {"ts", "bot", "kind", "message"} <= ev.keys():
                    self.events.append(ev)
        except (OSError, ValueError, AttributeError):
            pass

    def record(self, events: Iterable[object]) -> None:
        """Remember events from ProcessManager.tick() (objects with bot, kind, message)."""
        for ev in events:
            self.events.append({"ts": _now_ms(), "bot": getattr(ev, "bot", ""),
                                "kind": getattr(ev, "kind", ""), "message": getattr(ev, "message", "")})

    def due(self) -> bool:
        """True when the state file should be rewritten (so callers only build a snapshot then)."""
        return time.time() - self._last_write >= WRITE_EVERY_S

    def write_state(self, apps: Dict[str, dict], force: bool = False, closed: bool = False) -> bool:
        """Rewrite the state file (at most every WRITE_EVERY_S unless forced).

        ``closed=True`` is written as the panel quits, so readers know it's gone even if
        Windows later reuses its PID.
        """
        now = time.time()
        if not force and not closed and now - self._last_write < WRITE_EVERY_S:
            return False
        self._last_write = now
        data = {"version": STATE_VERSION, "updated": round(now, 3), "pid": os.getpid(),
                "closed": closed, "apps": apps, "events": list(self.events)}
        try:
            _write_json_atomic(self.state_path, data)
            return True
        except OSError:
            return False

    def pending_requests(self) -> List[Tuple[str, dict]]:
        """(request id, request) for each queued request, oldest first. Bad files are answered and dropped."""
        if not self.request_dir.is_dir():
            return []
        out = []
        for path in sorted(self.request_dir.glob("*.json"), key=lambda p: p.stat().st_mtime):
            req_id = path.stem
            try:
                req = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(req, dict):
                    raise ValueError("not an object")
            except (OSError, ValueError) as e:
                self._drop(path)
                if _ID_RE.match(req_id):
                    self.respond(req_id, False, f"Unreadable request: {e}")
                continue
            out.append((req_id, req))
        return out

    def handle_requests(self, handler: Callable[[str, str], Tuple[bool, str]],
                        known_bots: Iterable[str]) -> List[Tuple[str, str, bool, str]]:
        """Run each queued request through handler(action, bot). Returns what was done."""
        known = set(known_bots)
        done = []
        for req_id, req in self.pending_requests():
            self._drop(self.request_dir / f"{req_id}.json")
            if not _ID_RE.match(req_id):
                continue
            action, bot = req.get("action"), req.get("bot")
            created = req.get("created")
            if isinstance(created, (int, float)) and time.time() - created > STALE_REQUEST_S:
                ok, msg = False, "Request expired before the panel picked it up"
            elif action not in ACTIONS:
                ok, msg = False, f"Unknown action: {action!r}"
            elif bot not in known:
                ok, msg = False, f"Unknown bot: {bot!r}"
            else:
                try:
                    ok, msg = handler(action, bot)
                except Exception as e:  # never let a bad request take the panel down
                    ok, msg = False, f"{type(e).__name__}: {e}"
            self.respond(req_id, ok, msg)
            done.append((str(action), str(bot), ok, msg))
        return done

    def respond(self, req_id: str, ok: bool, message: str) -> None:
        try:
            self.response_dir.mkdir(exist_ok=True)
            _write_json_atomic(self.response_dir / f"{req_id}.json",
                               {"ok": bool(ok), "message": str(message), "ts": _now_ms()})
        except OSError:
            pass
        self._clean_old_responses()

    def _clean_old_responses(self) -> None:
        cutoff = time.time() - 10 * 60
        try:
            for p in self.response_dir.glob("*.json"):
                if p.stat().st_mtime < cutoff:
                    self._drop(p)
        except OSError:
            pass

    @staticmethod
    def _drop(path: Path) -> None:
        try:
            path.unlink()
        except OSError:
            pass


def app_snapshot(name: str, spec: object, status: Dict[str, object],
                 usage: Optional[Tuple[float, int]], bot_dir: Path) -> dict:
    """One bot's entry in the state file."""
    cpu, rss = usage if usage else (None, None)
    return {
        "state": status.get("state"),
        "pid": status.get("pid"),
        "started": status.get("last_start_ts"),
        "last_exit_code": status.get("last_exit_code"),
        "restarts": status.get("restarts"),
        "restart_limit": getattr(spec, "restart_limit", None),
        "restart_policy": getattr(spec, "restart_policy", None),
        "cpu_percent": None if cpu is None else round(float(cpu), 1),
        "memory_bytes": rss,
        "dir": str(bot_dir),
        "entry": getattr(spec, "entry", None),
    }
