"""Safe git updates for apps whose folder is a git clone.

The rules: only fast-forward, never reset, stash, clean or discard anything.
If the clone has local changes, is on another branch, has a detached HEAD or has
commits the remote doesn't have, the update is refused with a clear reason.
Git-ignored files (.env, data folders, logs…) are never touched: an update that
would create a tracked file where an ignored/untracked file already sits is refused.

`check()` and `apply()` do the slow work (network, pip) and touch no shared
state, so the panel runs them on a worker thread. `update_app()` is the whole
flow in one blocking call (used by tests and scripts).
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from manager.process_manager import ProcessManager, UpdateConfig, find_bot_venv

GIT_TIMEOUT_S = 120
PIP_TIMEOUT_S = 900
REQUIREMENTS = "requirements.txt"


def _no_window() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def _git_env() -> dict:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"   # never wait for a password prompt nobody can see
    env["GCM_INTERACTIVE"] = "never"   # Git Credential Manager: no pop-ups either
    env["LC_ALL"] = "C"                # English messages, so they can be shown as-is
    return env


def run_git(cwd: Path, *args: str, timeout: float = GIT_TIMEOUT_S) -> Tuple[int, str]:
    """Run git in cwd without a console window. Returns (exit code, stdout+stderr)."""
    try:
        r = subprocess.run(["git", *args], cwd=str(cwd), env=_git_env(), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout,
                           text=True, encoding="utf-8", errors="replace", **_no_window())
    except FileNotFoundError:
        return 127, "git is not installed (or not on PATH)"
    except subprocess.TimeoutExpired:
        return 124, f"git {args[0]} took longer than {timeout:g}s"
    return r.returncode, r.stdout.strip()


@dataclass
class CheckResult:
    ok: bool                    # False = can't update; `message` says why
    message: str
    behind: int = 0             # commits on the remote we don't have
    ahead: int = 0              # local commits the remote doesn't have
    head: str = ""
    remote_head: str = ""

    @property
    def can_update(self) -> bool:
        return self.ok and self.behind > 0


@dataclass
class ApplyResult:
    ok: bool
    message: str
    old_head: str = ""
    new_head: str = ""
    requirements_changed: bool = False
    pip_ok: bool = True
    notes: List[str] = field(default_factory=list)


def _short(sha: str) -> str:
    return sha[:7]


def check(wdir: Path, cfg: UpdateConfig) -> CheckResult:
    """git fetch, then say whether the app is behind and whether it is safe to update."""
    if not (wdir / ".git").exists():
        return CheckResult(False, f"{wdir} is not a git clone")
    code, branch = run_git(wdir, "symbolic-ref", "-q", "--short", "HEAD")
    if code != 0:
        return CheckResult(False, "Detached HEAD — check out the branch first (git switch "
                                  f"{cfg.branch}). Nothing was changed.")
    if branch != cfg.branch:
        return CheckResult(False, f"On branch '{branch}', but updates follow '{cfg.branch}'. "
                                  "Switch branch or change the setting. Nothing was changed.")
    code, out = run_git(wdir, "fetch", "--quiet", cfg.remote, cfg.branch)
    if code != 0:
        return CheckResult(False, f"git fetch failed: {out or f'exit {code}'}")
    remote_ref = f"{cfg.remote}/{cfg.branch}"
    code, head = run_git(wdir, "rev-parse", "HEAD")
    code2, remote_head = run_git(wdir, "rev-parse", "FETCH_HEAD")
    if code or code2:
        return CheckResult(False, f"Could not read commits: {head if code else remote_head}")
    code, counts = run_git(wdir, "rev-list", "--left-right", "--count", f"HEAD...{remote_head}")
    if code != 0:
        return CheckResult(False, f"Could not compare with {remote_ref}: {counts}")
    ahead, behind = (int(x) for x in counts.split())
    res = CheckResult(True, "", behind=behind, ahead=ahead, head=head, remote_head=remote_head)

    if behind and ahead:
        res.ok = False
        res.message = (f"Can't fast-forward: {ahead} local commit(s) and {behind} new on {remote_ref}. "
                       "Sort this out by hand. Nothing was changed.")
        return res
    if behind == 0:
        res.message = "Up to date" + (f" ({ahead} local commit(s) not pushed)" if ahead else "")
        return res

    # Behind: is it safe?
    code, dirty = run_git(wdir, "status", "--porcelain", "--untracked-files=no")
    if code != 0:
        res.ok, res.message = False, f"git status failed: {dirty}"
        return res
    if dirty:
        files = ", ".join(line[3:] for line in dirty.splitlines()[:5])
        res.ok = False
        res.message = (f"{behind} update(s) available, but the folder has local changes ({files}). "
                       "Commit or undo them first. Nothing was changed.")
        return res
    blocked = _would_overwrite(wdir, head, remote_head)
    if blocked:
        res.ok = False
        res.message = (f"{behind} update(s) available, but they add file(s) that already exist here and "
                       f"aren't tracked: {', '.join(blocked[:5])}. Move them away first. Nothing was changed.")
        return res
    res.message = f"{behind} update(s) available"
    return res


def _would_overwrite(wdir: Path, head: str, remote_head: str) -> List[str]:
    """Tracked files the update adds where an untracked or git-ignored file already exists.

    git silently overwrites ignored files in that case (e.g. a local .env), so we refuse instead.
    """
    code, added = run_git(wdir, "diff", "--name-only", "--no-renames", "--diff-filter=A", head, remote_head)
    if code != 0:
        return []
    return [p for p in added.splitlines() if p and (wdir / p).exists()]


def apply(wdir: Path, cfg: UpdateConfig, expected_head: str = "") -> ApplyResult:
    """Fast-forward pull, then reinstall requirements.txt into the app's own venv if it changed.

    The app must already be stopped. `expected_head` (from check()) guards against
    the folder changing between check and apply.
    """
    pre = check(wdir, cfg)
    if not pre.ok:
        return ApplyResult(False, pre.message)
    if expected_head and pre.head != expected_head:
        return ApplyResult(False, "The folder changed since the check. Press Update again.")
    if pre.behind == 0:
        return ApplyResult(True, "Already up to date", old_head=pre.head, new_head=pre.head)

    code, out = run_git(wdir, "pull", "--ff-only", "--no-rebase", "--quiet", cfg.remote, cfg.branch)
    if code != 0:
        return ApplyResult(False, f"git pull --ff-only failed: {out or f'exit {code}'}", old_head=pre.head)
    _c, new_head = run_git(wdir, "rev-parse", "HEAD")
    res = ApplyResult(True, f"Updated {_short(pre.head)} → {_short(new_head)} ({pre.behind} commit(s))",
                      old_head=pre.head, new_head=new_head)

    code, changed = run_git(wdir, "diff", "--name-only", pre.head, new_head, "--", REQUIREMENTS)
    res.requirements_changed = code == 0 and bool(changed.strip())
    if res.requirements_changed:
        res.pip_ok, note = install_requirements(wdir)
        res.notes.append(note)
    return res


def install_requirements(wdir: Path) -> Tuple[bool, str]:
    """pip install -r requirements.txt into the app's own venv. Never into the panel's Python."""
    venv_python = find_bot_venv(wdir)
    if venv_python is None:
        return False, (f"{REQUIREMENTS} changed but the app has no .venv — install the new "
                       "packages by hand")
    try:
        r = subprocess.run([str(venv_python), "-m", "pip", "install", "--disable-pip-version-check",
                            "-q", "-r", REQUIREMENTS], cwd=str(wdir), stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=PIP_TIMEOUT_S,
                           text=True, encoding="utf-8", errors="replace", **_no_window())
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"pip install failed: {e}"
    if r.returncode != 0:
        tail = "\n".join(r.stdout.strip().splitlines()[-5:])
        return False, f"pip install failed (exit {r.returncode}): {tail}"
    return True, f"Reinstalled {REQUIREMENTS} into {venv_python.parent.parent.name}"


def finish(pm: ProcessManager, name: str, res: ApplyResult, was_running: bool) -> Tuple[bool, str]:
    """After apply(): log the result as an Event and start the app again if it was running."""
    if not res.ok:
        msg = f"{name}: update refused — {res.message}"
        pm.emit(name, "error", msg)
        if was_running:  # nothing changed, so bring it back
            pm.start(name)
        return False, msg
    if not res.pip_ok:
        msg = f"{name}: {res.message}, but {res.notes[-1]}. App left stopped."
        pm.emit(name, "error", msg)
        return False, msg
    msg = f"{name}: {res.message}" + "".join(f"; {n}" for n in res.notes)
    if was_running:
        ok, start_msg = pm.start(name)
        msg += f"; restarted ({start_msg})" if ok else f"; could not start: {start_msg}"
        if not ok:
            pm.emit(name, "error", msg)
            return False, msg
    pm.emit(name, "updated", msg)
    return True, msg


def update_app(pm: ProcessManager, name: str) -> Tuple[bool, str]:
    """The whole update in one blocking call: check, stop, pull, pip, start, log."""
    rt = pm.runtime.get(name)
    if not rt:
        return False, f"Unknown app: {name}"
    cfg = rt.spec.update
    if not cfg.git:
        return False, f"{name}: git updates are off for this app"
    wdir = pm.bot_dir(rt.spec)
    chk = check(wdir, cfg)
    if not chk.ok:
        pm.emit(name, "error", f"{name}: update refused — {chk.message}")
        return False, chk.message
    if not chk.behind:
        return True, chk.message
    was_running = rt.is_running()
    if was_running:
        pm.stop(name, wait=True)
    return finish(pm, name, apply(wdir, cfg, expected_head=chk.head), was_running)


def describe(cfg: Optional[UpdateConfig]) -> str:
    if not cfg or not cfg.git:
        return "off"
    auto = f", checks every {cfg.auto_check_min} min" if cfg.auto_check_min else ""
    return f"{cfg.remote}/{cfg.branch}{auto}" + (", auto-update" if cfg.auto_pull else "")
