"""Colors, fonts and small formatting helpers shared by the UI.

Colors are (light_mode, dark_mode) tuples - CustomTkinter picks the right one
for the current appearance mode automatically.
"""
from __future__ import annotations

import tkinter.font as tkfont
from typing import Optional, Tuple

import customtkinter as ctk

Color = Tuple[str, str]

# ---- Branding (change these to re-brand the panel) ----
BRAND_NAME = "INFERNI"            # big title in the sidebar
BRAND_TAGLINE = "APP MANAGER"     # small line under the title
BRAND_BADGE = "IN"                # 1-3 letters in the sidebar badge and tray icon
APP_TITLE = "Inferni App Manager"  # window title and tray tooltip

# ---- Palette ----
ACCENT = "#ff6a00"
ACCENT_HOVER = "#e05d00"

BG: Color = ("#f3f4f6", "#0e1014")
SIDEBAR: Color = ("#e8eaee", "#14161c")
CARD: Color = ("#ffffff", "#1a1d24")
CARD_HOVER: Color = ("#f1f2f5", "#21252e")
CARD_SELECTED: Color = ("#ffe9da", "#2b2018")
BORDER: Color = ("#dcdfe5", "#272b34")
INPUT: Color = ("#f7f8fa", "#111318")
LOG_BG: Color = ("#fbfbfc", "#0a0b0f")
TEXT: Color = ("#111318", "#e8e9ee")
MUTED: Color = ("#6b7280", "#8b90a0")
NEUTRAL_BTN: Color = ("#e4e6eb", "#262a33")
NEUTRAL_BTN_HOVER: Color = ("#d6d9df", "#30353f")

GREEN = "#22c55e"
YELLOW = "#eab308"
RED = "#ef4444"
GREY = "#6b7280"
BLUE = "#3b82f6"

# Process state -> (dot color, pill background)
STATE_STYLE = {
    "running": (GREEN, ("#dcfce7", "#0f2a1a")),
    "restarting": (YELLOW, ("#fef9c3", "#2a250c")),
    "stopping": (YELLOW, ("#fef9c3", "#2a250c")),
    "crashed": (RED, ("#fee2e2", "#2d1214")),
    "stopped": (GREY, ("#e5e7eb", "#22252c")),
    "missing": (RED, ("#fee2e2", "#2d1214")),
    "unknown": (GREY, ("#e5e7eb", "#22252c")),
}

# Words a bot may put in status.json, mapped to a light color.
_GOOD = {"running", "connected", "ready", "ok", "online", "healthy", "up", "true", "active", "idle"}
_WARN = {"starting", "loading", "degraded", "connecting", "reconnecting", "restarting", "warning", "busy", "slow"}
_BAD = {"error", "failed", "failure", "crashed", "disconnected", "down", "false", "dead"}
_OFF = {"offline", "stopped", "disabled", "none", "null", "off", "paused"}


def health_color(key: str, value: object) -> Optional[str]:
    """Pick a status-light color for one status.json value (None = no light)."""
    if "error" in key.lower():
        return GREEN if value in (None, "", False) else RED
    if isinstance(value, bool):
        return GREEN if value else GREY
    if value is None:
        return GREY
    if isinstance(value, str):
        v = value.strip().lower()
        if v in _GOOD:
            return GREEN
        if v in _WARN:
            return YELLOW
        if v in _BAD:
            return RED
        if v in _OFF:
            return GREY
    return None


# ---- fonts ----
_mono_family: Optional[str] = None


def mono_family() -> str:
    global _mono_family
    if _mono_family is None:
        available = set(tkfont.families())
        _mono_family = next(
            (f for f in ("Cascadia Mono", "Cascadia Code", "JetBrains Mono", "Consolas", "Menlo", "DejaVu Sans Mono")
             if f in available),
            "Courier",
        )
    return _mono_family


def font(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(size=size, weight=weight)


def mono(size: int = 12) -> ctk.CTkFont:
    return ctk.CTkFont(family=mono_family(), size=size)


# ---- formatting ----
def fmt_duration(secs: Optional[float]) -> str:
    if secs is None:
        return "—"
    secs = int(secs)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def fmt_bytes(n: Optional[float]) -> str:
    if n is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
