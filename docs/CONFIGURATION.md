# Configuration

Inferni App Manager is configured by three kinds of files, all in plain text:

| File | Where | Committed to git? | Purpose |
|---|---|---|---|
| `bots.json` | project root | No | Your list of bots and how to run them |
| `bots.example.json` | project root | Yes | Starter list copied to `bots.json` on first run |
| `.env` | each bot's folder | No | Secrets and settings passed to the bot as environment variables |
| `.ui_settings.json` | project root | No | Panel preferences (window, theme, alerts) |

You normally edit all of these from the panel, but they can also be edited by hand.
After editing `bots.json` by hand, press `F5` in the panel to reload it.

---

## `bots.json`

A JSON object. Each key is a bot's display name (letters, digits, space, `_`, `.`, `-`; up to 40
characters); each value describes how to run it.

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

| Field | Type | Default | Description |
|---|---|---|---|
| `working_dir` | string | `"."` | The bot's folder. Relative to the project root, or an absolute path such as `"D:/bots/my_bot"`. The bot runs with this as its current directory, and its `bot.log`, `status.json` and `.env` live here. |
| `entry` | string | (required) | File to run, relative to `working_dir`. Supported: `.py`, `.pyw`, `.bat`, `.cmd`, `.ps1`, `.exe`. |
| `auto_start` | bool | `false` | Start this bot when the panel opens. |
| `restart_policy` | string | `"never"` | `never`: don't restart. `on-failure`: restart when it exits with a non-zero code. `always`: restart whenever it exits, unless you pressed Stop. |
| `restart_limit` | int | `10` | Maximum automatic restarts (crash restarts and watchdog restarts together). Reset when you press Start or Restart. When reached, the panel sends a "gave up" alert. |
| `restart_backoff_sec` | number | `3.0` | Seconds to wait before an automatic restart. |
| `python` | string | `""` | Interpreter for `.py` bots. Empty: the bot's own `.venv`, `venv` or `env` folder if it has one, otherwise the panel's Python. Can be absolute or relative to `working_dir`. |
| `watchdog_sec` | int | `0` | If greater than 0, restart the bot when `status.json` hasn't been updated for this many seconds. `0` turns it off. |
| `log_max_mb` | number | `5.0` | Rotate `bot.log` when it grows past this size. `0` never rotates. |
| `log_backups` | int | `3` | How many rotated logs to keep (`bot.log.1` … `bot.log.N`). `0` truncates without keeping a copy. |
| `update` | object | off | Git updates for this app. See [Git updates](#git-updates) below. |

### How each file type is run

| Extension | Command |
|---|---|
| `.py`, `.pyw` | `<python> -u <entry>` (see `python` above) |
| `.bat`, `.cmd` | `cmd.exe /c <entry>` |
| `.ps1` | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File <entry>` |
| `.exe` / other | run directly |

### Legacy format

Older versions used a single `path` relative to the project root:

```json
"my_bot": { "path": "bots/my_bot/main.py" }
```

This still loads; it is converted to `working_dir` + `entry` the next time the panel saves the file.

### Git updates

If an app's folder is a `git clone`, the panel can update it for you. Turn it on per app:

```json
"my_dashboard": {
  "working_dir": "D:/apps/my_dashboard",
  "entry": "main.py",
  "update": { "git": true, "branch": "main", "auto_check_min": 0 }
}
```

| Field | Type | Default | Description |
|---|---|---|---|
| `git` | bool | `false` | Show the **Update** button for this app. |
| `branch` | string | `"main"` | Branch to follow. The clone must have this branch checked out. |
| `remote` | string | `"origin"` | Remote to pull from. |
| `auto_check_min` | int | `0` | Check for new commits every N minutes and show "update available". `0` = only when you press Update. |
| `auto_pull` | bool | `false` | Also install updates by itself when a check finds some. |

What **Update** does:

1. `git fetch`, then shows how many new commits there are.
2. If there are some, it asks first. Then it stops the app, runs `git pull --ff-only`, and starts
   the app again if it was running.
3. If `requirements.txt` changed, it runs `pip install -r requirements.txt` with the app's own
   `.venv`. Never with the panel's Python. No `.venv`, or pip fails: the app is left stopped and
   the panel tells you why.

It refuses, and changes nothing, when:

- tracked files have local changes (commit or undo them first)
- the clone has commits the remote doesn't have (not a fast-forward)
- HEAD is detached, or another branch is checked out
- the update would add a file where an untracked or git-ignored file already sits

It never resets, stashes or deletes anything. Git-ignored files such as `.env` or data folders
stay as they are. Untracked files don't block an update. Git runs without a console window and
never asks for a password: set up credentials (or use a public repo) first.

Each update, refusal and "update available" is written to the event log.

### Invalid entries

An entry that can't be read (for example a missing `entry`) is skipped and reported in the panel's
status bar; the other bots still load. If the whole file is invalid JSON, the panel shows an error
and keeps the previous list.

---

## `.env` files

Each bot may have a `.env` file in its `working_dir`. The panel reads it every time the bot starts
and adds the values to the bot's environment (on top of the panel's own environment).

```dotenv
# Comments and blank lines are ignored
DISCORD_TOKEN=paste-your-token-here
API_URL=https://api.example.com   # inline comments after whitespace are stripped
export LOG_LEVEL=debug            # an "export " prefix is allowed
GREETING="Hello\nWorld"           # double quotes: \n, \" and \\ escapes
RAW='kept exactly as written'     # single quotes: no escapes
```

Rules:

- Keys must match `[A-Za-z_][A-Za-z0-9_]*`. Lines that are not `KEY=VALUE` are ignored at runtime
  and flagged by the panel's `.env` editor when you save.
- The file is read as UTF-8 (a BOM is fine).
- `.env` and `*.env` are in `.gitignore`. Commit a `.env.example` with **empty** values instead.

### Variables the panel always sets

| Variable | Value |
|---|---|
| `BOT_SUITE` | `1` (lets a bot know it runs under the panel) |
| `BOT_SUITE_NAME` | The bot's name from `bots.json` |
| `BOT_SUITE_DIR` | Absolute path of the bot's folder |
| `BOT_SUITE_STOP_FILE` | Absolute path of the `.stop_request` file the panel creates on Stop |
| `PYTHONPATH` | The project's `sdk/` folder is prepended, so `import inferni_sdk` works |
| `PYTHONUNBUFFERED` | `1`, so output reaches the log immediately |
| `PYTHONIOENCODING` | `utf-8` unless already set |

Values from `.env` are applied last and override any of these.

---

## `.ui_settings.json` (panel preferences)

Written by the panel; you don't need to edit it. Shown here so you know what it stores.

| Key | Meaning |
|---|---|
| `geometry` | Window size and position |
| `selected` | The bot selected when the panel was closed |
| `appearance` | `Dark`, `Light` or `System` |
| `notify_desktop` | Desktop notifications on crashes |
| `webhook_url` | Discord webhook for alerts (**secret**; this file is git-ignored) |
| `close_to_tray` | Closing the window hides it in the tray instead of quitting |
| `tray_hint_shown` | Whether the "still running in the tray" hint has been shown |
| `self_update_branch` | Branch **Update App Manager** follows (default `main`) |

*Start with Windows* is not stored here: it is a value named `InferniAppManager` under
`HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run`, which needs no admin rights.

---

## Files created at runtime

| File | Where | Purpose |
|---|---|---|
| `bot.log`, `bot.log.1…N` | bot folder | The bot's stdout and stderr |
| `status.json` | bot folder | Health written by the bot (SDK or your own code) |
| `.stop_request` | bot folder | Created by the panel to ask the bot to stop |
| `.runtime.json` | project root | Bots this panel started (PID + start time), used to re-attach |
| `.show_request` | project root | A second launch asks the running panel to show its window |
| `ui_crash.log` | project root | Traceback if the panel fails to start |

All of them are in `.gitignore`.
