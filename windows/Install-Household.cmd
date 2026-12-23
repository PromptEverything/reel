@echo off
setlocal
set "REEL_KIT=%~dp0"
set "REEL_TOOLS=%ProgramFiles%\Reel Household"
set "REEL_EMBED=%REEL_KIT%python-3.13.15-embed-amd64.zip"
if not exist "%REEL_EMBED%" (echo Extract the complete Reel household kit before installing. & exit /b 1)
if not exist "%REEL_KIT%Reel.release.zip" (echo The Reel release bundle is missing. & exit /b 1)
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $id=[Security.Principal.WindowsIdentity]::GetCurrent(); if(-not ([Security.Principal.WindowsPrincipal]::new($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)){throw 'Run Install-Household.cmd as administrator.'}; if((Get-FileHash -LiteralPath $env:REEL_EMBED -Algorithm SHA256).Hash -ne 'D1F04D990AEE1253D8569E8E5104E30FA9F5FA830899F14843448872D936A2CF'){throw 'Python runtime integrity check failed.'}; $rt=Join-Path $env:REEL_TOOLS runtime; New-Item -ItemType Directory -Path $rt -Force | Out-Null; Expand-Archive -LiteralPath $env:REEL_EMBED -DestinationPath $rt -Force"
if errorlevel 1 exit /b 1
"%REEL_TOOLS%\runtime\python.exe" -I "%REEL_KIT%household_windows.py" install "%REEL_KIT%Reel.release.zip"
exit /b %errorlevel%
