"""Helper for apps and bots run by Inferni App Manager.

    from inferni_sdk import InferniApp

    with InferniApp() as bot:                # writes status "starting", then "stopped"/"error" on exit
        token = bot.env("API_TOKEN", required=True)
        bot.status(bot="running")
        while bot.sleep(5):                # returns False once the panel asks the bot to stop
            bot.log.info("working…")
            bot.status(jobs_done=42)       # shows up as status lights in the panel's Health tab

The panel adds this folder to PYTHONPATH, so `import inferni_sdk` just works for
bots it starts. It also works when you run a bot by itself (stop with Ctrl+C).

How stopping works: the panel creates a `.stop_request` file in the bot's folder and
(when it can) sends Ctrl+Break / SIGTERM. Either one sets `bot.stop_event`, runs your
`on_stop` callbacks and, by default, raises KeyboardInterrupt in the main thread so
plain loops end. For asyncio bots (e.g. discord.py) pass `interrupt_main=False` and
close your client from an `on_stop` callback instead.
"""
from __future__ import annotations

import _thread
import json
import logging
import os
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

__all__ = ["InferniApp", "BotSuite"]

_LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
INTERRUPT_GRACE_SEC = 1.5


def _default_dir() -> Path:
    if os.environ.get("BOT_SUITE_DIR"):
        return Path(os.environ["BOT_SUITE_DIR"])
    main = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    return main.parent if main and main.exists() else Path.cwd()


