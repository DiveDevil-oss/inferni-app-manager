@echo off
rem Builds InferniAppManager.exe into this folder (next to bots.json, bots\, sdk\ and templates\,
rem which the app reads at runtime). Needs:  pip install -r requirements-dev.txt
setlocal
cd /d "%~dp0"

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"

"%PY%" -m PyInstaller --noconfirm --clean --onefile --noconsole ^
    --name InferniAppManager ^
    --collect-data customtkinter ^
    --hidden-import pystray._win32 ^
    --distpath "%~dp0." ^
    --workpath "%~dp0build" ^
    --specpath "%~dp0build" ^
    run_ui.py
if errorlevel 1 (
    echo.
    echo Build failed.
    pause
    exit /b 1
)

echo.
echo Built InferniAppManager.exe
echo Keep it in this folder. To move it, copy the whole folder (bots.json, bots, sdk, templates).
echo .py bots are run with each bot's .venv, its Python setting, or Python from PATH.
