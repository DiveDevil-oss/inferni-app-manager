"""Crash alerts: desktop notification (via the tray icon) and/or a Discord webhook."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple

WEBHOOK_PREFIXES = ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/",
                    "https://ptb.discord.com/api/webhooks/", "https://canary.discord.com/api/webhooks/")
RATE_LIMIT_SEC = 60  # at most one alert per bot per minute


def valid_webhook(url: str) -> bool:
    return url.startswith(WEBHOOK_PREFIXES)


def post_webhook(url: str, content: str, timeout: float = 8.0) -> Tuple[bool, str]:
    body = json.dumps({"content": content[:1900], "username": "Inferni App Manager"}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "InferniAppManager/1.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return False, str(getattr(e, "reason", e))


class Alerter:
    def __init__(self, desktop: Callable[[str, str], bool]) -> None:
        self._desktop = desktop
        self._last: Dict[str, float] = {}
        self.desktop_enabled = True
        self.webhook_url = ""
        self.on_webhook_error: Optional[Callable[[str], None]] = None

    def alert(self, bot: str, message: str, urgent: bool = False) -> None:
        """urgent alerts (e.g. 'gave up restarting') skip the once-a-minute limit."""
        now = time.time()
        if not urgent and now - self._last.get(bot, 0) < RATE_LIMIT_SEC:
            return
        self._last[bot] = now
        if self.desktop_enabled:
            self._desktop(f"Inferni App Manager · {bot}", message)
        url = self.webhook_url.strip()
        if url and valid_webhook(url):
            threading.Thread(target=self._send, args=(url, f"⚠️ **{bot}**: {message}"), daemon=True).start()

    def _send(self, url: str, content: str) -> None:
        ok, detail = post_webhook(url, content)
        if not ok and self.on_webhook_error:
            self.on_webhook_error(detail)
