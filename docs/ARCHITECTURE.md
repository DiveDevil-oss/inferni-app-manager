# Architecture

How Inferni App Manager starts, stops and supervises bots. Useful if you want to change the code or understand
why something behaves the way it does.

## Components

```
run_ui.py ─────────► ui/control_panel.py (ControlPanel, Tk main loop)
                         │
                         ├── manager/process_manager.py (ProcessManager)
                         │       ├── starts bots with subprocess.Popen
                         │       ├── tick(): finishes stops, restarts, watchdog, log rotation
                         │       └── manager/envfile.py (.env parsing)
                         ├── ui/widgets.py, ui/dialogs.py (cards, health lights, dialogs)
                         ├── ui/tray.py   (pystray icon, own thread → queue)
                         ├── ui/alerts.py (desktop + Discord webhook, background threads)
                         └── ui/autostart.py (HKCU Run key)

bots/<name>/main.py ──► sdk/inferni_sdk.py (optional, inside each bot process)
```

Everything in `ProcessManager` runs on the Tk thread and never blocks for long. The panel calls
`tick()` about once a second; it returns a list of `Event`s (`started`, `stopped`, `crashed`,
`restarting`, `gave_up`, `stuck`, `killed`, `adopted`, `error`) that the UI shows in the status bar
and passes to the alerter. Threads owned by pystray and the alerter never touch Tk directly; they
put messages on a queue that the main loop drains every 250 ms.

## Single instance

`run_ui.py` creates a named Windows mutex derived from the project folder path. A second launch
from the same folder writes `.show_request` and exits; the running panel sees the file and brings
its window forward. Two copies of the project in different folders can run side by side.

## Starting a bot

1. Resolve the folder (`working_dir`, relative to the project root or absolute) and the entry file.
2. Build the command (see the table in [CONFIGURATION.md](CONFIGURATION.md#how-each-file-type-is-run)).
   For `.py` bots the interpreter is: the `python` setting → the bot's own `.venv`/`venv`/`env` → the
   panel's Python. Under `pythonw.exe` the panel still launches bots with `python.exe`, because
   `pythonw` processes can't receive Ctrl+Break.
3. Build the environment: the panel's environment + `BOT_SUITE_*` variables + `sdk/` on `PYTHONPATH`
   + the bot's `.env`.
4. Remove any leftover `.stop_request`, rotate the log if needed, and open `bot.log` in true append
   mode (`FILE_APPEND_DATA` on Windows, so rotation by truncation works while the bot is writing).
5. `Popen` with stdout and stderr to the log, stdin from `NUL`, and its own process group
   (`CREATE_NEW_PROCESS_GROUP` on Windows, a new session elsewhere).
6. Record the PID and process start time in `.runtime.json`.

When the panel runs without a console (silent start or packaged `.exe`), `run_ui.py` allocates a
hidden console first. Windows can only deliver Ctrl+Break to processes that share a console with the
sender.

## Stopping a bot

`stop()` returns immediately:

1. Write `.stop_request` in the bot's folder (the SDK polls for it).
2. Send `CTRL_BREAK_EVENT` to the bot's process group (or `SIGTERM` on Linux/macOS).
3. Set a 5-second deadline.

On later ticks, if the process has exited the stop is finished; if the deadline passes, the whole
process tree is killed (`taskkill /F /T` on Windows, `SIGKILL` to the group elsewhere) and a `killed`
event is raised. **Restart** is a stop followed by a start once the old process is gone.

## Supervision

On every tick, for each bot:

1. **Pending stops** are finished or escalated as above.
2. **Exited bots** are reaped. If the bot wasn't stopped by the user and the restart policy allows
   it (`always`, or `on-failure` with a non-zero exit code), a restart is scheduled after
   `restart_backoff_sec`, unless `restart_limit` has been reached, which raises `gave_up`.
3. **Scheduled restarts** whose time has come are started.
4. **Watchdog:** if `watchdog_sec > 0` and `status.json` (or the start time, whichever is later)
   is older than that, the bot is restarted and a `stuck` event is raised. Watchdog restarts count
   towards `restart_limit`.
5. **Log rotation** is checked every 5 seconds: when `bot.log` exceeds `log_max_mb`, it is copied to
   `bot.log.1` (older copies shift up to `log_backups`) and truncated in place, so the running bot
   keeps its handle.

## Re-attaching after the panel restarts

Closing the panel (with Quit, not just to the tray) can leave bots running. On the next launch,
`adopt_running()` reads `.runtime.json` and, for each bot, checks that a process with that PID
exists **and** has the same start time (so a recycled PID is never mistaken for a bot). Matching
processes are wrapped in `AdoptedProcess`, which behaves like a `Popen` for polling, waiting and
killing. Their exit code isn't known, so it is reported as `unknown`.

Adopted bots on Windows can only be asked to stop through `.stop_request`, because they are not in
this panel's console; if they ignore it they are force-killed after 5 seconds. Re-attaching
requires `psutil`.

## Alerts

`crashed`, `stuck`, `killed` and `gave_up` events trigger an alert. Each bot is limited to
one alert per minute, except `gave_up`, which always sends. Desktop notifications go through the
tray icon. Webhook messages are posted from a background thread and only to `discord.com` /
`discordapp.com` webhook URLs.

## Tests

`tests/conftest.py` builds a throwaway project in a temp folder with its own `bots.json` and the
real SDK, then drives `ProcessManager.tick()` in a loop. `tests/test_processes.py` covers start/stop,
crash restarts, `.env` loading, log rotation, the watchdog and re-attaching using real child
processes. `tests/test_config.py` covers `bots.json` parsing, `.env` parsing/masking, Python
resolution and webhook validation.
