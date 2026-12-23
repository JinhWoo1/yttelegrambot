@echo off
rem Double-click to install everything and start the bot.
cd /d "%~dp0"
if not exist install.ps1 (
    echo Please extract the whole ZIP file first, then run install.bat from the extracted folder.
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1
pause
