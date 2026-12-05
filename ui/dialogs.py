"""Modal dialogs: Add bot, Preferences."""
from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path
from tkinter import filedialog
from typing import Callable, Collection, List, Optional

import customtkinter as ctk

from manager.process_manager import ENV_FILE, RESTART_POLICIES, BotSpec
from ui import theme as T
from ui.alerts import post_webhook, valid_webhook

ENTRY_PATTERNS = ("*.py", "*.pyw", "*.bat", "*.cmd", "*.ps1", "*.exe")
PREFERRED_ENTRIES = ("main.py", "bot.py", "app.py", "run.py", "start.bat", "start.cmd")
NAME_RE = re.compile(r"^[A-Za-z0-9_.\- ]{1,40}$")
TEMPLATE_INFO = {
    "basic": "A simple loop that does a job every few seconds.",
    "discord": "discord.py bot with /ping and /uptime. Needs DISCORD_TOKEN.",
}


def find_entries(folder: Path) -> List[str]:
    """Runnable files in the folder (and one level of subfolders), best guesses first."""
    found: List[str] = []
    for pattern in ENTRY_PATTERNS:
        for p in list(folder.glob(pattern)) + list(folder.glob(f"*/{pattern}")):
            if any(part in (".venv", "venv", "__pycache__") for part in p.parts):
                continue
            found.append(p.relative_to(folder).as_posix())
    return sorted(set(found), key=lambda s: (s not in PREFERRED_ENTRIES, "/" in s, s.lower()))


def list_templates(templates_dir: Path) -> List[str]:
    if not templates_dir.is_dir():
        return []
    return sorted(p.name for p in templates_dir.iterdir() if (p / "main.py").exists())


def create_from_template(templates_dir: Path, template: str, target: Path) -> None:
    shutil.copytree(templates_dir / template, target,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".env", "bot.log", "status.json"))
    example = target / ".env.example"
    if example.exists() and not (target / ENV_FILE).exists():
        shutil.copyfile(example, target / ENV_FILE)


class _Modal(ctk.CTkToplevel):
    def __init__(self, master, title: str):
        super().__init__(master)
        self.title(title)
        self.configure(fg_color=T.BG)
        self.resizable(False, False)
        self.transient(master)
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=24, pady=20)
        self.body.columnconfigure(0, weight=1)
        self.bind("<Escape>", lambda e: self.destroy())
        self.after(150, self._activate)

    def _activate(self) -> None:
        self.update_idletasks()
        m = self.master
        x = m.winfo_rootx() + (m.winfo_width() - self.winfo_width()) // 2
        y = m.winfo_rooty() + (m.winfo_height() - self.winfo_height()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.lift()
        try:
            self.grab_set()
        except Exception:  # noqa: BLE001 - window may already be gone
            pass
        self.focus_first()

    def focus_first(self) -> None:
        pass

    def heading(self, title: str, subtitle: str) -> None:
        ctk.CTkLabel(self.body, text=title, font=T.font(20, "bold"), anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ctk.CTkLabel(self.body, text=subtitle, font=T.font(12), text_color=T.MUTED, anchor="w").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))

    @staticmethod
    def label(parent, row: int, text: str) -> ctk.CTkLabel:
        lbl = ctk.CTkLabel(parent, text=text, font=T.font(12, "bold"), text_color=T.MUTED, anchor="w")
        lbl.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 2))
        return lbl

    @staticmethod
    def neutral_button(parent, text: str, command, width: int = 100) -> ctk.CTkButton:
        return ctk.CTkButton(parent, text=text, width=width, height=36, fg_color=T.NEUTRAL_BTN,
                             hover_color=T.NEUTRAL_BTN_HOVER, text_color=T.TEXT, command=command)

    @staticmethod
    def accent_button(parent, text: str, command, width: int = 120) -> ctk.CTkButton:
        return ctk.CTkButton(parent, text=text, width=width, height=36, fg_color=T.ACCENT,
                             hover_color=T.ACCENT_HOVER, font=T.font(13, "bold"), command=command)


