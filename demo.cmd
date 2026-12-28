@echo off
setlocal
cd /d "%~dp0"
python -B -m agentop --demo --open --port 0 %*
if errorlevel 1 pause
