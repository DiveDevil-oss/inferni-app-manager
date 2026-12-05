# Contributing

Thanks for your interest in improving Inferni App Manager.

## Development setup

```powershell
git clone https://github.com/DiveDevil-oss/inferni-app-manager.git
cd inferni-app-manager
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python run_ui.py
```

## Guidelines

- **Keep the UI thread responsive.** `ProcessManager` methods called from the panel must not block;
  long work goes in `tick()` steps or a background thread that reports back through the panel's queue.
- **Never touch Tk from another thread.** Tray and alert threads put messages on the queue.
- **Add a test** in `tests/` for changes to process handling, `.env` parsing or `bots.json`.
- **Don't commit secrets or local data.** `bots.json`, `.env`, `.ui_settings.json`, logs and
  `status.json` are git-ignored on purpose. Use placeholders (`DISCORD_TOKEN=`) in examples.
- Line endings: LF in the repository; `.cmd`, `.bat` and `.ps1` keep CRLF (see `.gitattributes`).
- Run `python -m pytest` before opening a pull request.

## Reporting bugs

Open an issue with:

- Windows and Python versions,
- what you did, what you expected, and what happened,
- relevant lines from the bot's `bot.log` or the panel's `ui_crash.log`, **with tokens and personal
  paths removed**.
