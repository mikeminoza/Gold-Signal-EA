@echo off
rem Starts Gold Signals. Put a shortcut to this file in shell:startup to run it when Windows starts.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m goldsignals run
if errorlevel 1 pause
