@echo off
rem Double-click to start the bot after install.bat has been run once.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo Please run install.bat first.
    pause
    exit /b 1
)
.venv\Scripts\python.exe bot.py
pause
