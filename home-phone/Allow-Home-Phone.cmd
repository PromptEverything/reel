@echo off
setlocal
net session >nul 2>&1
if errorlevel 1 (
    echo Windows will ask for permission to let a phone on your Wi-Fi reach Reel.
    powershell.exe -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
echo Allow a phone on the home Wi-Fi to use Reel
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Allow-Home-Phone.ps1" -AskToApply
if errorlevel 1 goto failed
echo.
pause
exit /b 0
:failed
echo.
echo The phone was not added. The message above says why.
pause
exit /b 1
