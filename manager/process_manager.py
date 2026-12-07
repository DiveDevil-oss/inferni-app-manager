"""Starts, stops and supervises bot processes.

Everything here runs on the UI thread: nothing blocks for long. Stopping a bot
sends the stop request and returns at once; `tick()` (called about once a
second) finishes the stop, force-kills bots that ignore it, restarts crashed
or stuck bots, rotates logs and reports what happened as `Event`s.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

from manager.envfile import load_env_file

try:  # optional: live CPU / memory, and re-attaching to bots after a panel restart
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

# Files inside each bot's folder
STATE_FILE = "status.json"      # written by the bot: its health, shown as status lights
LOG_FILE = "bot.log"            # bot's stdout/stderr
ENV_FILE = ".env"               # secrets/settings handed to the bot as environment variables
STOP_FILE = ".stop_request"     # created by the panel to ask a bot (using the SDK) to shut down
# File in the project root
RUNTIME_FILE = ".runtime.json"  # bots this panel started, so a new panel can re-attach to them

RESTART_POLICIES = ("never", "on-failure", "always")
STOP_TIMEOUT_S = 5.0
ROTATE_CHECK_EVERY_S = 5.0
UNKNOWN_EXIT = -1  # exit code of a re-attached bot is not known to us


class LaunchError(Exception):
    pass


# ---------------------------------------------------------------- python lookup
def _console_python() -> str:
    """python.exe next to the current interpreter.

    If the panel runs under pythonw.exe (no console), bots must still use python.exe:
    pythonw processes can't receive Ctrl+Break, so they could only be hard-killed.
    """
    exe = Path(sys.executable)
    if exe.stem.lower() == "pythonw":
        candidate = exe.with_name("python" + exe.suffix)
        if candidate.exists():
            return str(candidate)
    return sys.executable


def panel_python() -> List[str]:
    """Interpreter for .py bots that don't bring their own."""
    if getattr(sys, "frozen", False):
        # Packaged .exe: sys.executable is the app itself, so find a real Python.
        for name in ("python", "python3"):
            found = shutil.which(name)
            if found and "WindowsApps" not in found:  # skip the Microsoft Store stub
                return [found]
        launcher = shutil.which("py")
        if launcher:
            return [launcher, "-3"]
        raise LaunchError("No Python found on PATH. Install Python, or set a Python for this bot in Settings.")
    return [_console_python()]


VENV_DIRS = (".venv", "venv", "env")


def find_bot_venv(wdir: Path) -> Optional[Path]:
    rel = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
    for d in VENV_DIRS:
        cand = wdir / d / rel
        if cand.exists():
            return cand
    return None


def _has_console() -> bool:
    """True if this process is attached to a Windows console (CTRL_BREAK can be delivered)."""
    if os.name != "nt":
        return True
    import ctypes
    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def _open_append_log(path: Path):
    """Open a log for a child process in true append mode.

    On Windows a normal "ab" handle only appends in *this* process; the child would
    keep writing at its old offset after we truncate the file during rotation.
    FILE_APPEND_DATA makes every write land at the current end of the file.
    """
    if os.name != "nt":
        return open(path, "ab", buffering=0)
    import ctypes
    import msvcrt
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = k32.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    FILE_APPEND_DATA, SYNCHRONIZE, OPEN_ALWAYS, NORMAL = 0x0004, 0x00100000, 4, 0x80
    share = 0x1 | 0x2 | 0x4  # read | write | delete
    handle = create(str(path), FILE_APPEND_DATA | SYNCHRONIZE, share, None, OPEN_ALWAYS, NORMAL, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_APPEND)
    return open(fd, "ab", buffering=0)