class InferniApp:
    def __init__(self, name: Optional[str] = None, *, interrupt_main: bool = True,
                 status_file: str = "status.json", stop_poll_sec: float = 0.5,
                 log_level: int = logging.INFO) -> None:
        self.dir = _default_dir()
        self.name = name or os.environ.get("BOT_SUITE_NAME") or self.dir.name
        self.under_panel = os.environ.get("BOT_SUITE") == "1"
        self.status_path = self.dir / status_file
        self.stop_file = Path(os.environ.get("BOT_SUITE_STOP_FILE") or self.dir / ".stop_request")
        self.stop_event = threading.Event()
        self.started_at = time.time()

        self._interrupt_main = interrupt_main
        self._stop_poll = stop_poll_sec
        self._callbacks: List[Callable[[], Any]] = []
        self._state: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self._watcher: Optional[threading.Thread] = None
        self._heartbeat: Optional[threading.Thread] = None

        logging.basicConfig(level=log_level, format=_LOG_FORMAT, datefmt=_DATE_FORMAT, stream=sys.stdout)
        self.log = logging.getLogger(self.name)

        self._exited = threading.Event()
        # When run by hand, a request left over from an earlier crash must not stop us at once.
        # (Under the panel, the panel clears it before starting us; deleting it here could
        # swallow a Stop pressed while we were still starting up.)
        if not self.under_panel:
            try:
                self.stop_file.unlink(missing_ok=True)
            except OSError:
                pass
        self._install_signal_handlers()

    # ------------------------------------------------------------ status
    def status(self, **fields: Any) -> None:
        """Merge fields into status.json (written atomically). Nested dicts are fine."""
        with self._lock:
            self._state.update(fields)
            self._state["uptime_s"] = int(time.time() - self.started_at)
            self._state["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            data = dict(self._state)
            tmp = self.status_path.with_name(self.status_path.name + ".tmp")
            try:
                tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
                os.replace(tmp, self.status_path)
            except OSError as e:
                self.log.warning("could not write %s: %s", self.status_path.name, e)

    def heartbeat(self) -> None:
        """Refresh status.json without changing anything (keeps the panel's watchdog happy)."""
        self.status()

    def start_heartbeat(self, every_sec: float = 5.0) -> None:
        """Refresh status.json from a background thread until the bot stops."""
        def run() -> None:
            while not self.stop_event.wait(every_sec):
                self.heartbeat()
        self._heartbeat = threading.Thread(target=run, name="inferni-heartbeat", daemon=True)
        self._heartbeat.start()

    def set_error(self, error: Any) -> None:
        self.status(bot="error", last_error=str(error))

    # ------------------------------------------------------------ config
    def env(self, key: str, default: Optional[str] = None, required: bool = False) -> Optional[str]:
        """Read a setting (from the bot's .env via the panel, or the environment)."""
        value = os.environ.get(key, default)
        if required and not value:
            msg = (f"{key} is not set. Add it to {self.dir / '.env'} "
                   f"(in the panel: Settings tab → Environment).")
            self.log.error(msg)
            self.status(bot="error", last_error=msg)
            raise SystemExit(2)
        return value

    # ------------------------------------------------------------ stopping
    @property
    def should_stop(self) -> bool:
        return self.stop_event.is_set()

    def on_stop(self, callback: Callable[[], Any]) -> Callable[[], Any]:
        """Register a function to call (once) when a stop is requested. Usable as a decorator."""
        self._callbacks.append(callback)
        return callback

    def sleep(self, seconds: float) -> bool:
        """Sleep, waking early on a stop request. Returns False if the bot should stop."""
        return not self.stop_event.wait(seconds)

    def request_stop(self) -> None:
        """Ask the bot to stop from your own code (no interrupt; loops see should_stop)."""
        self._trigger_stop(from_signal=False, source="the bot itself", interrupt=False)

    def _trigger_stop(self, from_signal: bool, source: str = "", interrupt: bool = True) -> None:
        if self.stop_event.is_set():
            return
        self.stop_event.set()
        self.log.info("stop requested by %s", source or ("signal" if from_signal else "control panel"))
        for cb in self._callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001
                self.log.exception("on_stop callback failed")
        if self._interrupt_main and interrupt and not from_signal:
            # Give loops using bot.sleep() / bot.should_stop a moment to finish on their own;
            # only interrupt the main thread if it's stuck in something else.
            if not self._exited.wait(INTERRUPT_GRACE_SEC):
                _thread.interrupt_main()

    def _install_signal_handlers(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return

        def handler(signum, frame):
            self._trigger_stop(from_signal=True)
            if self._interrupt_main:
                raise KeyboardInterrupt

        for name in ("SIGTERM", "SIGBREAK"):
            if hasattr(signal, name):
                try:
                    signal.signal(getattr(signal, name), handler)
                except (ValueError, OSError):
                    pass

    def _watch_stop_file(self) -> None:
        while not self.stop_event.wait(self._stop_poll):
            if self.stop_file.exists():
                self._trigger_stop(from_signal=False)
                return

    # ------------------------------------------------------------ context manager
    def __enter__(self) -> "InferniApp":
        self.log.info("%s starting%s", self.name, "" if self.under_panel else " (standalone)")
        self.status(bot="starting", last_error=None)
        self._watcher = threading.Thread(target=self._watch_stop_file, name="inferni-stop", daemon=True)
        self._watcher.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        clean = exc_type is None or issubclass(exc_type, KeyboardInterrupt) or (
            exc_type is SystemExit and exc.code in (0, None))
        if clean:
            self.status(bot="stopped")
            self.log.info("%s stopped", self.name)
        elif exc_type is SystemExit:
            self.log.info("%s exiting with code %s", self.name, exc.code)
            if self._state.get("bot") != "error":
                self.status(bot="error", last_error=f"exit code {exc.code}")
        else:
            # Python prints the full traceback right after this (exit code 1).
            self.log.error("%s crashed: %s: %s", self.name, exc_type.__name__, exc)
            self.status(bot="error", last_error=f"{exc_type.__name__}: {exc}")
        self._exited.set()
        self.stop_event.set()
        if exc_type is not None and issubclass(exc_type, KeyboardInterrupt):
            return True  # a requested stop is a clean exit (exit code 0)
        return False


# Old name, kept so bots written for Bot Suite keep working.
BotSuite = InferniApp
