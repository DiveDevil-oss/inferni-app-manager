from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from tkinter import messagebox
from typing import Dict, List, Optional, Tuple

import customtkinter as ctk

from manager.bridge import PanelBridge, app_snapshot
from manager.web_panel import WebPanel
from manager import git_update
from manager.envfile import invalid_lines, load_env_file, mask_env
from manager.process_manager import (
    ENV_FILE,
    LOG_FILE,
    RESTART_POLICIES,
    STATE_FILE,
    BotSpec,
    Event,
    ProcessManager,
    UpdateConfig,
)
from ui import autostart
from ui import theme as T
from ui.alerts import Alerter
from ui.dialogs import AddBotDialog, PreferencesDialog
from ui.tray import Tray
from ui.widgets import BotCard, HealthPanel, StatCard, StatusPill

APP_TITLE = T.APP_TITLE
POLL_MS = 1000
QUEUE_MS = 250
LOG_TAIL_BYTES = 96_000
UI_SETTINGS_FILE = ".ui_settings.json"
SHOW_REQUEST_FILE = ".show_request"  # written by a second launch to bring this window forward

TS_RE = re.compile(r"^(\[?\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:[.,]\d+)?\]?)")
ERR_RE = re.compile(r"\b(error|exception|traceback|critical|fatal|failed)\b", re.I)
WARN_RE = re.compile(r"\b(warn|warning|degraded)\b", re.I)


def classify_log(lines: List[str]) -> List[Tuple[str, str]]:
    """Tag each line as 'err', 'warn' or '' (Python tracebacks are tagged as a block)."""
    out: List[Tuple[str, str]] = []
    in_tb = False
    for line in lines:
        if line.startswith("Traceback (most recent call last)"):
            in_tb = True
            out.append((line, "err"))
        elif in_tb:
            out.append((line, "err"))
            if line and not line[0].isspace():  # the final "SomeError: msg" line ends the block
                in_tb = False
        elif ERR_RE.search(line):
            out.append((line, "err"))
        elif WARN_RE.search(line):
            out.append((line, "warn"))
        else:
            out.append((line, ""))
    return out