# ---------------------------------------------------------------- data types
@dataclass
class UpdateConfig:
    """Opt-in git updates for one app (the "update" block in bots.json)."""
    git: bool = False          # the app's folder is a git clone the panel may update
    branch: str = "main"       # branch to follow; the clone must have it checked out
    remote: str = "origin"
    auto_check_min: int = 0    # check for new commits every N minutes (0 = only when you press Update)
    auto_pull: bool = False    # also install them automatically when a check finds some

    def to_json(self) -> dict:
        return {"git": self.git, "branch": self.branch, "remote": self.remote,
                "auto_check_min": self.auto_check_min, "auto_pull": self.auto_pull}

    @classmethod
    def from_json(cls, cfg: object) -> "UpdateConfig":
        if not isinstance(cfg, dict):
            return cls()
        return cls(git=bool(cfg.get("git", False)),
                   branch=str(cfg.get("branch") or "main"),
                   remote=str(cfg.get("remote") or "origin"),
                   auto_check_min=max(0, int(cfg.get("auto_check_min", 0))),
                   auto_pull=bool(cfg.get("auto_pull", False)))


@dataclass
class BotSpec:
    name: str
    working_dir: str
    entry: str
    auto_start: bool = False
    restart_policy: str = "never"
    restart_limit: int = 10
    restart_backoff_sec: float = 3.0
    python: str = ""          # "" = bot's own .venv if it has one, else the panel's Python
    watchdog_sec: int = 0     # restart if status.json isn't updated for this long (0 = off)
    log_max_mb: float = 5.0   # rotate bot.log when it grows past this (0 = never)
    log_backups: int = 3      # keep bot.log.1 … bot.log.N
    update: UpdateConfig = field(default_factory=UpdateConfig)

    @property
    def entry_path(self) -> str:
        return (Path(self.working_dir) / self.entry).as_posix()

    def to_json(self) -> dict:
        return {
            "working_dir": self.working_dir,
            "entry": self.entry,
            "auto_start": self.auto_start,
            "restart_policy": self.restart_policy,
            "restart_limit": self.restart_limit,
            "restart_backoff_sec": self.restart_backoff_sec,
            "python": self.python,
            "watchdog_sec": self.watchdog_sec,
            "log_max_mb": self.log_max_mb,
            "log_backups": self.log_backups,
            **({"update": self.update.to_json()} if self.update.git else {}),
        }

    @classmethod
    def from_json(cls, name: str, cfg: dict) -> "BotSpec":
        # Old schema used a single "path" (relative to project root); new schema
        # uses "working_dir" + "entry" (entry relative to working_dir).
        if "entry" in cfg:
            wdir = str(cfg.get("working_dir") or ".")
            entry = str(cfg["entry"])
        else:
            path = Path(str(cfg["path"]))
            wdir = str(cfg.get("working_dir") or path.parent.as_posix())
            try:
                entry = path.relative_to(wdir).as_posix()
            except ValueError:
                entry = os.path.relpath(path, wdir).replace("\\", "/")
        policy = str(cfg.get("restart_policy", "never"))
        if policy not in RESTART_POLICIES:
            policy = "never"
        return cls(
            name=name,
            working_dir=Path(wdir).as_posix(),
            entry=entry,
            auto_start=bool(cfg.get("auto_start", False)),
            restart_policy=policy,
            restart_limit=int(cfg.get("restart_limit", 10)),
            restart_backoff_sec=float(cfg.get("restart_backoff_sec", 3.0)),
            python=str(cfg.get("python") or ""),
            watchdog_sec=int(cfg.get("watchdog_sec", 0)),
            log_max_mb=float(cfg.get("log_max_mb", 5.0)),
            log_backups=int(cfg.get("log_backups", 3)),
            update=UpdateConfig.from_json(cfg.get("update")),
        )


@dataclass
class Event:
    bot: str
    kind: str     # started | stopped | exited | crashed | restarting | gave_up | stuck | killed | adopted | error
                  # | update_available | updated
    message: str

    @property
    def is_problem(self) -> bool:
        return self.kind in ("crashed", "gave_up", "stuck", "killed", "error")

    def __str__(self) -> str:
        return self.message


