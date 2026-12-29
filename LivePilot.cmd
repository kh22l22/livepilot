@echo off
cd /d "%~dp0"
.venv\Scripts\python -X utf8 -m livepilot %*
if errorlevel 1 pause
