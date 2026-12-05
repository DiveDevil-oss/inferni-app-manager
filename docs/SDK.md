# Bot SDK reference (`inferni_sdk`)

`sdk/inferni_sdk.py` is a single-file, dependency-free helper for Python bots run by Inferni App Manager.
It gives a bot:

- a `status.json` the panel shows as status lights (and uses for the watchdog),
- clean shutdown when you press **Stop**,
- a pre-configured logger whose output the Logs tab colours by level,
- friendly errors for missing settings.

Using it is optional. Any program can be run by the panel; the SDK just makes it a better citizen.

## Importing

The panel prepends the project's `sdk/` folder to `PYTHONPATH`, so under the panel this works:

```python
from inferni_sdk import InferniApp
```

To also run the bot by hand from inside this project (`python bots/my_bot/main.py`), use the
fallback the templates use:

```python
import sys
from pathlib import Path

try:
    from inferni_sdk import InferniApp
except ImportError:  # running directly, not from the panel
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sdk"))
    from inferni_sdk import InferniApp
```

For a bot that lives outside the project, copy `inferni_sdk.py` next to it.

## Quick start

```python
with InferniApp() as bot:
    token = bot.env("API_TOKEN", required=True)
    bot.status(bot="running")
    while bot.sleep(5):
        bot.log.info("did some work")
        bot.status(jobs_done=42)
```

Entering the `with` block writes `bot: "starting"` and starts watching for stop requests.
Leaving it writes `bot: "stopped"` (clean exit or Stop) or `bot: "error"` with `last_error` (crash).

## `InferniApp(...)`

```python
InferniApp(name=None, *, interrupt_main=True, status_file="status.json",
         stop_poll_sec=0.5, log_level=logging.INFO)
```

| Argument | Description |
|---|---|
| `name` | Logger name and display name. Defaults to `BOT_SUITE_NAME` (set by the panel), else the folder name. |
| `interrupt_main` | On a stop request, raise `KeyboardInterrupt` in the main thread if it hasn't finished within 1.5 s. Set `False` for asyncio bots and close your event loop from `on_stop` instead. |
| `status_file` | Name of the status file in the bot's folder. Keep the default: the panel reads `status.json`. |
| `stop_poll_sec` | How often to check for the `.stop_request` file. |
| `log_level` | Level for the root logger configured by the SDK. |

The bot's folder is `BOT_SUITE_DIR` (set by the panel), otherwise the folder of the script being run,
otherwise the current directory.

## Attributes

| Attribute | Description |
|---|---|
| `bot.log` | A `logging.Logger` writing timestamped lines to stdout (`2026-01-01 12:00:00 INFO    my_bot: …`) |
| `bot.dir` | `Path` of the bot's folder |
| `bot.name` | The bot's name |
| `bot.under_panel` | `True` when started by the panel |
| `bot.stop_event` | `threading.Event` set when a stop is requested |
| `bot.should_stop` | `True` once a stop is requested |
| `bot.started_at` | `time.time()` when the object was created |

## Methods

### `bot.status(**fields)`

Merge `fields` into `status.json` and write it atomically. Also sets `uptime_s` and `updated_at`.
Values can be nested dicts and anything JSON-serialisable (others are converted with `str()`).

```python
bot.status(bot="running", discord="connected", queue={"pending": 3, "state": "ready"})
```

The Health tab colours recognised words: green (`running`, `connected`, `ready`, `ok`, `online`,
`healthy`, …), yellow (`starting`, `loading`, `degraded`, `connecting`, …), red (`error`, `failed`,
`disconnected`, `down`, …), grey (`offline`, `stopped`, `disabled`, …). Any key containing `error`
is red when it has a value and green when it is empty or `None`.

### `bot.heartbeat()` / `bot.start_heartbeat(every_sec=5.0)`

Refresh `updated_at` without changing anything, so the panel's watchdog knows the bot is alive.
`start_heartbeat()` does it from a background thread until the bot stops. Only use the background
heartbeat if your main loop can't call `status()` itself: a background thread keeps beating even
when the main loop is stuck, which defeats the watchdog.

### `bot.set_error(error)`

Shortcut for `bot.status(bot="error", last_error=str(error))`.

### `bot.env(key, default=None, required=False)`

Read a setting from the environment (where the panel puts the bot's `.env` values). With
`required=True` and no value, it logs a clear message pointing at the `.env` file, writes the error
to `status.json` and exits with code 2.

### `bot.sleep(seconds) -> bool`

Sleep, waking early on a stop request. Returns `False` when the bot should stop, so it fits
naturally in `while bot.sleep(5):` loops.

### `bot.on_stop(callback)`

Register a function called once when a stop is requested. Usable as a decorator. Callbacks run on
the SDK's watcher thread (or in the signal handler), so for asyncio use
`loop.call_soon_threadsafe(...)`.

```python
@bot.on_stop
def close_db():
    db.close()
```

### `bot.request_stop()`

Ask the bot to stop from your own code. Sets `should_stop` and runs `on_stop` callbacks, without
interrupting the main thread.

## How stopping works

When you press **Stop**, the panel:

1. creates `.stop_request` in the bot's folder, and
2. sends `CTRL_BREAK_EVENT` (Windows) or `SIGTERM` (Linux/macOS) to the bot's process group.

Either one makes the SDK set `stop_event` and run `on_stop` callbacks. With `interrupt_main=True`
the main thread then gets a `KeyboardInterrupt` if it hasn't exited by itself within 1.5 seconds;
the SDK treats that as a clean exit (exit code 0). If the process is still alive 5 seconds after
Stop, the panel kills the whole process tree.

A bot re-attached from an earlier panel session can only be reached through the stop file on
Windows, so the SDK's file watcher matters there.

## asyncio / discord.py

```python
suite = InferniApp(interrupt_main=False)

class Bot(discord.Client):
    async def setup_hook(self):
        loop = asyncio.get_running_loop()
        suite.on_stop(lambda: loop.call_soon_threadsafe(
            lambda: asyncio.ensure_future(self.close())))
```

See `templates/discord/main.py` for the complete, working example.

## Without the SDK

A bot that doesn't use the SDK can still:

- write its own `status.json` (any JSON object) to get status lights and watchdog support,
- watch for the file named in `BOT_SUITE_STOP_FILE`, or handle Ctrl+Break / `SIGTERM`, to stop cleanly,
- print to stdout/stderr, which goes to `bot.log`. Lines containing the words `error`,
  `exception`, `critical`, `fatal` or `failed` (any case), and whole Python tracebacks, are shown in
  red; `warn`, `warning` and `degraded` in yellow.
