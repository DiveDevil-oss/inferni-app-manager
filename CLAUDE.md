# Inferni App Manager

Windows desktop panel (customtkinter) that runs and supervises bots and scripts. Public repo.

- Python: `.venv\Scripts\python.exe`. Run: `.venv\Scripts\python.exe run_ui.py`. Tests: `.venv\Scripts\python.exe -m pytest`.
- `manager/process_manager.py`: start/stop/supervise. `manager/git_update.py`: safe git updates. `manager/envfile.py`: `.env` parsing/masking. `ui/control_panel.py`: main window; `ui/widgets.py`, `ui/dialogs.py`, `ui/tray.py`, `ui/alerts.py`, `ui/autostart.py`, `ui/theme.py`. `sdk/inferni_sdk.py`: helper for bots. `templates/`: Add-bot templates. `docs/`: docs.
- Local only (git-ignored, may hold secrets): `bots.json` (from `bots.example.json`), per-bot `.env`, `.ui_settings.json` (webhook).
- Watchdog restarts a bot that doesn't update `status.json` within `watchdog_sec`.
- Also runs on SLIMJIM (hosts the Control Lab); see Control Lab memory for deploy.
