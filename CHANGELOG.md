# Changelog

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
