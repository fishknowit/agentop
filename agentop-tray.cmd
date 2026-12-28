@echo off
setlocal
cd /d "%~dp0"
python -B -m agentop --port 8790 --tray %*
if errorlevel 1 pause