class ControlPanel(ctk.CTk):
    def __init__(self, project_root: Path, start_minimized: bool = False):
        self.root_path = project_root
        self.registry_path = project_root / "bots.json"
        self.settings_path = project_root / UI_SETTINGS_FILE
        self.ui_settings = self._read_ui_settings()

        ctk.set_appearance_mode(self.ui_settings.get("appearance", "Dark"))
        ctk.set_default_color_theme("blue")
        super().__init__(fg_color=T.BG)

        self.title(APP_TITLE)
        self.geometry(self.ui_settings.get("geometry", "1280x820"))
        self.minsize(1100, 720)

        self.pm = ProcessManager(project_root)
        self.bridge = PanelBridge(project_root)  # lets Inferni MCP see and control the panel
        self.web = WebPanel(project_root, self._secrets_of)  # off until setup_web_panel.py was run
        self.bots: Dict[str, BotSpec] = {}
        self.cards: Dict[str, BotCard] = {}
        self.selected: Optional[str] = None
        self._log_key: Tuple = ()
        self._health_key: Tuple = ()
        self._env_shown = False
        self._quitting = False
        self._ui_queue: "queue.Queue[tuple]" = queue.Queue()
        self._git: Dict[str, dict] = {}  # per app: busy, last_check, result, announced (see _git_state)

        # tray + alerts
        self.tray = Tray(APP_TITLE, badge=T.BRAND_BADGE, color=T.ACCENT)
        self.alerter = Alerter(self.tray.notify)
        self.alerter.on_webhook_error = lambda detail: self._ui_queue.put(("notify", f"Webhook alert failed: {detail}", "error"))
        self._apply_prefs()

        self._build_sidebar()
        self._build_main()
        self._build_statusbar()
        self._bind_keys()

        self._load_registry()
        startup_events = self.pm.tick()  # e.g. invalid bots.json entries
        self.bridge.record(startup_events)
        for event in startup_events:
            self._notify(event.message, "error")
        adopted = self.pm.adopt_running()
        self._auto_start(skip=adopted)
        if adopted:
            self._notify(f"Re-attached to {len(adopted)} bot(s) still running: {', '.join(adopted)}", "ok")
        last = self.ui_settings.get("selected")
        self._select(last if last in self.bots else (sorted(self.bots)[0] if self.bots else None))

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if start_minimized:
            self.after(10, self.withdraw if self.tray.icon else self.iconify)
        self.after(POLL_MS, self._poll)
        self.after(QUEUE_MS, self._drain_queue)

    # ================================================================ layout
    def _build_sidebar(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        side = ctk.CTkFrame(self, width=290, corner_radius=0, fg_color=T.SIDEBAR)
        side.grid(row=0, column=0, rowspan=2, sticky="nsw")
        side.grid_propagate(False)
        side.columnconfigure(0, weight=1)
        side.rowconfigure(4, weight=1)

        brand = ctk.CTkFrame(side, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="we", padx=20, pady=(22, 4))
        ctk.CTkLabel(brand, text=T.BRAND_BADGE, width=38, height=38, corner_radius=10, fg_color=T.ACCENT,
                     text_color="#ffffff", font=T.font(15, "bold")).pack(side="left", padx=(0, 10))
        titles = ctk.CTkFrame(brand, fg_color="transparent")
        titles.pack(side="left")
        ctk.CTkLabel(titles, text=T.BRAND_NAME, font=T.font(20, "bold"), text_color=T.ACCENT,
                     anchor="w", height=22).pack(anchor="w")
        ctk.CTkLabel(titles, text=T.BRAND_TAGLINE, font=T.font(11, "bold"), text_color=T.MUTED,
                     anchor="w", height=14).pack(anchor="w")

        self.summary = ctk.CTkLabel(side, text="", font=T.font(12), text_color=T.MUTED, anchor="w")
        self.summary.grid(row=1, column=0, sticky="we", padx=22, pady=(12, 6))

        # (no textvariable: CustomTkinter hides the placeholder when one is set)
        self.search = ctk.CTkEntry(side, placeholder_text="🔍  Search bots…", height=34,
                                   fg_color=T.INPUT, border_color=T.BORDER)
        self.search.grid(row=2, column=0, sticky="we", padx=16, pady=(0, 8))
        self.search.bind("<KeyRelease>", lambda e: self._apply_search())

        ctk.CTkLabel(side, text="BOTS", font=T.font(11, "bold"), text_color=T.MUTED, anchor="w",
                     height=16).grid(row=3, column=0, sticky="we", padx=22, pady=(4, 2))
        self.card_list = ctk.CTkScrollableFrame(side, fg_color="transparent")
        self.card_list.grid(row=4, column=0, sticky="nsew", padx=(10, 6))
        self.card_list.columnconfigure(0, weight=1)
        self.no_match = ctk.CTkLabel(self.card_list, text="No bots match.", text_color=T.MUTED)

        actions = ctk.CTkFrame(side, fg_color="transparent")
        actions.grid(row=5, column=0, sticky="we", padx=16, pady=(8, 0))
        actions.columnconfigure((0, 1), weight=1)
        ctk.CTkButton(actions, text="＋  Add bot", height=38, font=T.font(13, "bold"), fg_color=T.ACCENT,
                      hover_color=T.ACCENT_HOVER, command=self._open_add_dialog).grid(
            row=0, column=0, columnspan=2, sticky="we")
        for col, (text, cmd) in enumerate((("▶  Start all", self._start_all), ("■  Stop all", self._stop_all))):
            ctk.CTkButton(actions, text=text, height=32, fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                          hover_color=T.NEUTRAL_BTN_HOVER, command=cmd).grid(
                row=1, column=col, sticky="we", pady=(8, 0), padx=(0, 4) if col == 0 else (4, 0))
        ctk.CTkButton(actions, text="Preferences", height=32, fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                      hover_color=T.NEUTRAL_BTN_HOVER, command=self._open_prefs).grid(
            row=2, column=0, columnspan=2, sticky="we", pady=(8, 0))
        ctk.CTkButton(actions, text="Open web page", height=32, fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                      hover_color=T.NEUTRAL_BTN_HOVER, command=self._open_web_page).grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(8, 0))
        self.b_self_update = ctk.CTkButton(actions, text="⬆  Update App Manager", height=32,
                                           fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                                           hover_color=T.NEUTRAL_BTN_HOVER, command=self._self_update)
        if self._can_self_update():
            self.b_self_update.grid(row=4, column=0, columnspan=2, sticky="we", pady=(8, 0))

        self.appearance = ctk.CTkSegmentedButton(
            side, values=["Dark", "Light", "System"], height=28, command=self._set_appearance,
            selected_color=T.ACCENT, selected_hover_color=T.ACCENT_HOVER)
        self.appearance.set(self.ui_settings.get("appearance", "Dark"))
        self.appearance.grid(row=6, column=0, sticky="we", padx=16, pady=(12, 18))

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew", padx=24, pady=(20, 8))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=1)

        # ---- empty state ----
        self.empty_view = ctk.CTkFrame(main, fg_color="transparent")
        self.empty_view.grid(row=0, column=0, sticky="nsew")
        inner = ctk.CTkFrame(self.empty_view, fg_color="transparent")
        inner.place(relx=0.5, rely=0.42, anchor="center")
        ctk.CTkLabel(inner, text="No bot selected", font=T.font(22, "bold")).pack(pady=(6, 2))
        ctk.CTkLabel(inner, text="Pick a bot on the left, or add your first one.", text_color=T.MUTED).pack()
        ctk.CTkButton(inner, text="＋  Add bot", height=38, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                      font=T.font(13, "bold"), command=self._open_add_dialog).pack(pady=(16, 0))

        # ---- detail view ----
        self.detail = ctk.CTkFrame(main, fg_color="transparent")
        self.detail.grid(row=0, column=0, sticky="nsew")
        self.detail.columnconfigure(0, weight=1)
        self.detail.rowconfigure(2, weight=1)

        header = ctk.CTkFrame(self.detail, fg_color="transparent")
        header.grid(row=0, column=0, sticky="we")
        header.columnconfigure(0, weight=1)
        title_row = ctk.CTkFrame(header, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="w")
        self.h_name = ctk.CTkLabel(title_row, text="", font=T.font(26, "bold"), anchor="w")
        self.h_name.pack(side="left")
        self.h_pill = StatusPill(title_row)
        self.h_pill.pack(side="left", padx=(14, 0))
        self.h_entry = ctk.CTkLabel(header, text="", font=T.mono(12), text_color=T.MUTED, anchor="w")
        self.h_entry.grid(row=1, column=0, sticky="w", pady=(2, 0))

        btns = ctk.CTkFrame(header, fg_color="transparent")
        btns.grid(row=0, column=1, rowspan=2, sticky="e")
        self.b_start = ctk.CTkButton(btns, text="▶  Start", width=104, height=38, font=T.font(13, "bold"),
                                     fg_color="#16a34a", hover_color="#15803d", command=self._start)
        self.b_restart = ctk.CTkButton(btns, text="↻  Restart", width=104, height=38, fg_color=T.NEUTRAL_BTN,
                                       hover_color=T.NEUTRAL_BTN_HOVER, text_color=T.TEXT, command=self._restart)
        self.b_stop = ctk.CTkButton(btns, text="■  Stop", width=96, height=38, fg_color="#dc2626",
                                    hover_color="#b91c1c", font=T.font(13, "bold"), command=self._stop)
        self.b_folder = ctk.CTkButton(btns, text="Open folder", width=100, height=38, fg_color=T.NEUTRAL_BTN,
                                      hover_color=T.NEUTRAL_BTN_HOVER, text_color=T.TEXT, command=self._open_folder)
        self.b_update = ctk.CTkButton(btns, text="⬆  Update", width=110, height=38, fg_color=T.NEUTRAL_BTN,
                                      hover_color=T.NEUTRAL_BTN_HOVER, text_color=T.TEXT, command=self._update)
        for i, b in enumerate((self.b_start, self.b_restart, self.b_stop, self.b_update, self.b_folder)):
            b.grid(row=0, column=i, padx=(0 if i == 0 else 8, 0))

        stats = ctk.CTkFrame(self.detail, fg_color="transparent")
        stats.grid(row=1, column=0, sticky="we", pady=(18, 14))
        self.stats: Dict[str, StatCard] = {}
        for i, cap in enumerate(("PID", "Uptime", "CPU", "Memory", "Restarts", "Last exit")):
            stats.columnconfigure(i, weight=1, uniform="stats")
            card = StatCard(stats, cap)
            card.grid(row=0, column=i, sticky="we", padx=(0 if i == 0 else 10, 0))
            self.stats[cap] = card

        self.tabs = ctk.CTkTabview(
            self.detail, fg_color=T.CARD, border_width=1, border_color=T.BORDER, corner_radius=12,
            segmented_button_selected_color=T.ACCENT, segmented_button_selected_hover_color=T.ACCENT_HOVER,
            anchor="w", command=self._on_tab_change)
        self.tabs.grid(row=2, column=0, sticky="nsew")
        self._build_logs_tab(self.tabs.add("Logs"))
        self._build_health_tab(self.tabs.add("Health"))
        self._build_settings_tab(self.tabs.add("Settings"))

    def _build_logs_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="we", pady=(0, 8))
        bar.columnconfigure(0, weight=1)
        self.log_filter_entry = ctk.CTkEntry(bar, height=30, placeholder_text="Filter lines…  (Ctrl+F)",
                                             fg_color=T.INPUT, border_color=T.BORDER)
        self.log_filter_entry.grid(row=0, column=0, sticky="we")
        self.log_filter_entry.bind("<KeyRelease>", lambda e: self._refresh_log(force=True))
        self.log_level = ctk.CTkSegmentedButton(bar, values=["All", "Warnings", "Errors"], height=30,
                                                command=lambda _v: self._refresh_log(force=True),
                                                selected_color=T.ACCENT, selected_hover_color=T.ACCENT_HOVER)
        self.log_level.set("All")
        self.log_level.grid(row=0, column=1, padx=(10, 0))
        self.follow = ctk.CTkSwitch(bar, text="Follow", width=80, progress_color=T.ACCENT)
        self.follow.select()
        self.follow.grid(row=0, column=2, padx=(14, 0))
        for i, (text, cmd) in enumerate((("Copy", self._copy_log), ("Clear", self._clear_log))):
            ctk.CTkButton(bar, text=text, width=64, height=30, fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                          hover_color=T.NEUTRAL_BTN_HOVER, command=cmd).grid(row=0, column=3 + i, padx=(8, 0))

        self.log_box = ctk.CTkTextbox(tab, font=T.mono(12), fg_color=T.LOG_BG, text_color=T.TEXT,
                                      border_width=1, border_color=T.BORDER, wrap="none", corner_radius=8)
        self.log_box.grid(row=1, column=0, sticky="nsew")
        self.log_box.tag_config("err", foreground=T.RED)
        self.log_box.tag_config("warn", foreground=T.YELLOW)
        self.log_box.tag_config("ts", foreground="#8b90a0")
        self.log_box.configure(state="disabled")
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.log_box.bind(seq, lambda e: self.after(60, self._sync_follow), add="+")

        self.log_info = ctk.CTkLabel(tab, text="", font=T.font(11), text_color=T.MUTED, anchor="e", height=16)
        self.log_info.grid(row=2, column=0, sticky="e", pady=(4, 0))

    def _build_health_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        self.health_info = ctk.CTkLabel(tab, text="", font=T.font(12), text_color=T.MUTED, anchor="w")
        self.health_info.grid(row=0, column=0, sticky="we", pady=(0, 6))
        self.health = HealthPanel(tab)
        self.health.grid(row=1, column=0, sticky="nsew")

    def _build_settings_tab(self, tab) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        form = ctk.CTkScrollableFrame(tab, fg_color="transparent")
        form.grid(row=0, column=0, sticky="nsew")
        form.columnconfigure(1, weight=1)
        self._settings_form = form
        row = [0]

        def section(text: str) -> None:
            ctk.CTkLabel(form, text=text, font=T.font(11, "bold"), text_color=T.ACCENT, anchor="w").grid(
                row=row[0], column=0, columnspan=2, sticky="w", padx=4, pady=(18 if row[0] else 4, 0))
            row[0] += 1

        def field(label: str, hint: str, widget_factory):
            ctk.CTkLabel(form, text=label, font=T.font(13, "bold"), anchor="w").grid(
                row=row[0], column=0, sticky="nw", padx=(4, 24), pady=(12, 0))
            hint_lbl = ctk.CTkLabel(form, text=hint, font=T.font(11), text_color=T.MUTED, anchor="w", justify="left")
            hint_lbl.grid(row=row[0] + 1, column=0, sticky="nw", padx=(4, 24))
            widget = widget_factory()
            widget.grid(row=row[0], column=1, rowspan=2, sticky="nw", pady=(12, 0))
            row[0] += 2
            return widget, hint_lbl

        def entry(width: int = 420, placeholder: str = ""):
            return lambda: ctk.CTkEntry(form, width=width, height=32, fg_color=T.INPUT, border_color=T.BORDER,
                                        placeholder_text=placeholder)

        section("WHAT TO RUN")
        self.s_wdir, _ = field("Folder", "Relative to the project, or a full path.", entry())
        self.s_entry, _ = field("Entry file", "Relative to the folder.", entry())
        self.s_python, self.s_python_hint = field("Python", "", entry(placeholder="auto"))

        section("STARTING & RESTARTING")
        self.s_auto, _ = field("Auto-start", "Start when the panel opens.",
                               lambda: ctk.CTkSwitch(form, text="", progress_color=T.ACCENT))
        self.s_policy, _ = field("Restart policy", "on-failure = only after a crash\n(non-zero exit code).",
                                 lambda: ctk.CTkSegmentedButton(form, values=list(RESTART_POLICIES), height=32,
                                                                selected_color=T.ACCENT,
                                                                selected_hover_color=T.ACCENT_HOVER))
        self.s_limit, _ = field("Restart limit", "Give up after this many restarts.", entry(100))
        self.s_backoff, _ = field("Restart delay (s)", "Wait before restarting.", entry(100))
        self.s_watchdog, _ = field("Watchdog (s)", "Restart if status.json isn't updated\nfor this long. 0 = off.",
                                   entry(100))

        section("LOGS")
        self.s_logmb, _ = field("Max log size (MB)", "Start a new bot.log past this size.\n0 = never.", entry(100))
        self.s_logkeep, _ = field("Old logs to keep", "bot.log.1 … bot.log.N", entry(100))

        btns = ctk.CTkFrame(form, fg_color="transparent")
        btns.grid(row=row[0], column=1, sticky="w", pady=(20, 0))
        row[0] += 1
        ctk.CTkButton(btns, text="Save changes", height=36, fg_color=T.ACCENT, hover_color=T.ACCENT_HOVER,
                      font=T.font(13, "bold"), command=self._save_settings).pack(side="left")
        ctk.CTkButton(btns, text="Revert", height=36, width=90, fg_color=T.NEUTRAL_BTN, text_color=T.TEXT,
                      hover_color=T.NEUTRAL_BTN_HOVER, command=self._fill_settings).pack(side="left", padx=(8, 0))

        # ---- environment (.env) ----
        section("ENVIRONMENT (.env)")
        self.env_hint = ctk.CTkLabel(form, text="", font=T.font(11), text_color=T.MUTED, anchor="w", justify="left")
        self.env_hint.grid(row=row[0], column=0, columnspan=2, sticky="w", padx=4, pady=(4, 6))
        row[0] += 1
        self.env_box = ctk.CTkTextbox(form, height=150, font=T.mono(12), fg_color=T.INPUT, border_width=1,
                                      border_color=T.BORDER, wrap="none")
        self.env_box.grid(row=row[0], column=0, columnspan=2, sticky="we", padx=(4, 8))
        row[0] += 1
        env_btns = ctk.CTkFrame(form, fg_color="transparent")
        env_btns.grid(row=row[0], column=0, columnspan=2, sticky="w", padx=4, pady=(8, 0))
        row[0] += 1
        self.env_show = ctk.CTkSwitch(env_btns, text="Show values", progress_color=T.ACCENT,
                                      command=self._toggle_env_values)
        self.env_show.pack(side="left")
        self.env_save_btn = ctk.CTkButton(env_btns, text="Save .env", height=32, width=100, fg_color=T.ACCENT,
                                          hover_color=T.ACCENT_HOVER, command=self._save_env)
        self.env_save_btn.pack(side="left", padx=(16, 0))

        # ---- danger zone ----
        danger = ctk.CTkFrame(form, fg_color="transparent", border_width=1, border_color=T.RED, corner_radius=10)
        danger.grid(row=row[0], column=0, columnspan=2, sticky="we", pady=(30, 8), padx=(4, 8))
        danger.columnconfigure(0, weight=1)
        ctk.CTkLabel(danger, text="Remove this bot", font=T.font(13, "bold"), anchor="w").grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 0))
        ctk.CTkLabel(danger, text="Takes it out of bots.json. The bot's files are not deleted.",
                     font=T.font(12), text_color=T.MUTED, anchor="w").grid(row=1, column=0, sticky="w",
                                                                         padx=14, pady=(0, 10))
        ctk.CTkButton(danger, text="Remove", width=100, height=32, fg_color="transparent", border_width=1,
                      border_color=T.RED, text_color=T.RED, hover_color=("#fee2e2", "#2d1214"),
                      command=self._remove).grid(row=0, column=1, rowspan=2, padx=14)

    def _build_statusbar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color="transparent", height=26)
        bar.grid(row=1, column=1, sticky="we", padx=24, pady=(0, 8))
        bar.columnconfigure(0, weight=1)
        self.status_msg = ctk.CTkLabel(bar, text="Ready", font=T.font(12), text_color=T.MUTED, anchor="w")
        self.status_msg.grid(row=0, column=0, sticky="we")
        ctk.CTkLabel(bar, text="Ctrl+N add bot  ·  Ctrl+F filter log  ·  F5 reload bots.json",
                     font=T.font(11), text_color=T.MUTED).grid(row=0, column=1, sticky="e")

    def _bind_keys(self) -> None:
        self.bind("<Control-n>", lambda e: self._open_add_dialog())
        self.bind("<Control-f>", lambda e: self._focus_filter())
        self.bind("<F5>", lambda e: self._load_registry(notify=True))

    # ================================================================ helpers
    def _notify(self, msg: str, level: str = "info") -> None:
        color = {"error": T.RED, "ok": T.GREEN, "warn": T.YELLOW}.get(level, T.MUTED)
        self.status_msg.configure(text=f"{time.strftime('%H:%M:%S')}   {msg}", text_color=color)

    def _read_ui_settings(self) -> dict:
        try:
            return json.loads(self.settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _write_ui_settings(self) -> None:
        if self.state() == "normal":
            self.ui_settings["geometry"] = self.geometry()
        self.ui_settings.update(selected=self.selected, appearance=self.appearance.get())
        try:
            self.settings_path.write_text(json.dumps(self.ui_settings, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _apply_prefs(self) -> None:
        self.alerter.desktop_enabled = bool(self.ui_settings.get("notify_desktop", True))
        self.alerter.webhook_url = str(self.ui_settings.get("webhook_url", ""))

    def _bot_dir(self, name: str) -> Path:
        return self.pm.bot_dir(self.bots[name])

    def _state_of(self, name: str) -> str:
        state = str(self.pm.status(name).get("state", "unknown"))
        if state in ("stopped", "crashed") and not self.pm.entry_exists(name):
            return "missing"
        return state

    def _subtitle(self, name: str, state: str) -> str:
        st = self.pm.status(name)
        if state == "running":
            up = T.fmt_duration(time.time() - st["last_start_ts"])  # type: ignore[operator]
            return f"running · {up}" + ("  ·  re-attached" if st.get("adopted") else "")
        text = {"restarting": "restarting…", "stopping": "stopping…", "missing": "entry file missing",
                "crashed": f"crashed · exit {st.get('last_exit_code')}"}.get(state, "stopped")
        g = self._git.get(name, {})
        if g.get("busy") == "apply":
            return "updating…"
        res = g.get("result")
        return text + ("  ·  update available" if res is not None and res.behind and res.ok else "")

    def _busy(self, func, *args):
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            return func(*args)
        finally:
            self.configure(cursor="")

    @staticmethod
    def _set_button(btn: ctk.CTkButton, enabled: bool, colors, text_color) -> None:
        """Enable/disable a button; disabled buttons turn grey so the state is obvious."""
        if enabled:
            btn.configure(state="normal", fg_color=colors[0], hover_color=colors[1], text_color=text_color)
        else:
            btn.configure(state="disabled", fg_color=T.NEUTRAL_BTN, text_color_disabled=T.MUTED)

    def _show_window(self) -> None:
        self.deiconify()
        self.state("normal")
        self.lift()
        self.attributes("-topmost", True)
        self.after(200, lambda: self.attributes("-topmost", False))
        self.focus_force()

    # ================================================================ registry
    def _load_registry(self, notify: bool = False) -> None:
        if not self.registry_path.exists():
            # First run: start from the shipped example (demo bots), or an empty list.
            example = self.registry_path.with_name("bots.example.json")
            text = example.read_text(encoding="utf-8") if example.exists() else "{}"
            self.registry_path.write_text(text, encoding="utf-8")
        try:
            self.bots = self.pm.load_specs(self.registry_path)
        except ValueError as e:
            messagebox.showerror("bots.json is invalid", f"Could not read bots.json:\n\n{e}", parent=self)
            return

        for card in self.cards.values():
            card.destroy()
        self.cards = {name: BotCard(self.card_list, name, self._select) for name in sorted(self.bots)}
        self._apply_search()
        self._select(self.selected if self.selected in self.bots else None)
        if notify:
            self._notify(f"Reloaded bots.json ({len(self.bots)} bots)", "ok")

    def _apply_search(self) -> None:
        q = self.search.get().strip().lower()
        shown = 0
        for name in sorted(self.cards):
            card = self.cards[name]
            if q in name.lower():
                card.grid(row=shown, column=0, sticky="we", pady=(0, 6), padx=(0, 4))
                shown += 1
            else:
                card.grid_remove()
        if shown == 0 and self.cards:
            self.no_match.grid(row=0, column=0, pady=20)
        else:
            self.no_match.grid_remove()

    def _auto_start(self, skip: List[str]) -> None:
        for name, spec in self.bots.items():
            if spec.auto_start and name not in skip:
                ok, msg = self.pm.start(name)
                self._notify(f"Auto-start {name}: {msg}", "ok" if ok else "error")

    def _save_registry(self, specs: Dict[str, BotSpec]) -> None:
        self.pm.save_specs(self.registry_path, specs)
        self._load_registry()

    # ================================================================ selection
    def _select(self, name: Optional[str]) -> None:
        changed = name != self.selected
        self.selected = name
        for n, card in self.cards.items():
            card.set_selected(n == name)
        if name is None:
            self.detail.grid_remove()
            self.empty_view.grid()
            return
        self.empty_view.grid_remove()
        self.detail.grid()
        if changed:
            self._log_key = self._health_key = ()
            self._fill_settings()
            self._load_env()
        self._refresh_all()

    # ================================================================ actions
    def _start(self) -> None:
        if not self.selected:
            return
        ok, msg = self.pm.start(self.selected)
        self._notify(f"{self.selected}: {msg}", "ok" if ok else "error")
        if not ok:
            messagebox.showerror("Could not start", msg, parent=self)
        self._refresh_all()

    def _stop(self) -> None:
        if self.selected:
            ok, msg = self.pm.stop(self.selected)
            self._notify(f"{self.selected}: {msg}", "ok" if ok else "error")
            self._refresh_all()

    def _restart(self) -> None:
        if self.selected:
            ok, msg = self.pm.restart(self.selected)
            self._notify(f"{self.selected}: {msg}", "ok" if ok else "error")
            self._refresh_all()

    # ---- git updates (manager/git_update.py does the git work on a worker thread) ----
    def _git_state(self, name: str) -> dict:
        return self._git.setdefault(name, {"busy": None, "last_check": 0.0, "result": None,
                                           "announced": "", "manual": False})

    def _in_background(self, func, *args) -> None:
        threading.Thread(target=func, args=args, daemon=True).start()

    def _start_check(self, name: str, manual: bool) -> None:
        spec = self.bots[name]
        g = self._git_state(name)
        if g["busy"]:
            return
        g.update(busy="check", last_check=time.time(), manual=manual)
        wdir = self.pm.bot_dir(spec)
        cfg = spec.update

        def work() -> None:
            try:
                res = git_update.check(wdir, cfg)
            except Exception as e:  # never let a worker die silently
                res = git_update.CheckResult(False, f"Update check failed: {e}")
            self._ui_queue.put(("git_checked", name, res))
        self._in_background(work)

    def _update(self) -> None:
        name = self.selected
        if not name or not self.bots[name].update.git:
            return
        self._notify(f"{name}: checking for updates…")
        self._start_check(name, manual=True)
        self._refresh_all()

    def _auto_check_updates(self) -> None:
        now = time.time()
        for name, spec in self.bots.items():
            cfg = spec.update
            if cfg.git and cfg.auto_check_min > 0:
                g = self._git_state(name)
                if not g["busy"] and now - g["last_check"] >= cfg.auto_check_min * 60:
                    self._start_check(name, manual=False)

    def _on_update_checked(self, name: str, res: "git_update.CheckResult") -> None:
        if name not in self.bots:
            return
        g = self._git_state(name)
        g.update(busy=None, result=res)
        manual = g["manual"]
        if not res.ok:
            # Manual: always say why. Automatic: only once per remote commit, not every few minutes.
            key = f"refused:{res.remote_head or res.message}"
            if manual or g["announced"] != key:
                g["announced"] = key
                self.pm.emit(name, "error", f"{name}: update refused — {res.message}")
            if manual:
                messagebox.showwarning(f"Can't update {name}", res.message, parent=self)
        elif not res.behind:
            if manual:
                self._notify(f"{name}: {res.message}", "ok")
        elif manual:
            if messagebox.askyesno(f"Update {name}?", f"{res.message}.\n\nThe app will stop, update and "
                                   "start again if it was running.", parent=self):
                self._start_apply(name, res)
        else:
            if g["announced"] != res.remote_head:
                g["announced"] = res.remote_head
                self.pm.emit(name, "update_available", f"{name}: {res.message}")
            if self.bots[name].update.auto_pull:
                self._start_apply(name, res)
        self._refresh_all()

    def _start_apply(self, name: str, res: "git_update.CheckResult") -> None:
        spec = self.bots[name]
        g = self._git_state(name)
        if g["busy"]:
            return
        rt = self.pm.runtime[name]
        was_running = rt.is_running()
        g["busy"] = "apply"
        if was_running:
            self._notify(f"{name}: stopping for update…")
            self._busy(self.pm.stop, name, True)
        self._notify(f"{name}: updating…")
        wdir, cfg, head = self.pm.bot_dir(spec), spec.update, res.head

        def work() -> None:
            try:
                out = git_update.apply(wdir, cfg, expected_head=head)
            except Exception as e:
                out = git_update.ApplyResult(False, f"Update failed: {e}")
            self._ui_queue.put(("git_applied", name, out, was_running))
        self._in_background(work)
        self._refresh_all()

    def _on_update_applied(self, name: str, res: "git_update.ApplyResult", was_running: bool) -> None:
        g = self._git_state(name)
        g.update(busy=None, result=None, last_check=time.time())
        if name not in self.bots:
            return
        ok, msg = git_update.finish(self.pm, name, res, was_running)
        if not ok and g["manual"]:
            messagebox.showwarning(f"Update of {name}", msg, parent=self)
        self._refresh_all()

    # ---- updating App Manager itself from its own git clone ----
    SELF_NAME = "App Manager"

    def _can_self_update(self) -> bool:
        return not getattr(sys, "frozen", False) and (self.root_path / ".git").exists()

    def _self_config(self) -> UpdateConfig:
        return UpdateConfig(git=True, branch=str(self.ui_settings.get("self_update_branch") or "main"))

    def _self_busy(self, busy: str) -> None:
        self.b_self_update.configure(state="disabled" if busy else "normal",
                                     text={"check": "Checking…", "apply": "Updating…"}.get(
                                         busy, "⬆  Update App Manager"))

    def _open_web_page(self) -> None:
        """No password needed: whoever sits at this window can already control every app."""
        try:
            webbrowser.open(self.web.open_link())
        except OSError as e:
            messagebox.showwarning("Can't open the web page", str(e), parent=self)

    def _self_update(self) -> None:
        self._self_busy("check")
        self._notify("App Manager: checking for updates…")
        root, cfg = self.root_path, self._self_config()

        def work() -> None:
            try:
                res = git_update.check(root, cfg)
            except Exception as e:
                res = git_update.CheckResult(False, f"Update check failed: {e}")
            self._ui_queue.put(("self_checked", res))
        self._in_background(work)

    def _on_self_checked(self, res: "git_update.CheckResult") -> None:
        if not res.ok:
            self._self_busy("")
            self.pm.emit(self.SELF_NAME, "error", f"{self.SELF_NAME}: update refused — {res.message}")
            messagebox.showwarning("Can't update App Manager", res.message, parent=self)
            return
        if not res.behind:
            self._self_busy("")
            return self._notify(f"{self.SELF_NAME}: {res.message}", "ok")
        if not messagebox.askyesno("Update App Manager?", f"{res.message}.\n\nThe panel will update and "
                                   "restart. Your apps keep running.", parent=self):
            return self._self_busy("")
        self._self_busy("apply")
        self._notify("App Manager: updating…")
        root, cfg, head = self.root_path, self._self_config(), res.head

        def work() -> None:
            try:
                out = git_update.apply(root, cfg, expected_head=head)
            except Exception as e:
                out = git_update.ApplyResult(False, f"Update failed: {e}")
            self._ui_queue.put(("self_applied", out))
        self._in_background(work)

    def _on_self_applied(self, res: "git_update.ApplyResult") -> None:
        self._self_busy("")
        if not res.ok:
            msg = f"{self.SELF_NAME}: update refused — {res.message}"
            self.pm.emit(self.SELF_NAME, "error", msg)
            messagebox.showwarning("Update of App Manager", msg, parent=self)
            return
        msg = f"{self.SELF_NAME}: {res.message}" + "".join(f"; {n}" for n in res.notes)
        self.pm.emit(self.SELF_NAME, "updated" if res.pip_ok else "error", msg)
        self.bridge.record(self.pm.tick())  # get the event into the log before restarting
        if not res.pip_ok:
            messagebox.showwarning("Update of App Manager", msg + "\n\nRestart the panel by hand "
                                          "after fixing this.", parent=self)
            return
        self._restart_panel()

    def _restart_panel(self) -> None:
        """Start a fresh panel (it waits for this one to exit), then quit and leave the apps running."""
        cmd = [sys.executable, str(self.root_path / "run_ui.py"), "--wait-pid", str(os.getpid())]
        if self.state() == "withdrawn":
            cmd.append("--minimized")
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = (subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)  # type: ignore[attr-defined]
        else:
            kwargs["start_new_session"] = True
        try:
            subprocess.Popen(cmd, cwd=str(self.root_path), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, **kwargs)
        except OSError as e:
            messagebox.showwarning("Update of App Manager", f"Updated, but could not restart the panel: "
                                          f"{e}\n\nClose and open it again.", parent=self)
            return
        self._quitting = True
        self._write_ui_settings()
        self.bridge.write_state(self._bridge_snapshot(), closed=True)
        self.tray.stop()
        self.destroy()

    def _start_all(self) -> None:
        started = 0
        for name in sorted(self.bots):
            if not self.pm.runtime[name].is_running() and self.pm.entry_exists(name):
                ok, _ = self.pm.start(name)
                started += ok
        self._notify(f"Started {started} bot(s)", "ok")
        self._refresh_all()

    def _stop_all(self, confirm: bool = True) -> None:
        running = self.pm.running_bots()
        if not running:
            return self._notify("No bots are running")
        if confirm and not messagebox.askyesno("Stop all", f"Stop {len(running)} running bot(s)?", parent=self):
            return
        self.pm.stop_all(wait=False)
        self._notify(f"Stopping {len(running)} bot(s)…")
        self._refresh_all()

    def _open_folder(self) -> None:
        if not self.selected:
            return
        path = self._bot_dir(self.selected)
        if not path.exists():
            return self._notify(f"Folder not found: {path}", "error")
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])

    def _open_add_dialog(self) -> None:
        self._show_window()
        AddBotDialog(self, self.root_path, self.bots.keys(), self._add_bot)

    def _add_bot(self, spec: BotSpec, template: Optional[str]) -> None:
        specs = dict(self.bots)
        specs[spec.name] = spec
        self._save_registry(specs)
        self._select(spec.name)
        env_text = (self._bot_dir(spec.name) / ENV_FILE)
        needs_setup = template and env_text.exists() and re.search(r"^\w+=\s*$", env_text.read_text("utf-8"), re.M)
        if needs_setup:
            self.tabs.set("Settings")
            self.env_show.select()
            self._toggle_env_values()
            self._settings_form._parent_canvas.yview_moveto(1.0)
            self._notify(f"Created {spec.name}. Fill in the empty values in .env below, Save .env, then Start.", "warn")
        else:
            self._notify(f"Added {spec.name}" + (f" from the '{template}' template" if template else ""), "ok")

    def _remove(self) -> None:
        name = self.selected
        if not name:
            return
        msg = f"Remove '{name}' from bots.json?\n\nThe bot's files are not deleted."
        if self.pm.runtime[name].is_running():
            msg += "\nIt is running and will be stopped."
        if not messagebox.askyesno("Remove bot", msg, icon="warning", parent=self):
            return
        specs = dict(self.bots)
        specs.pop(name, None)
        self._busy(self._save_registry, specs)
        self._notify(f"Removed {name}", "ok")

    # ================================================================ preferences
    def _open_prefs(self) -> None:
        prefs = dict(self.ui_settings)
        prefs["start_with_windows"] = autostart.is_enabled()
        PreferencesDialog(self, prefs, self.tray.icon is not None, autostart.SUPPORTED, self._save_prefs)

    def _save_prefs(self, prefs: dict) -> None:
        wants_autostart = prefs.pop("start_with_windows")
        self.ui_settings.update(prefs)
        self._apply_prefs()
        self._write_ui_settings()
        if autostart.SUPPORTED and wants_autostart != autostart.is_enabled():
            try:
                autostart.set_enabled(wants_autostart, self.root_path)
            except OSError as e:
                return self._notify(f"Could not change 'Start with Windows': {e}", "error")
        self._notify("Preferences saved", "ok")

    # ================================================================ settings tab
    def _fill_settings(self) -> None:
        if not self.selected:
            return
        spec = self.bots[self.selected]
        for widget, value in ((self.s_wdir, spec.working_dir), (self.s_entry, spec.entry),
                              (self.s_python, spec.python),
                              (self.s_limit, str(spec.restart_limit)),
                              (self.s_backoff, f"{spec.restart_backoff_sec:g}"),
                              (self.s_watchdog, str(spec.watchdog_sec)),
                              (self.s_logmb, f"{spec.log_max_mb:g}"),
                              (self.s_logkeep, str(spec.log_backups))):
            if widget.get():  # (deleting while the placeholder shows would erase the placeholder)
                widget.delete(0, "end")
            if value:
                widget.insert(0, value)
        self.s_auto.select() if spec.auto_start else self.s_auto.deselect()
        self.s_policy.set(spec.restart_policy)
        self.s_python_hint.configure(text="Empty = the bot's own .venv if it has\none, else the panel's Python.\n"
                                          f"Now: {self.pm.describe_python(spec)}")

    def _save_settings(self) -> None:
        if not self.selected:
            return
        name = self.selected
        try:
            limit, watchdog, keep = int(self.s_limit.get()), int(self.s_watchdog.get()), int(self.s_logkeep.get())
            backoff, log_mb = float(self.s_backoff.get()), float(self.s_logmb.get())
            if min(limit, watchdog, keep, backoff, log_mb) < 0:
                raise ValueError
        except ValueError:
            return self._notify("Numbers must be zero or more (restart limit, delays, log settings)", "error")
        if 0 < watchdog < 5:
            return self._notify("Watchdog must be 0 (off) or at least 5 seconds", "error")
        wdir, entry = self.s_wdir.get().strip(), self.s_entry.get().strip()
        if not wdir or not entry:
            return self._notify("Folder and entry file can't be empty", "error")

        spec = BotSpec(name=name, working_dir=Path(wdir).as_posix(), entry=Path(entry).as_posix(),
                       auto_start=bool(self.s_auto.get()), restart_policy=self.s_policy.get(),
                       restart_limit=limit, restart_backoff_sec=backoff, python=self.s_python.get().strip(),
                       watchdog_sec=watchdog, log_max_mb=log_mb, log_backups=keep,
                       update=self.bots[name].update)
        specs = dict(self.bots)
        specs[name] = spec
        self._save_registry(specs)
        self._fill_settings()
        if not self.pm.entry_exists(name):
            self._notify(f"Saved — but {spec.entry_path} doesn't exist", "warn")
        elif self.pm.runtime[name].is_running():
            self._notify(f"Saved settings for {name}. Restart the bot to apply folder/entry/Python changes.", "ok")
        else:
            self._notify(f"Saved settings for {name}", "ok")

    # ---- .env editor ----
    def _env_path(self) -> Optional[Path]:
        return self._bot_dir(self.selected) / ENV_FILE if self.selected else None

    def _load_env(self) -> None:
        path = self._env_path()
        if path is None:
            return
        try:
            self._env_text = path.read_text(encoding="utf-8-sig")
        except OSError:
            self._env_text = ""
        self.env_show.deselect()
        self._toggle_env_values()
        state = "exists" if path.exists() else "will be created when you save"
        self.env_hint.configure(text=f"KEY=VALUE per line, passed to the bot as environment variables "
                                     f"(e.g. DISCORD_TOKEN=…).\n{path}  ({state}) — ignored by git, so tokens "
                                     f"stay on this PC.")

    def _toggle_env_values(self) -> None:
        shown = bool(self.env_show.get())
        if self._env_shown and not shown:  # keep unsaved edits when hiding
            self._env_text = self.env_box.get("1.0", "end-1c")
        self._env_shown = shown
        self.env_box.configure(state="normal")
        self.env_box.delete("1.0", "end")
        text = getattr(self, "_env_text", "")
        if shown:
            self.env_box.insert("1.0", text)
        else:
            self.env_box.insert("1.0", mask_env(text) if text.strip() else "# No settings yet. "
                                                                          "Turn on 'Show values' to edit.")
            self.env_box.configure(state="disabled")
        self._set_button(self.env_save_btn, shown, (T.ACCENT, T.ACCENT_HOVER), "#ffffff")

    def _save_env(self) -> None:
        path = self._env_path()
        if path is None or not self.env_show.get():
            return
        text = self.env_box.get("1.0", "end-1c").rstrip() + "\n"
        bad = invalid_lines(text)
        if bad:
            return self._notify(f"Line {bad[0]} of .env isn't KEY=VALUE (keys: letters, digits, _)", "error")
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as e:
            return self._notify(f"Could not save .env: {e}", "error")
        self._env_text = text
        self._load_env()
        running = self.pm.runtime[self.selected].is_running()  # type: ignore[index]
        self._notify("Saved .env" + (" — restart the bot to apply" if running else ""), "ok")

    # ================================================================ logs
    def _focus_filter(self) -> None:
        if self.selected:
            self.tabs.set("Logs")
            self._on_tab_change()
            self.log_filter_entry.focus_set()

    def _sync_follow(self) -> None:
        at_bottom = self.log_box.yview()[1] >= 0.999
        if at_bottom and not self.follow.get():
            self.follow.select()
        elif not at_bottom and self.follow.get():
            self.follow.deselect()

    def _read_log(self) -> Tuple[str, int]:
        p = self._bot_dir(self.selected) / LOG_FILE  # type: ignore[arg-type]
        try:
            with open(p, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - LOG_TAIL_BYTES))
                data = f.read()
        except OSError:
            return "", -1
        if size > LOG_TAIL_BYTES:
            data = data.split(b"\n", 1)[-1]
        return data.decode("utf-8", errors="replace"), size

    def _refresh_log(self, force: bool = False) -> None:
        if not self.selected:
            return
        text, size = self._read_log()
        level, query = self.log_level.get(), self.log_filter_entry.get().strip().lower()
        key = (self.selected, size, len(text), text[-200:], level, query)
        if key == self._log_key and not force:
            return
        self._log_key = key

        lines = classify_log(text.splitlines())
        total = len(lines)
        if level == "Errors":
            lines = [ln for ln in lines if ln[1] == "err"]
        elif level == "Warnings":
            lines = [ln for ln in lines if ln[1] in ("err", "warn")]
        if query:
            lines = [ln for ln in lines if query in ln[0].lower()]

        box = self.log_box
        y = box.yview()[0]
        box.configure(state="normal")
        box.delete("1.0", "end")
        if size < 0:
            box.insert("end", f"No {LOG_FILE} yet — start the bot and its output will appear here.")
        elif not lines:
            box.insert("end", "Log is empty." if total == 0 else "No lines match the filter.")
        for line, tag in lines:
            m = TS_RE.match(line)
            if m and not tag:
                box.insert("end", m.group(1), "ts")
                box.insert("end", line[m.end():] + "\n")
            else:
                box.insert("end", line + "\n", tag)
        box.configure(state="disabled")
        if self.follow.get():
            box.see("end")
        else:
            box.yview_moveto(y)

        shown = f"{len(lines):,} of {total:,} lines" if len(lines) != total else f"{total:,} lines"
        spec = self.bots[self.selected]
        rot = f"  ·  rotates at {spec.log_max_mb:g} MB" if spec.log_max_mb > 0 else ""
        self.log_info.configure(text=f"{shown}  ·  {T.fmt_bytes(max(size, 0))} on disk{rot}")

    def _copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log_box.get("1.0", "end-1c"))
        self._notify("Log copied to clipboard", "ok")

    def _clear_log(self) -> None:
        if not self.selected:
            return
        if not messagebox.askyesno("Clear log", f"Empty {LOG_FILE} for {self.selected}?", parent=self):
            return
        p = self._bot_dir(self.selected) / LOG_FILE
        try:
            if p.exists():
                with open(p, "r+b") as f:
                    f.truncate(0)
        except OSError as e:
            return self._notify(f"Could not clear log: {e}", "error")
        self._refresh_log(force=True)
        self._notify("Log cleared", "ok")

    # ================================================================ health
    def _refresh_health(self) -> None:
        if not self.selected:
            return
        p = self._bot_dir(self.selected) / STATE_FILE
        try:
            mtime = p.stat().st_mtime
            raw = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            self.health.show(None, f"No {STATE_FILE} yet.\n\nBots using inferni_sdk write one automatically —\n"
                                   "see README.md.")
            self.health_info.configure(text="")
            return
        running = self.pm.runtime[self.selected].is_running()
        age = time.time() - mtime
        watchdog = self.bots[self.selected].watchdog_sec
        if not running:
            self.health_info.configure(text=f"Bot is not running — last known state from {T.fmt_duration(age)} ago",
                                       text_color=T.MUTED)
        elif age > (watchdog or 15):
            extra = f" (watchdog restarts at {watchdog}s)" if watchdog else ""
            self.health_info.configure(text=f"⚠  No update for {T.fmt_duration(age)} — the bot may be stuck{extra}",
                                       text_color=T.YELLOW)
        else:
            extra = f"  ·  watchdog {watchdog}s" if watchdog else ""
            self.health_info.configure(text=f"Live · updated {T.fmt_duration(age)} ago{extra}", text_color=T.GREEN)

        key = (self.selected, mtime, raw)
        if key == self._health_key:
            return
        try:
            data = json.loads(raw)
        except ValueError:
            return  # file is probably mid-write; keep showing the last good state
        self._health_key = key
        self.health.show(data if isinstance(data, dict) else {"value": data}, "status.json is empty.")

    # ================================================================ refresh loop
    def _on_tab_change(self) -> None:
        self._log_key = self._health_key = ()
        self._refresh_all()

    def _refresh_cards(self) -> None:
        counts = {"running": 0, "stopped": 0, "problem": 0}
        for name, card in self.cards.items():
            state = self._state_of(name)
            card.update_state(state, self._subtitle(name, state))
            if state in ("running", "stopping"):
                counts["running"] += 1
            elif state in ("crashed", "missing", "restarting"):
                counts["problem"] += 1
            else:
                counts["stopped"] += 1
        parts = [f"{counts['running']} running", f"{counts['stopped']} stopped"]
        if counts["problem"]:
            parts.append(f"{counts['problem']} need attention")
        text = "  ·  ".join(parts) if self.cards else "No bots yet"
        self.summary.configure(text=text)
        self.tray.set_tooltip(f"Inferni App Manager — {text}")

    def _refresh_detail(self) -> None:
        name = self.selected
        if not name or self.state() == "withdrawn":
            return
        spec = self.bots[name]
        st = self.pm.status(name)
        state = self._state_of(name)
        running = state == "running"

        self.h_name.configure(text=name)
        self.h_pill.set_state(state)
        self.h_entry.configure(text=spec.entry_path + (f"   ·   {st['python']}" if st.get("python") else ""))
        self._set_button(self.b_start, state in ("stopped", "crashed"), ("#16a34a", "#15803d"), "#ffffff")
        self._set_button(self.b_stop, state in ("running", "restarting", "stopping"), ("#dc2626", "#b91c1c"),
                         "#ffffff")
        updating = bool(self._git.get(name, {}).get("busy"))
        if updating:
            self._set_button(self.b_start, False, (), None)
            self._set_button(self.b_stop, False, (), None)
        self._set_button(self.b_restart, state not in ("missing", "stopping") and not updating,
                         (T.NEUTRAL_BTN, T.NEUTRAL_BTN_HOVER), T.TEXT)
        if spec.update.git:
            g = self._git.get(name, {})
            res = g.get("result")
            label = {"check": "Checking…", "apply": "Updating…"}.get(g.get("busy") or "", "")
            if not label:
                label = f"⬆  Update ({res.behind})" if res is not None and res.ok and res.behind else "⬆  Update"
            self.b_update.configure(text=label)
            self._set_button(self.b_update, not updating and state != "stopping",
                             (T.NEUTRAL_BTN, T.NEUTRAL_BTN_HOVER), T.TEXT)
            self.b_update.grid()
        else:
            self.b_update.grid_remove()

        usage = self.pm.usage(name)
        code = st.get("last_exit_code")
        self.stats["PID"].set(str(st["pid"]) if st.get("pid") else "—")
        self.stats["Uptime"].set(T.fmt_duration(time.time() - st["last_start_ts"]) if running else "—")  # type: ignore[operator]
        self.stats["CPU"].set(f"{usage[0]:.1f}%" if usage else "—")
        self.stats["Memory"].set(T.fmt_bytes(usage[1]) if usage else "—")
        self.stats["Restarts"].set(f"{st.get('restarts', 0)} / {spec.restart_limit}",
                                   T.YELLOW if st.get("restarts") else None)
        self.stats["Last exit"].set("—" if code is None else ("?" if code == -1 else str(code)),
                                    T.RED if code not in (None, 0) else None)

        tab = self.tabs.get()
        if tab == "Logs":
            self._refresh_log()
        elif tab == "Health":
            self._refresh_health()

    def _refresh_all(self) -> None:
        self._refresh_cards()
        self._refresh_detail()

    def _handle_event(self, event: Event) -> None:
        level = "error" if event.is_problem else ("ok" if event.kind in ("started", "adopted", "updated") else
                                                  "warn" if event.kind == "update_available" else "info")
        self._notify(event.message, level)
        if event.kind in ("crashed", "gave_up", "stuck", "killed"):
            self.alerter.alert(event.bot, event.message, urgent=event.kind == "gave_up")

    def _poll(self) -> None:
        try:
            events = self.pm.tick()
            self.bridge.record(events)
            for event in events:
                self._handle_event(event)
            self._handle_bridge_requests()
            self._auto_check_updates()
            web = self.web.ensure()
            if web:
                self._notify(web[1], "ok" if web[0] else "error")
            if self.bridge.due():
                self.bridge.write_state(self._bridge_snapshot(), force=True)
            self._refresh_all()
        finally:
            if not self._quitting:
                self.after(POLL_MS, self._poll)

    # ---- requests from other programs (Inferni MCP), see manager/bridge.py ----
    def _bridge_action(self, action: str, name: str) -> Tuple[bool, str]:
        if self._git.get(name, {}).get("busy") == "apply":
            return False, "An update is in progress"
        ok, msg = getattr(self.pm, action)(name)
        self._notify(f"{name}: {msg} (requested by another program)", "ok" if ok else "error")
        return ok, msg

    def _handle_bridge_requests(self) -> None:
        if self.bridge.handle_requests(self._bridge_action, self.bots):
            self.bridge.write_state(self._bridge_snapshot(), force=True)

    def _secrets_of(self, name: str) -> List[str]:
        """The values of an app's .env, so the web panel can hide them in its log."""
        spec = self.bots.get(name)
        return list(load_env_file(self.pm.bot_dir(spec) / ENV_FILE).values()) if spec else []

    def _bridge_snapshot(self) -> Dict[str, dict]:
        apps = {}
        for name, spec in self.bots.items():
            apps[name] = app_snapshot(name, spec, self.pm.status(name), self.pm.usage(name), self.pm.bot_dir(spec))
        return apps

    def _drain_queue(self) -> None:
        """Handle requests from other threads (tray menu, webhook errors) and second launches."""
        try:
            while True:
                item = self._ui_queue.get_nowait()
                if item[0] == "notify":
                    self._notify(item[1], item[2])
                elif item[0] == "git_checked":
                    self._on_update_checked(*item[1:])
                elif item[0] == "git_applied":
                    self._on_update_applied(*item[1:])
                elif item[0] == "self_checked":
                    self._on_self_checked(item[1])
                elif item[0] == "self_applied":
                    self._on_self_applied(item[1])
        except queue.Empty:
            pass
        if self.tray.icon is not None:
            try:
                while True:
                    action = self.tray.actions.get_nowait()
                    if action == "show":
                        self._show_window()
                    elif action == "start_all":
                        self._start_all()
                    elif action == "stop_all":
                        self._stop_all(confirm=False)
                    elif action == "quit":
                        self._quit()
                        return
            except queue.Empty:
                pass
        show_req = self.root_path / SHOW_REQUEST_FILE
        if show_req.exists():
            try:
                show_req.unlink()
            except OSError:
                pass
            self._show_window()
        if not self._quitting:
            self.after(QUEUE_MS, self._drain_queue)

    # ================================================================ shutdown
    def _set_appearance(self, mode: str) -> None:
        ctk.set_appearance_mode(mode)
        self._write_ui_settings()

    def _on_close(self) -> None:
        if self.ui_settings.get("close_to_tray") and self.tray.icon is not None:
            self._write_ui_settings()
            self.withdraw()
            if not self.ui_settings.get("tray_hint_shown"):
                self.tray.notify("Inferni App Manager is still running", "Your bots are still supervised. "
                                                               "Right-click the tray icon to quit.")
                self.ui_settings["tray_hint_shown"] = True
                self._write_ui_settings()
            return
        self._quit()

    def _quit(self) -> None:
        running = self.pm.running_bots()
        if running:
            self._show_window()
            answer = messagebox.askyesnocancel(
                "Quit",
                f"{len(running)} bot(s) still running: {', '.join(running)}\n\n"
                "Stop them before quitting?\n(No = leave them running; the panel re-attaches next time)",
                parent=self,
            )
            if answer is None:
                return
            if answer:
                self._busy(self.pm.stop_all, True)
        self._quitting = True
        self._write_ui_settings()
        self.bridge.write_state(self._bridge_snapshot(), closed=True)
        self.tray.stop()
        self.destroy()
