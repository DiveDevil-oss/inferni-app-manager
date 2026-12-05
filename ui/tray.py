"""System tray icon (optional: needs pystray + Pillow).

pystray runs its own thread, so menu clicks are put on a queue that the Tk main
loop drains; Tk must only be touched from its own thread.
"""
from __future__ import annotations

import queue
from typing import Callable, Optional

try:
    import pystray
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    pystray = None  # type: ignore[assignment]

AVAILABLE = pystray is not None


def make_icon_image(size: int = 64, color: str = "#ff6a00", text: str = "IN"):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 2, size - 2), radius=size // 5, fill=color)
    try:
        font = ImageFont.truetype("segoeuib.ttf", int(size * 0.42))
    except OSError:
        font = ImageFont.load_default()
    d.text((size / 2, size / 2), text[:3], fill="white", font=font, anchor="mm")
    return img


class Tray:
    def __init__(self, title: str, badge: str = "IN", color: str = "#ff6a00") -> None:
        self.actions: "queue.Queue[str]" = queue.Queue()
        self.icon: Optional["pystray.Icon"] = None
        if not AVAILABLE:
            return

        def send(action: str) -> Callable:
            return lambda icon, item: self.actions.put(action)

        menu = pystray.Menu(
            pystray.MenuItem("Show panel", send("show"), default=True),
            pystray.MenuItem("Start all bots", send("start_all")),
            pystray.MenuItem("Stop all bots", send("stop_all")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", send("quit")),
        )
        self.icon = pystray.Icon("inferni_app_manager", make_icon_image(color=color, text=badge), title, menu)
        self.icon.run_detached()

    def set_tooltip(self, text: str) -> None:
        if self.icon is not None and self.icon.title != text:
            self.icon.title = text[:120]

    def notify(self, title: str, message: str) -> bool:
        if self.icon is None or not getattr(self.icon, "HAS_NOTIFICATION", False):
            return False
        try:
            self.icon.notify(message, title)
            return True
        except Exception:  # noqa: BLE001
            return False

    def stop(self) -> None:
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass
            self.icon = None
