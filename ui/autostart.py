"""Start the panel when you log in to Windows (HKCU Run key; no admin rights needed)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "InferniAppManager"
OLD_VALUE_NAMES = ("BotSuite",)  # set by versions before the rename
SUPPORTED = os.name == "nt"


def launch_command(project_root: Path) -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    return f'"{pythonw if pythonw.exists() else exe}" "{project_root / "run_ui.py"}" --minimized'


def is_enabled() -> bool:
    if not SUPPORTED:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            for name in (VALUE_NAME, *OLD_VALUE_NAMES):
                try:
                    winreg.QueryValueEx(key, name)
                    return True
                except OSError:
                    pass
    except OSError:
        pass
    return False


def set_enabled(enabled: bool, project_root: Path) -> None:
    if not SUPPORTED:
        raise OSError("Start with Windows is only available on Windows")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        for name in OLD_VALUE_NAMES:  # never leave the old entry behind, or the panel would start twice
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, launch_command(project_root))
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
