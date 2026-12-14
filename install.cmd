@echo off
rem Double-click to install or update undertext (runs install.ps1 in this folder).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
