[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'))
. (Join-Path $PSScriptRoot 'Common.ps1')
$service=Get-ReelService $InstallDir
if ($service) {
    Stop-ReelServer $InstallDir $null
    Write-Host 'Reel Windows service stopped. Automatic startup remains enabled for the next boot.'
    return
}
if (@(Get-ReelProcess $InstallDir).Count -eq 0) { Write-Host 'Reel is already stopped.';return }
$session=Open-ReelAdmin $InstallDir;Stop-ReelServer $InstallDir $session
Write-Host 'Reel stopped cleanly.'
