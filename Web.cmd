@echo off
cd /d "%~dp0"
"runtime\python.exe" server.py --browser
if errorlevel 1 pause
