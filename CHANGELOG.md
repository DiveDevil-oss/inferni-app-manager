# Changelog

## 1.4.1 (unreleased)

- **Open web page** button: switches the web panel on and signs the browser in, no password needed

## 1.4.0 (unreleased)

A web panel on this PC, which can also show and control AMP.

- `python setup_web_panel.py` sets a password; the panel then opens at `http://127.0.0.1:8795`. Off until then
- Start, stop, restart, live log and recent events for every app. Values from an app's `.env` are hidden
  in its log
- Optional: the instances of an AMP panel on the same page. View only, except the ones you name
- Listens on this PC only, checks the address and origin of every request, slows down password guessing
  and writes each action to `.web_actions.log`

## 1.3.0 (unreleased)

Update apps from git.

- New per-app `"update"` block in `bots.json` (`git`, `branch`, `remote`, `auto_check_min`,
  `auto_pull`)
- **Update** button for those apps: `git fetch`, then stop, `git pull --ff-only`, reinstall
  `requirements.txt` into the app's own `.venv` if it changed, and start again
- Refuses, changing nothing, on local changes, a non-fast-forward, a detached HEAD, another branch,
  or a new file that would overwrite an untracked or git-ignored one. Never resets or stashes
- Optional periodic check shows "update available"; installs only if `auto_pull` is on
- **Update App Manager** button updates the panel from its own git clone and restarts it; running
  apps keep running
- Git runs without a console window; each update is logged as an event

## 1.2.0 (2026-12-05)

Works with [Inferni MCP](https://github.com/DiveDevil-oss/inferni-mcp-server), so an AI assistant
(Claude Desktop, Copilot, Gemini CLI, LM Studio…) can see your bots and, if you allow it, start,
stop and restart them.

- The panel writes its live state and recent events to `.panel_state.json` every couple of seconds
- Other tools can ask the panel to start, stop or restart a bot by dropping a request file in
  `.requests/`; the panel does the work and answers in `.responses/`. Requests older than a minute
  are ignored, and only bots in `bots.json` can be controlled
- These files are local and git-ignored

## 1.1.0 (2026-12-05)

Renamed from Bot Suite to **Inferni App Manager**.

- New name in the window, tray, alerts, `.exe` (`InferniAppManager.exe`) and docs; Inferni branding
- SDK is now `inferni_sdk` with the `InferniApp` class. The old `bot_suite_sdk` / `BotSuite`
  names still work, so existing bots need no changes
- *Start with Windows* moves to the new `InferniAppManager` registry value automatically the next
  time you change it; an existing `BotSuite` entry keeps working until then
- Links to the Inferni Discord and website

## 1.0.0 (2026-12-03)

First public release.

- Control panel to start, stop and restart several bots, with live logs, stats and health lights
- Auto-restart policies, watchdog, log rotation and re-attaching to running bots
- Per-bot `.env` secrets and per-bot Python / virtual environment
- Desktop and Discord webhook crash alerts, tray icon, Start with Windows
- `bot_suite_sdk` helper module, plus basic and Discord bot templates
- Neutral, configurable branding (`ui/theme.py`)
- `bots.json` is now local and git-ignored; `bots.example.json` is the committed starting point
