@echo off
setlocal
cd /d "%~dp0"
python -B -m agentop --lang zh --watch --since-midnight --codex-quota --open --port 0 %*
if errorlevel 1 pause
