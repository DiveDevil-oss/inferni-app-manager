"""Start the Inferni App Manager control panel.

    python run_ui.py              open the panel
    python run_ui.py --minimized  start hidden in the tray (used by "Start with Windows")
    python run_ui.py --wait-pid N wait for process N to exit first (restart after a self-update)
"""
import hashlib
import os
import sys
import traceback
from pathlib import Path


def project_root() -> Path:
    # Packaged with PyInstaller: bots.json, bots/, sdk/ and templates/ live next to the .exe
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


ROOT = project_root()
CRASH_LOG = ROOT / "ui_crash.log"
SHOW_REQUEST_FILE = ROOT / ".show_request"
_mutex_handle = None  # keep a reference so the mutex lives as long as the process


def _already_running() -> bool:
    """One panel per project folder. A second launch asks the first one to show itself."""
    global _mutex_handle
    if os.name != "nt":
        return False
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    name = "Local\\InferniAppManager_" + hashlib.sha1(str(ROOT).lower().encode()).hexdigest()[:16]
    _mutex_handle = k32.CreateMutexW(None, False, name)
    ERROR_ALREADY_EXISTS = 183
    return ctypes.get_last_error() == ERROR_ALREADY_EXISTS


def _ensure_hidden_console() -> None:
    """When started with pythonw (e.g. start_silent.cmd) there is no console.

    Windows can only deliver the graceful stop signal (Ctrl+Break) to bots that
    share a console with the panel, so create one and hide it straight away.
    """
    if os.name != "nt":
        return
    import ctypes
    kernel32, user32 = ctypes.windll.kernel32, ctypes.windll.user32
    if kernel32.GetConsoleWindow():
        return  # already have one (started from a terminal / PyCharm)
    if kernel32.AllocConsole():
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            user32.ShowWindow(hwnd, 0)  # SW_HIDE
        kernel32.SetConsoleCtrlHandler(None, True)  # the panel itself ignores Ctrl+C


def _show_error(title: str, text: str) -> None:
    """Print, or pop up a message box when there's no console to print to."""
    if sys.stderr is not None and sys.stderr.isatty():
        print(f"{title}\n{text}", file=sys.stderr)
        return
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror(title, text)
        r.destroy()
    except Exception:
        pass


def _wait_for_old_panel() -> None:
    """After a self-update the old panel starts us, then quits; wait until it's gone."""
    if "--wait-pid" not in sys.argv:
        return
    try:
        pid = int(sys.argv[sys.argv.index("--wait-pid") + 1])
        import psutil
        psutil.Process(pid).wait(timeout=30)
    except Exception:  # bad pid, already gone, no psutil, timeout: just carry on
        import time
        time.sleep(2)


def main() -> None:
    _wait_for_old_panel()
    if _already_running():
        try:
            SHOW_REQUEST_FILE.write_text("show", encoding="utf-8")
        except OSError:
            pass
        return

    try:
        import customtkinter  # noqa: F401
    except ImportError:
        _show_error("Inferni App Manager", "customtkinter is not installed.\n\nRun:  pip install -r requirements.txt")
        sys.exit(1)

    _ensure_hidden_console()
    try:
        SHOW_REQUEST_FILE.unlink(missing_ok=True)
    except OSError:
        pass

    from ui.control_panel import ControlPanel

    app = ControlPanel(ROOT, start_minimized="--minimized" in sys.argv)
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        tb = traceback.format_exc()
        try:
            CRASH_LOG.write_text(tb, encoding="utf-8")
        except OSError:
            pass
        _show_error("Inferni App Manager crashed", f"{tb[-1500:]}\n\nFull details saved to {CRASH_LOG.name}")
        sys.exit(1)
