@echo off
rem Opens the Gold Signals desktop app without a console window.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m goldsignals app