class AdoptedProcess:
    """A bot started by an earlier panel session, wrapped to look like a Popen."""

    def __init__(self, ps_proc) -> None:
        self._ps = ps_proc
        self.pid = ps_proc.pid
        self.returncode: Optional[int] = None

    def poll(self) -> Optional[int]:
        if self.returncode is None:
            try:
                alive = self._ps.is_running() and self._ps.status() != psutil.STATUS_ZOMBIE
            except psutil.Error:
                alive = False
            if not alive:
                self.returncode = UNKNOWN_EXIT
        return self.returncode

    def wait(self, timeout: Optional[float] = None) -> Optional[int]:
        try:
            self._ps.wait(timeout)
        except psutil.TimeoutExpired:
            raise subprocess.TimeoutExpired(str(self.pid), timeout or 0)
        except psutil.Error:
            pass
        return self.poll()

    def kill(self) -> None:
        try:
            self._ps.kill()
        except psutil.Error:
            pass


Proc = Union[subprocess.Popen, AdoptedProcess]


@dataclass
class BotRuntime:
    spec: BotSpec
    proc: Optional[Proc] = None
    log_handle: Optional[object] = None
    last_start_ts: Optional[float] = None
    last_exit_code: Optional[int] = None
    restarts: int = 0
    stopped_by_user: bool = True
    next_restart_ts: Optional[float] = None
    stop_deadline: Optional[float] = None   # set while a stop is in progress
    start_after_stop: bool = False          # restart = stop, then start when it has exited
    adopted: bool = False
    python_used: str = ""
    watchdog_gave_up: bool = False
    last_rotate_check: float = 0.0
    create_time: Optional[float] = None

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def pid(self) -> Optional[int]:
        return self.proc.pid if self.is_running() else None  # type: ignore[union-attr]


