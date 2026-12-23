@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Pair-GoogleTV.ps1"
echo.
pause
