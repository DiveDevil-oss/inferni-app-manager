@echo off
rem Opens the Inferni App Manager control panel without a console window.
rem Uses the project's .venv if it exists, otherwise pythonw from PATH.
setlocal
cd /d "%~dp0"

set "PYW=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PYW%" (
    where pythonw.exe >nul 2>&1 || (
        echo Could not find Python. Create the .venv or install Python, then run:
        echo     pip install -r requirements.txt
        pause
        exit /b 1
    )
    set "PYW=pythonw.exe"
)

start "" "%PYW%" "%~dp0run_ui.py"
exit /b 0