class AddBotDialog(_Modal):
    """on_create(spec, template_name_or_None)"""

    def __init__(self, master, project_root: Path, existing: Collection[str],
                 on_create: Callable[[BotSpec, Optional[str]], None]):
        super().__init__(master, "Add bot")
        self.root_path = project_root
        self.templates_dir = project_root / "templates"
        self.templates = list_templates(self.templates_dir)
        self.existing = set(existing)
        self.on_create = on_create
        self.folder: Optional[Path] = None
        body = self.body

        self.heading("Add a bot", "Start from a template, or point the panel at an existing bot.")
        modes = (["New from template"] if self.templates else []) + ["Existing folder"]
        self.mode = ctk.CTkSegmentedButton(body, values=modes, height=32, command=lambda _v: self._show_mode(),
                                           selected_color=T.ACCENT, selected_hover_color=T.ACCENT_HOVER)
        self.mode.set(modes[0])
        self.mode.grid(row=2, column=0, columnspan=2, sticky="we", pady=(0, 4))

        self.label(body, 3, "Name")
        self.name_entry = ctk.CTkEntry(body, width=400, height=34, placeholder_text="e.g. support_bot",
                                       fg_color=T.INPUT, border_color=T.BORDER)
        self.name_entry.grid(row=4, column=0, columnspan=2, sticky="we")

        # --- template mode ---
        self.tpl_frame = ctk.CTkFrame(body, fg_color="transparent")
        self.tpl_frame.grid(row=5, column=0, columnspan=2, sticky="we")
        self.tpl_frame.columnconfigure(0, weight=1)
        self.label(self.tpl_frame, 0, "Template")
        self.tpl_menu = ctk.CTkOptionMenu(self.tpl_frame, values=self.templates or ["(none)"], height=34,
                                          command=lambda _v: self._update_tpl_info(), fg_color=T.NEUTRAL_BTN,
                                          button_color=T.NEUTRAL_BTN_HOVER, button_hover_color=T.ACCENT,
                                          text_color=T.TEXT, dynamic_resizing=False)
        self.tpl_menu.grid(row=1, column=0, columnspan=2, sticky="we")
        self.tpl_info = ctk.CTkLabel(self.tpl_frame, text="", font=T.font(12), text_color=T.MUTED, anchor="w",
                                     justify="left", wraplength=400)
        self.tpl_info.grid(row=2, column=0, columnspan=2, sticky="we", pady=(4, 0))

        # --- existing-folder mode ---
        self.ex_frame = ctk.CTkFrame(body, fg_color="transparent")
        self.ex_frame.grid(row=5, column=0, columnspan=2, sticky="we")
        self.ex_frame.columnconfigure(0, weight=1)
        self.label(self.ex_frame, 0, "Folder")
        self.folder_lbl = ctk.CTkLabel(self.ex_frame, text="No folder selected", anchor="w", height=34,
                                       fg_color=T.INPUT, corner_radius=6, text_color=T.MUTED, padx=10)
        self.folder_lbl.grid(row=1, column=0, sticky="we")
        self.neutral_button(self.ex_frame, "Browse…", self._browse, 90).grid(row=1, column=1, padx=(8, 0))
        self.label(self.ex_frame, 2, "Entry file")
        self.entry_menu = ctk.CTkOptionMenu(self.ex_frame, values=["(pick a folder first)"], height=34,
                                            state="disabled", fg_color=T.NEUTRAL_BTN,
                                            button_color=T.NEUTRAL_BTN_HOVER, button_hover_color=T.ACCENT,
                                            text_color=T.TEXT, dynamic_resizing=False)
        self.entry_menu.grid(row=3, column=0, columnspan=2, sticky="we")

        self.label(body, 6, "If it stops by itself")
        self.policy = ctk.CTkSegmentedButton(body, values=list(RESTART_POLICIES), height=32,
                                             selected_color=T.ACCENT, selected_hover_color=T.ACCENT_HOVER)
        self.policy.set("on-failure")
        self.policy.grid(row=7, column=0, columnspan=2, sticky="we")

        self.auto_start = ctk.CTkSwitch(body, text="Start automatically when the panel opens",
                                        progress_color=T.ACCENT)
        self.auto_start.grid(row=8, column=0, columnspan=2, sticky="w", pady=(16, 0))

        self.error = ctk.CTkLabel(body, text="", text_color=T.RED, font=T.font(12), anchor="w",
                                  wraplength=400, justify="left")
        self.error.grid(row=9, column=0, columnspan=2, sticky="we", pady=(10, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.grid(row=10, column=0, columnspan=2, sticky="e", pady=(6, 0))
        self.neutral_button(btns, "Cancel", self.destroy).pack(side="left")
        self.accent_button(btns, "Add bot", self._create).pack(side="left", padx=(8, 0))

        self.bind("<Return>", lambda e: self._create())
        self._update_tpl_info()
        self._show_mode()

    def focus_first(self) -> None:
        self.name_entry.focus_set()

    def _show_mode(self) -> None:
        template_mode = self.mode.get() == "New from template"
        (self.tpl_frame.grid if template_mode else self.tpl_frame.grid_remove)()
        (self.ex_frame.grid_remove if template_mode else self.ex_frame.grid)()
        self.error.configure(text="")

    def _update_tpl_info(self) -> None:
        tpl = self.tpl_menu.get()
        self.tpl_info.configure(text=f"{TEMPLATE_INFO.get(tpl, '')}\nCreates bots/<name>/ with a ready-to-run main.py.")

    def _browse(self) -> None:
        start = self.root_path / "bots"
        folder = filedialog.askdirectory(parent=self, title="Select the bot's folder",
                                         initialdir=str(start if start.exists() else self.root_path))
        if not folder:
            return
        self.folder = Path(folder).resolve()
        self.folder_lbl.configure(text=self._display_path(self.folder), text_color=T.TEXT)
        entries = find_entries(self.folder)
        if entries:
            self.entry_menu.configure(values=entries, state="normal")
            self.entry_menu.set(entries[0])
            self.error.configure(text="")
        else:
            self.entry_menu.configure(values=["(no .py/.bat/.ps1/.exe found)"], state="disabled")
            self.entry_menu.set("(no .py/.bat/.ps1/.exe found)")
            self.error.configure(text="That folder has no runnable files.")
        if not self.name_entry.get().strip():
            self.name_entry.insert(0, self.folder.name)

    def _display_path(self, p: Path) -> str:
        try:
            return p.relative_to(self.root_path).as_posix()
        except ValueError:
            return str(p)

    def _create(self) -> None:
        name = self.name_entry.get().strip()
        if not NAME_RE.match(name):
            return self.error.configure(text="Name: letters, numbers, spaces, - _ . (max 40).")
        if name in self.existing:
            return self.error.configure(text=f"A bot called '{name}' already exists.")

        template: Optional[str] = None
        if self.mode.get() == "New from template":
            template = self.tpl_menu.get()
            folder_name = re.sub(r"\s+", "_", name)
            target = self.root_path / "bots" / folder_name
            if target.exists():
                return self.error.configure(text=f"bots/{folder_name} already exists. Pick another name, "
                                                 "or use 'Existing folder'.")
            try:
                create_from_template(self.templates_dir, template, target)
            except OSError as e:
                return self.error.configure(text=f"Could not create the bot: {e}")
            wdir, entry = f"bots/{folder_name}", "main.py"
        else:
            if self.folder is None:
                return self.error.configure(text="Choose the bot's folder.")
            if str(self.entry_menu.cget("state")) == "disabled":
                return self.error.configure(text="Choose an entry file.")
            wdir, entry = self._display_path(self.folder), self.entry_menu.get()

        spec = BotSpec(name=name, working_dir=wdir, entry=entry, auto_start=bool(self.auto_start.get()),
                       restart_policy=self.policy.get())
        self.grab_release()
        self.destroy()
        self.on_create(spec, template)


class PreferencesDialog(_Modal):
    """on_save(dict) with keys: notify_desktop, webhook_url, close_to_tray, start_with_windows"""

    def __init__(self, master, prefs: dict, tray_available: bool, autostart_supported: bool,
                 on_save: Callable[[dict], None]):
        super().__init__(master, "Preferences")
        self.on_save = on_save
        body = self.body
        self.heading("Preferences", "Alerts and how the panel starts and closes.")

        def switch(row: int, text: str, value: bool, enabled: bool = True, hint: str = "") -> ctk.CTkSwitch:
            sw = ctk.CTkSwitch(body, text=text, progress_color=T.ACCENT)
            sw.grid(row=row, column=0, columnspan=2, sticky="w", pady=(12, 0))
            sw.select() if value else sw.deselect()
            if not enabled:
                sw.configure(state="disabled")
            if hint:
                ctk.CTkLabel(body, text=hint, font=T.font(11), text_color=T.MUTED, anchor="w", justify="left",
                             wraplength=420).grid(row=row + 1, column=0, columnspan=2, sticky="w", padx=(48, 0))
            return sw

        ctk.CTkLabel(body, text="ALERTS", font=T.font(11, "bold"), text_color=T.ACCENT, anchor="w").grid(
            row=2, column=0, sticky="w", pady=(6, 0))
        self.sw_desktop = switch(3, "Desktop notification when a bot crashes or gets stuck",
                                 prefs.get("notify_desktop", True), tray_available,
                                 "" if tray_available else "Needs the tray icon (pip install pystray pillow).")
        self.label(body, 5, "Discord webhook for alerts (optional)")
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.grid(row=6, column=0, columnspan=2, sticky="we")
        row.columnconfigure(0, weight=1)
        self.webhook = ctk.CTkEntry(row, width=330, height=34, fg_color=T.INPUT, border_color=T.BORDER, show="•",
                                    placeholder_text="https://discord.com/api/webhooks/…")
        self.webhook.grid(row=0, column=0, sticky="we")
        if prefs.get("webhook_url"):
            self.webhook.insert(0, prefs["webhook_url"])
        self.neutral_button(row, "Test", self._test, 70).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkLabel(body, text="Discord channel → Edit Channel → Integrations → Webhooks → New Webhook → Copy URL.\n"
                                "Saved only on this PC (.ui_settings.json, ignored by git).",
                     font=T.font(11), text_color=T.MUTED, anchor="w", justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))

        ctk.CTkLabel(body, text="WINDOW", font=T.font(11, "bold"), text_color=T.ACCENT, anchor="w").grid(
            row=8, column=0, sticky="w", pady=(18, 0))
        self.sw_tray = switch(9, "Closing the window keeps the panel running in the tray",
                              prefs.get("close_to_tray", False) and tray_available, tray_available,
                              "Bots keep being supervised. Quit from the tray icon's menu.")
        self.sw_autostart = switch(11, "Start with Windows (in the tray)", prefs.get("start_with_windows", False),
                                   autostart_supported, "Opens the panel minimized when you log in, and starts "
                                                        "bots that have Auto-start on.")

        self.msg = ctk.CTkLabel(body, text="", font=T.font(12), anchor="w", wraplength=420, justify="left")
        self.msg.grid(row=13, column=0, columnspan=2, sticky="we", pady=(12, 0))
        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.grid(row=14, column=0, columnspan=2, sticky="e", pady=(6, 0))
        self.neutral_button(btns, "Cancel", self.destroy).pack(side="left")
        self.accent_button(btns, "Save", self._save, 100).pack(side="left", padx=(8, 0))

    def _test(self) -> None:
        url = self.webhook.get().strip()
        if not valid_webhook(url):
            return self.msg.configure(text="That doesn't look like a Discord webhook URL.", text_color=T.RED)
        self.msg.configure(text="Sending test message…", text_color=T.MUTED)

        def run() -> None:
            ok, detail = post_webhook(url, "✅ Inferni App Manager test alert — webhook is working.")
            text, color = ("Test message sent. Check your channel.", T.GREEN) if ok else (f"Failed: {detail}", T.RED)
            self.after(0, lambda: self.msg.winfo_exists() and self.msg.configure(text=text, text_color=color))

        threading.Thread(target=run, daemon=True).start()

    def _save(self) -> None:
        url = self.webhook.get().strip()
        if url and not valid_webhook(url):
            return self.msg.configure(text="That doesn't look like a Discord webhook URL.", text_color=T.RED)
        prefs = {
            "notify_desktop": bool(self.sw_desktop.get()),
            "webhook_url": url,
            "close_to_tray": bool(self.sw_tray.get()),
            "start_with_windows": bool(self.sw_autostart.get()),
        }
        self.grab_release()
        self.destroy()
        self.on_save(prefs)
