@echo off
setlocal
cd /d "%~dp0"
python -B -m agentop --lang zh --port 8790 --open %*
if errorlevel 1 pause
