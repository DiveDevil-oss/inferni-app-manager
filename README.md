# Inferni App Manager

**Self-host and supervise your apps, Discord bots and Python scripts on Windows from one desktop control panel.**

[![Discord](https://img.shields.io/badge/Discord-Join%20Inferni-5865F2?logo=discord&logoColor=white)](https://discord.gg/WW8snzSW68)
[![Website](https://img.shields.io/badge/website-infernicantavit.com-ff6a00)](https://infernicantavit.com)
![Platform: Windows 10/11](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776AB)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Inferni App Manager is a free, open-source app manager and process supervisor for Windows, made by
[Inferni](https://infernicantavit.com). Run several bots and apps on one PC, then start, stop and restart
them, watch their live logs, CPU and memory, and let it restart one automatically when it crashes or
freezes. You get a desktop or Discord webhook alert when that happens, all from one window or the
system tray. Think of it as a simple, GUI alternative to PM2, NSSM or a pile of console windows for
hosting bots at home.

Bots can be anything runnable: Python scripts (with or without their own virtual environment),
`.bat` / `.cmd` / `.ps1` scripts, or `.exe` files. Python bots can optionally use the small
bundled SDK for health reporting and clean shutdown.

**Good for:** hosting Discord bots (discord.py) on your own PC, keeping Telegram, Twitch or trading
bots running 24/7, and supervising any long-running Python script or worker with auto-restart and logs.

![Inferni App Manager control panel on Windows: three bots in the sidebar, live stats (PID, uptime, CPU, memory, restarts), Update buttons for a bot and for App Manager itself, and a live log with warnings highlighted](docs/screenshot.png)

---

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Running the panel](#running-the-panel)
- [Web panel](#web-panel)
- [Adding bots](#adding-bots)
- [Writing a bot with the SDK](#writing-a-bot-with-the-sdk)
- [Configuration (`bots.json`)](#configuration-botsjson)
- [Secrets and `.env` files](#secrets-and-env-files)
- [Crash alerts](#crash-alerts)
- [Re-branding](#re-branding)
- [Building a standalone `.exe`](#building-a-standalone-exe)
- [Running the tests](#running-the-tests)
- [Project layout](#project-layout)
- [Troubleshooting](#troubleshooting)
- [Further documentation](#further-documentation)
- [Community and support](#community-and-support)
- [License](#license)

---

## Features

| | |
|---|---|
| **Bot cards** | Sidebar with a live status dot and uptime per bot, search, Start all / Stop all |
| **Live stats** | PID, uptime, CPU, memory, restarts, last exit code |
| **Logs tab** | Live `bot.log` with errors/tracebacks in red and warnings in yellow; filter, follow, copy, clear |
| **Health tab** | The bot's `status.json` shown as status lights, with a warning if it stops updating |
| **Settings tab** | Folder, entry file, Python, auto-start, restart policy, watchdog, log rotation, and a `.env` editor |
| **Secrets** | Each bot's `.env` file (ignored by git) is passed to it as environment variables |
| **Own Python per bot** | A bot with its own `.venv` uses it automatically, or you can pick a Python |
| **Auto-restart** | `never` / `on-failure` / `always`, with a delay and a limit |
| **Watchdog** | Restarts a bot whose `status.json` stops updating (it is probably stuck) |
| **Log rotation** | `bot.log` rolls over to `bot.log.1…N` at a size you choose (default 5 MB, keep 3) |
| **Survives closing** | Bots you leave running are re-attached the next time the panel opens, with no duplicates |
| **Alerts** | Desktop notification and/or a Discord webhook message when a bot crashes, gets stuck or gives up |
| **Tray** | Close to tray, Start/Stop all from the tray menu, and *Start with Windows* |
| **Templates** | *Add bot → New from template*: a basic bot or a Discord bot, ready to run |
| **Single instance** | Opening the panel a second time brings the existing window to the front |
| **Git updates** | **Update** button for apps that are git clones: fetch, fast-forward pull, reinstall requirements, restart. Refuses on local changes. Optional periodic check |
| **Self-update** | **Update App Manager** pulls the panel's own repo and restarts it; your apps keep running |

Keyboard shortcuts: `Ctrl+N` add bot · `Ctrl+F` filter log · `F5` reload `bots.json`

## Requirements

- **Windows 10 or 11** (the panel uses Windows consoles, the registry and `taskkill`; the process
  manager and SDK also run on Linux/macOS, which is how parts of the test suite can run there, but
  the panel itself is built for Windows)
- **Python 3.9+** with Tkinter (included in the python.org installer)
- Python packages from `requirements.txt`:
  - `customtkinter`: the UI
  - `psutil`: CPU/memory stats and re-attaching to running bots (optional but recommended)
  - `pystray` + `pillow`: tray icon and desktop notifications (optional)
  - `discord.py`: only needed by the Discord template bot

## Installation

```powershell
git clone https://github.com/DiveDevil-oss/inferni-app-manager.git
cd inferni-app-manager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Running the panel

```powershell
python run_ui.py
```

| How | What it does |
|---|---|
| `python run_ui.py` | Opens the panel |
| `python run_ui.py --minimized` | Starts hidden in the tray (used by *Start with Windows*) |
| `start_silent.cmd` | Double-click to open the panel with no console window (uses `.venv` if present). Tip: make a desktop shortcut to it and set *Run: Minimized* to hide even the brief launcher flash |
| `InferniAppManager.exe` | The packaged app, see [Building a standalone `.exe`](#building-a-standalone-exe) |

On first run the panel creates `bots.json` from `bots.example.json`, which contains two demo bots
(`demo_bot` and `demo_rag_bot`) so you can try it straight away. If the panel ever fails to open,
the error is saved to `ui_crash.log`.

## Web panel

A page in your browser with the same start, stop, restart and log. Press **Open web page** in the sidebar:
it switches the page on and signs you in, no password needed. It answers on this PC only.

To sign in at <http://127.0.0.1:8795> yourself, set a password:

```
.venv\Scripts\python.exe setup_web_panel.py
```

That set-up can also add an [AMP](https://cubecoders.com/AMP) panel. All instances its user may see are
shown; only the ones you name can be controlled. Use an AMP user with as few rights as possible. AMP logs
are not shown yet.

## Adding bots

Click **＋ Add bot** (or `Ctrl+N`). You can:

1. **Use an existing folder.** Pick the bot's folder and its entry file (`main.py`, `bot.py`,
   `start.bat`, …). The folder can be anywhere on disk; it does not have to be inside this project.
2. **Create one from a template.** Choose `basic` or `discord`. The template is copied to
   `bots/<name>/`, and its `.env.example` becomes `.env` so you can fill in settings right away.

Then select the bot and use **Start / Stop / Restart**. Everything about the bot can be changed
later in its **Settings** tab.

### Discord bot in 3 steps

1. *Add bot → New from template → discord*.
2. Paste your bot token after `DISCORD_TOKEN=` in the `.env` editor that opens, then click **Save .env**.
   (Get a token from the [Discord Developer Portal](https://discord.com/developers/applications) →
   your application → *Bot* → *Reset Token*.)
3. Press **Start**. The Health tab shows `discord: connected`, latency and server count.

Invite the bot to a server with the `bot` and `applications.commands` scopes. Slash commands can take
a minute to appear the first time.

## Writing a bot with the SDK

Bots don't need the SDK, but it adds health reporting, clean shutdown and watchdog support.
The panel puts `sdk/` on `PYTHONPATH`, so just import it:

```python
from inferni_sdk import InferniApp

with InferniApp() as bot:                          # status "starting" → "stopped" / "error" automatically
    token = bot.env("API_TOKEN", required=True)  # from the bot's .env; clear error if missing
    bot.status(bot="running")
    while bot.sleep(5):                          # returns False when you press Stop in the panel
        bot.log.info("did some work")            # timestamped, coloured by level in the Logs tab
        bot.status(jobs_done=42)                 # shows up in the Health tab
```

- **Stopping:** Stop asks the bot to shut down (a `.stop_request` file plus Ctrl+Break). Loops using
  `bot.sleep()` / `bot.should_stop` end cleanly; anything else gets a `KeyboardInterrupt`. Bots that
  ignore it are force-killed after 5 seconds.
- **asyncio bots (discord.py):** use `InferniApp(interrupt_main=False)` and close your client in an
  `@bot.on_stop` callback. See `templates/discord/main.py`.
- **Watchdog:** if you turn it on for a bot, call `bot.status(...)` or `bot.heartbeat()` regularly,
  or use `bot.start_heartbeat()`.
- **Running by hand:** SDK bots also run outside the panel (`python main.py`); stop them with Ctrl+C.

Full API reference: [docs/SDK.md](docs/SDK.md).

### Status lights

Values in `status.json` like `running` / `connected` / `ready` show green, `starting` / `loading` /
`degraded` yellow, `error` / `disconnected` red, and `offline` / `stopped` grey. A key containing
`error` (such as `last_error`) is red whenever it has a value. Nested objects are fine.

## Configuration (`bots.json`)

`bots.json` is your local list of bots. It is **not committed to git** because it usually contains
local paths; `bots.example.json` is the committed starting point.

```json
{
  "my_bot": {
    "working_dir": "bots/my_bot",
    "entry": "main.py",
    "auto_start": false,
    "restart_policy": "on-failure",
    "restart_limit": 10,
    "restart_backoff_sec": 3,
    "python": "",
    "watchdog_sec": 0,
    "log_max_mb": 5,
    "log_backups": 3
  }
}
```

Everything can be edited in the Settings tab. Every field is described in
[docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### Updating apps from git

If an app's folder is a git clone, add `"update": {"git": true, "branch": "main"}` to it. The app
gets an **Update** button: push from your main PC, press Update on the other PC, done. It only
fast-forwards and refuses (changing nothing) if the folder has local changes. Add
`"auto_check_min": 15` to check every 15 minutes. Details:
[docs/CONFIGURATION.md](docs/CONFIGURATION.md#git-updates).

**Update App Manager** (sidebar) does the same for the panel itself when it runs from a git clone,
then restarts the panel. Running apps are left running.

## Secrets and `.env` files

Each bot can have a `.env` file in its folder (`KEY=VALUE` per line). The panel passes those values
to the bot as environment variables, and the Settings tab has an editor for it with values hidden by
default.

- `.env` files are ignored by git (`.gitignore`). Never commit real tokens.
- Templates ship a `.env.example` with **empty placeholders**; copy it to `.env` and fill it in.
- If a token was ever committed or shared, revoke it with the provider and create a new one.

## Crash alerts

Open **Preferences** to turn on:

- **Desktop notifications** (needs `pystray` + `pillow`)
- **Discord webhook alerts:** paste a webhook URL
  (*Discord channel → Edit Channel → Integrations → Webhooks → New Webhook → Copy URL*) and click
  **Test**. Alerts are limited to one per bot per minute, except "gave up restarting", which always
  sends.

The webhook URL is stored only in `.ui_settings.json`, which git ignores.

## Re-branding

The panel uses Inferni branding. Change it in [`ui/theme.py`](ui/theme.py):

```python
BRAND_NAME = "INFERNI"                   # big title in the sidebar
BRAND_TAGLINE = "APP MANAGER"            # small line under the title
BRAND_BADGE = "IN"                       # 1-3 letters in the sidebar badge and tray icon
APP_TITLE = "Inferni App Manager"        # window title and tray tooltip
ACCENT = "#ff6a00"                       # accent colour
```

## Building a standalone `.exe`

```powershell
pip install -r requirements-dev.txt
.\build_exe.cmd
```

This creates `InferniAppManager.exe` in the project folder with PyInstaller. Keep it next to
`bots.example.json` / `bots.json`, `bots\`, `sdk\` and `templates\`; to move it, copy the whole folder.
`.py` bots run with their own `.venv`, their Python setting, or Python from `PATH`.
The `.exe` is ignored by git; attach it to a GitHub Release if you want to distribute it.

## Running the tests

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

The tests start real (tiny) bot processes to check stopping, crash restarts, `.env` loading, log
rotation, the watchdog and re-attaching. They take about 25 seconds.

## Project layout

| Path | What it is |
|---|---|
| `run_ui.py` | Entry point: starts the panel |
| `start_silent.cmd` / `build_exe.cmd` | Silent launcher / build the `.exe` |
| `bots.example.json` | Starter bot list, copied to `bots.json` on first run |
| `bots/` | Demo bots (and bots created from templates) |
| `manager/process_manager.py` | Starts, stops and supervises bots |
| `manager/envfile.py` | `.env` parsing and masking |
| `manager/git_update.py` | Safe git updates (fetch, fast-forward pull, requirements) |
| `sdk/inferni_sdk.py` | Helper module for your bots |
| `templates/` | Bot templates used by *Add bot* |
| `ui/control_panel.py` | Main window |
| `ui/widgets.py`, `ui/dialogs.py` | Bot cards, status lights, Add bot and Preferences dialogs |
| `ui/tray.py`, `ui/alerts.py`, `ui/autostart.py` | Tray icon, crash alerts, Start with Windows |
| `ui/theme.py` | Branding, colours and fonts |
| `tests/` | Automated tests |
| `docs/` | Detailed documentation |

Files the panel creates at runtime (all ignored by git): `bots.json`, `bot.log*`, `status.json`,
`.env`, `.stop_request`, `.runtime.json`, `.show_request`, `.ui_settings.json`, `ui_crash.log`.

## Troubleshooting

| Problem | Fix |
|---|---|
| "customtkinter is not installed" | `pip install -r requirements.txt` in the same Python you run the panel with |
| The panel doesn't open | Read `ui_crash.log` in the project folder |
| Bot shows *Entry not found* | Check *Folder* and *Entry file* in the Settings tab; `entry` is relative to `working_dir` |
| "No Python found on PATH" (packaged `.exe`) | Install Python, give the bot its own `.venv`, or set its Python in Settings |
| Bot is force-killed instead of stopping cleanly | Use the SDK (`bot.sleep()` / `on_stop`), or handle Ctrl+Break / `KeyboardInterrupt` yourself |
| Watchdog keeps restarting a bot | The bot must update `status.json` more often than `watchdog_sec`; use `bot.start_heartbeat()` |
| No CPU/memory stats, bots not re-attached after reopening | Install `psutil` |
| No tray icon or notifications | Install `pystray` and `pillow` |
| Discord: "Discord rejected the token" | Reset the token in the Developer Portal and paste the new one into `.env` |

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Further documentation

- [docs/CONFIGURATION.md](docs/CONFIGURATION.md): every `bots.json` field, `.env` syntax, panel preferences
- [docs/SDK.md](docs/SDK.md): full `inferni_sdk` API reference and examples
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how starting, stopping, supervision and re-attaching work
- [CONTRIBUTING.md](CONTRIBUTING.md): development setup and guidelines
- [SECURITY.md](SECURITY.md): handling secrets and reporting vulnerabilities
- [CHANGELOG.md](CHANGELOG.md)

## Community and support

Questions, ideas or bug reports? Join the [Inferni Discord](https://discord.gg/WW8snzSW68),
visit [infernicantavit.com](https://infernicantavit.com), or open an issue on GitHub.

## License

[MIT](LICENSE)
