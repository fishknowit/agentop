@echo off
setlocal
cd /d "%~dp0"
python -B -m agentop --showcase --open --port 0 %*
if errorlevel 1 pause