# ---------------------------------------------------------------- manager
class ProcessManager:
    def __init__(self, project_root: Path, sdk_dir: Optional[Path] = None) -> None:
        self.root = project_root
        self.sdk_dir = sdk_dir or project_root / "sdk"
        self.runtime: Dict[str, BotRuntime] = {}
        self._ps_cache: Dict[int, object] = {}
        self._events: List[Event] = []

    # ---------- helpers ----------
    def bot_dir(self, spec: BotSpec) -> Path:
        """Working dir may be relative to the project root or absolute."""
        return (self.root / spec.working_dir).resolve()

    def entry_exists(self, bot_name: str) -> bool:
        rt = self.runtime.get(bot_name)
        return bool(rt) and (self.bot_dir(rt.spec) / rt.spec.entry).exists()

    def _emit(self, bot: str, kind: str, message: str) -> None:
        self._events.append(Event(bot, kind, message))

    def emit(self, bot: str, kind: str, message: str) -> None:
        """Report something from outside the manager (e.g. a git update); returned by the next tick()."""
        self._emit(bot, kind, message)

    def resolve_python(self, spec: BotSpec) -> Tuple[List[str], str]:
        """(command prefix, human description) for running a .py bot."""
        wdir = self.bot_dir(spec)
        if spec.python:
            p = Path(spec.python)
            if not p.is_absolute():
                p = (wdir / p).resolve()
            if not p.exists():
                raise LaunchError(f"Python not found: {spec.python}")
            return [str(p)], f"custom: {p}"
        venv = find_bot_venv(wdir)
        if venv:
            return [str(venv)], f"bot's own {venv.parent.parent.name}"
        cmd = panel_python()
        return cmd, "panel's Python"

    def describe_python(self, spec: BotSpec) -> str:
        if Path(spec.entry).suffix.lower() not in (".py", ".pyw"):
            return "not a Python bot"
        try:
            _cmd, desc = self.resolve_python(spec)
            return "custom" if desc.startswith("custom") else desc
        except LaunchError as e:
            return f"⚠ {e}"

    def usage(self, bot_name: str) -> Optional[Tuple[float, int]]:
        """(cpu_percent, rss_bytes) for the bot and its child processes, or None."""
        rt = self.runtime.get(bot_name)
        if psutil is None or not rt or not rt.is_running():
            return None
        try:
            root = self._ps_proc(rt.proc.pid)  # type: ignore[union-attr]
            procs = [root] + [self._ps_proc(c.pid) for c in root.children(recursive=True)]  # type: ignore[attr-defined]
            cpu = rss = 0.0
            for p in procs:
                try:
                    cpu += p.cpu_percent(None)  # type: ignore[attr-defined]
                    rss += p.memory_info().rss  # type: ignore[attr-defined]
                except psutil.Error:
                    pass
            return cpu / (psutil.cpu_count() or 1), int(rss)
        except psutil.Error:
            return None

    def _ps_proc(self, pid: int):
        # Keep Process objects around: cpu_percent() measures since the previous call.
        p = self._ps_cache.get(pid)
        if p is None or not p.is_running():  # type: ignore[attr-defined]
            p = psutil.Process(pid)
            p.cpu_percent(None)
            self._ps_cache[pid] = p
        return p

    # ---------- registry ----------
    def load_specs(self, registry_path: Path) -> Dict[str, BotSpec]:
        text = registry_path.read_text(encoding="utf-8") if registry_path.exists() else ""
        data = json.loads(text or "{}")
        specs: Dict[str, BotSpec] = {}
        for name, cfg in data.items():
            try:
                specs[name] = BotSpec.from_json(name, cfg)
            except (KeyError, TypeError, ValueError) as e:
                self._emit(name, "error", f"Skipping invalid bots.json entry {name!r}: {e}")

        for spec in specs.values():
            if spec.name in self.runtime:
                self.runtime[spec.name].spec = spec
            else:
                self.runtime[spec.name] = BotRuntime(spec=spec)
        for name in list(self.runtime):
            if name not in specs:
                self.stop(name, wait=True)
                del self.runtime[name]
        return specs

    @staticmethod
    def save_specs(registry_path: Path, specs: Dict[str, BotSpec]) -> None:
        data = {name: spec.to_json() for name, spec in sorted(specs.items())}
        tmp = registry_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(registry_path)

    # ---------- re-attaching to bots from an earlier session ----------
    def _save_runtime(self) -> None:
        data = {}
        for name, rt in self.runtime.items():
            if rt.is_running() and rt.create_time is not None:
                data[name] = {"pid": rt.proc.pid, "create_time": rt.create_time,  # type: ignore[union-attr]
                              "started": rt.last_start_ts, "working_dir": rt.spec.working_dir}
        path = self.root / RUNTIME_FILE
        try:
            if data:
                path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            elif path.exists():
                path.unlink()
        except OSError:
            pass

    def adopt_running(self) -> List[str]:
        """Re-attach to bots that a previous panel left running. Returns their names."""
        path = self.root / RUNTIME_FILE
        if psutil is None or not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        adopted = []
        for name, info in data.items():
            rt = self.runtime.get(name)
            if not rt or rt.is_running() or info.get("working_dir") != rt.spec.working_dir:
                continue
            try:
                p = psutil.Process(int(info["pid"]))
                # Same PID *and* same start time, so it's really our bot and not a recycled PID.
                if abs(p.create_time() - float(info["create_time"])) > 1.0:
                    continue
            except (psutil.Error, KeyError, ValueError, TypeError):
                continue
            rt.proc = AdoptedProcess(p)
            rt.adopted = True
            rt.create_time = float(info["create_time"])
            rt.last_start_ts = float(info.get("started") or rt.create_time)
            rt.stopped_by_user = False
            adopted.append(name)
            self._emit(name, "adopted", f"{name}: re-attached to running bot (PID {p.pid})")
        self._save_runtime()
        return adopted

    # ---------- process control ----------
    def _command(self, rt: BotRuntime, entry: Path) -> List[str]:
        ext = entry.suffix.lower()
        if ext in (".py", ".pyw"):
            cmd, desc = self.resolve_python(rt.spec)
            rt.python_used = desc
            return cmd + ["-u", str(entry)]
        rt.python_used = ""
        if ext in (".bat", ".cmd"):
            return ["cmd.exe", "/c", str(entry)]
        if ext == ".ps1":
            return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(entry)]
        return [str(entry)]

    def build_env(self, spec: BotSpec) -> Dict[str, str]:
        wdir = self.bot_dir(spec)
        env = os.environ.copy()
        env.update({
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": env.get("PYTHONIOENCODING", "utf-8"),
            "BOT_SUITE": "1",
            "BOT_SUITE_NAME": spec.name,
            "BOT_SUITE_DIR": str(wdir),
            "BOT_SUITE_STOP_FILE": str(wdir / STOP_FILE),
        })
        if self.sdk_dir.is_dir():  # lets bots `import inferni_sdk`
            env["PYTHONPATH"] = os.pathsep.join(p for p in (str(self.sdk_dir), env.get("PYTHONPATH", "")) if p)
        env.update(load_env_file(wdir / ENV_FILE))
        return env

    def start(self, bot_name: str) -> Tuple[bool, str]:
        rt = self.runtime.get(bot_name)
        if not rt:
            return False, f"Unknown bot: {bot_name}"
        if rt.is_running():
            return True, "Already running"

        wdir = self.bot_dir(rt.spec)
        entry = (wdir / rt.spec.entry).resolve()
        if not entry.exists():
            return False, f"Entry not found: {entry}"
        try:
            cmd = self._command(rt, entry)
        except LaunchError as e:
            return False, str(e)

        kwargs: dict = {}
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            if not _has_console():
                flags |= subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
            kwargs["creationflags"] = flags
        else:
            kwargs["start_new_session"] = True

        try:
            (wdir / STOP_FILE).unlink(missing_ok=True)
        except OSError:
            pass
        self._rotate_log(rt, force_check=True)
        self._close_log(rt)
        try:
            log_handle = _open_append_log(wdir / LOG_FILE)
        except OSError as e:
            return False, f"Can't open {LOG_FILE}: {e}"
        try:
            rt.proc = subprocess.Popen(cmd, cwd=str(wdir), env=self.build_env(rt.spec), stdout=log_handle,
                                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
        except OSError as e:
            log_handle.close()
            return False, f"Failed to launch: {e}"

        rt.log_handle = log_handle
        rt.adopted = False
        rt.last_start_ts = time.time()
        rt.last_exit_code = None
        rt.stopped_by_user = False
        rt.next_restart_ts = None
        rt.stop_deadline = None
        rt.create_time = None
        if psutil is not None:
            try:
                rt.create_time = psutil.Process(rt.proc.pid).create_time()
            except psutil.Error:
                pass
        self._save_runtime()
        return True, f"Started PID {rt.proc.pid}"

    def _request_stop(self, rt: BotRuntime) -> None:
        """Ask nicely: stop file (bots using the SDK watch it) + Ctrl+Break / SIGTERM."""
        try:
            (self.bot_dir(rt.spec) / STOP_FILE).write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass
        proc = rt.proc
        if isinstance(proc, AdoptedProcess):
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
            return  # on Windows only the stop file can reach a bot from another session
        assert proc is not None
        try:
            if os.name == "nt":
                if _has_console():
                    proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass

    def _kill(self, rt: BotRuntime) -> None:
        proc = rt.proc
        if proc is None:
            return
        if os.name == "nt":
            # Kill the whole tree (venv launchers and .bat files start child processes).
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)  # type: ignore[attr-defined]
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        if isinstance(proc, AdoptedProcess):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def stop(self, bot_name: str, wait: bool = False, timeout_s: float = STOP_TIMEOUT_S) -> Tuple[bool, str]:
        """Ask a bot to stop. With wait=False this returns immediately; tick() finishes the job."""
        rt = self.runtime.get(bot_name)
        if not rt:
            return False, f"Unknown bot: {bot_name}"
        rt.stopped_by_user = True
        rt.next_restart_ts = None
        if not rt.is_running():
            rt.start_after_stop = False
            if rt.proc is not None:
                self._finish_stop(bot_name, rt, emit=False)
            return True, "Not running"

        if rt.stop_deadline is None:
            self._request_stop(rt)
            rt.stop_deadline = time.time() + timeout_s
        if not wait:
            return True, "Stopping…"

        try:
            rt.proc.wait(timeout=max(0.0, rt.stop_deadline - time.time()))  # type: ignore[union-attr]
        except subprocess.TimeoutExpired:
            self._kill(rt)
        rt.start_after_stop = False
        self._finish_stop(bot_name, rt, emit=False)
        return True, "Stopped"

    def stop_all(self, wait: bool = True) -> None:
        names = [n for n, rt in self.runtime.items() if rt.is_running()]
        for name in names:  # ask everyone first, so they shut down in parallel
            self.stop(name, wait=False)
        if wait:
            for name in names:
                self.stop(name, wait=True)

    def restart(self, bot_name: str) -> Tuple[bool, str]:
        rt = self.runtime.get(bot_name)
        if not rt:
            return False, f"Unknown bot: {bot_name}"
        rt.restarts = 0
        rt.watchdog_gave_up = False
        if rt.is_running():
            self.stop(bot_name)
            rt.start_after_stop = True
            return True, "Restarting…"
        return self.start(bot_name)

    def running_bots(self) -> List[str]:
        return [n for n, rt in self.runtime.items() if rt.is_running()]

    # ---------- supervision ----------
    def _close_log(self, rt: BotRuntime) -> None:
        if rt.log_handle is not None:
            try:
                rt.log_handle.close()  # type: ignore[attr-defined]
            except OSError:
                pass
            rt.log_handle = None

    def _reap(self, rt: BotRuntime) -> None:
        if rt.proc is not None:
            rt.last_exit_code = rt.proc.poll()
            rt.proc = None
        rt.adopted = False
        self._close_log(rt)
        self._save_runtime()

    def _finish_stop(self, name: str, rt: BotRuntime, emit: bool = True) -> None:
        killed = rt.is_running()
        if killed:
            self._kill(rt)
        self._reap(rt)
        rt.stop_deadline = None
        try:
            (self.bot_dir(rt.spec) / STOP_FILE).unlink(missing_ok=True)
        except OSError:
            pass
        if emit:
            self._emit(name, "stopped", f"{name}: stopped")
        if rt.start_after_stop:
            rt.start_after_stop = False
            ok, msg = self.start(name)
            self._emit(name, "started" if ok else "error", f"{name}: restarted — {msg}" if ok else f"{name}: {msg}")

    def _rotate_log(self, rt: BotRuntime, force_check: bool = False) -> None:
        now = time.time()
        if not force_check and now - rt.last_rotate_check < ROTATE_CHECK_EVERY_S:
            return
        rt.last_rotate_check = now
        if rt.spec.log_max_mb <= 0:
            return
        log = self.bot_dir(rt.spec) / LOG_FILE
        try:
            if not log.exists() or log.stat().st_size < rt.spec.log_max_mb * 1024 * 1024:
                return
            keep = max(0, rt.spec.log_backups)
            if keep:
                for i in range(keep - 1, 0, -1):
                    older = log.with_name(f"{LOG_FILE}.{i}")
                    if older.exists():
                        older.replace(log.with_name(f"{LOG_FILE}.{i + 1}"))
                shutil.copyfile(log, log.with_name(f"{LOG_FILE}.1"))
            with open(log, "r+b") as f:  # copy-truncate: the running bot keeps its handle
                f.truncate(0)
        except OSError as e:
            self._emit(rt.spec.name, "error", f"{rt.spec.name}: log rotation failed: {e}")

    def _check_watchdog(self, name: str, rt: BotRuntime, now: float) -> None:
        limit = rt.spec.watchdog_sec
        if limit <= 0 or not rt.is_running() or rt.stop_deadline is not None or rt.last_start_ts is None:
            return
        try:
            mtime = (self.bot_dir(rt.spec) / STATE_FILE).stat().st_mtime
        except OSError:
            mtime = 0.0
        silent_for = now - max(mtime, rt.last_start_ts)
        if silent_for < limit:
            return
        if rt.restarts >= rt.spec.restart_limit:
            if not rt.watchdog_gave_up:
                rt.watchdog_gave_up = True
                self._emit(name, "gave_up", f"{name}: no status update for {int(silent_for)}s, "
                                            f"restart limit ({rt.spec.restart_limit}) reached")
            return
        rt.restarts += 1
        self._emit(name, "stuck", f"{name}: no status update for {int(silent_for)}s — restarting "
                                  f"(#{rt.restarts})")
        self.stop(name)
        rt.start_after_stop = True

    def tick(self) -> List[Event]:
        """Call about once a second. Returns what happened since the last call."""
        now = time.time()
        for name, rt in self.runtime.items():
            # 1) stops in progress
            if rt.stop_deadline is not None:
                if not rt.is_running():
                    self._finish_stop(name, rt, emit=not rt.start_after_stop)
                elif now >= rt.stop_deadline:
                    self._emit(name, "killed", f"{name}: didn't stop within {STOP_TIMEOUT_S:g}s — force-killed")
                    self._finish_stop(name, rt, emit=False)
                continue

            # 2) bots that exited on their own
            if rt.proc is not None and not rt.is_running():
                self._reap(rt)
                code = rt.last_exit_code
                policy = rt.spec.restart_policy
                failed = code not in (0, None)
                should = policy == "always" or (policy == "on-failure" and failed)
                what = "crashed" if failed else "exited"
                code_txt = "unknown" if code == UNKNOWN_EXIT else code
                if should and not rt.stopped_by_user:
                    if rt.restarts < rt.spec.restart_limit:
                        rt.next_restart_ts = now + rt.spec.restart_backoff_sec
                        self._emit(name, "crashed" if failed else "exited",
                                   f"{name} {what} (exit {code_txt}) — restarting in {rt.spec.restart_backoff_sec:g}s")
                    else:
                        self._emit(name, "gave_up", f"{name} {what} (exit {code_txt}) — restart limit "
                                                    f"({rt.spec.restart_limit}) reached, giving up")
                else:
                    self._emit(name, "crashed" if failed else "exited", f"{name} {what} (exit {code_txt})")

            # 3) scheduled auto-restarts
            if rt.next_restart_ts is not None and now >= rt.next_restart_ts:
                rt.next_restart_ts = None
                rt.restarts += 1
                ok, msg = self.start(name)
                self._emit(name, "restarting" if ok else "error", f"{name}: auto-restart #{rt.restarts} — {msg}")

            # 4) watchdog + log rotation
            self._check_watchdog(name, rt, now)
            if rt.is_running():
                self._rotate_log(rt)

        events, self._events = self._events, []
        return events

    def status(self, bot_name: str) -> Dict[str, object]:
        rt = self.runtime.get(bot_name)
        if not rt:
            return {"state": "unknown"}
        running = rt.is_running()
        if rt.stop_deadline is not None:  # until tick() has finished the stop
            state = "restarting" if rt.start_after_stop else "stopping"
        elif running:
            state = "running"
        elif rt.next_restart_ts is not None:
            state = "restarting"
        elif rt.last_exit_code not in (0, None) and not rt.stopped_by_user:
            state = "crashed"
        else:
            state = "stopped"
        return {
            "state": state,
            "pid": rt.pid(),
            "last_start_ts": rt.last_start_ts,
            "last_exit_code": rt.last_exit_code,
            "restarts": rt.restarts,
            "adopted": rt.adopted,
            "python": rt.python_used,
        }
