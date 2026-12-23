[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[switch]$Disable)
. (Join-Path $PSScriptRoot 'Common.ps1')
$service=Get-ReelService $InstallDir
if ($service) {
    if ($Disable) { throw 'Reel is installed as a Windows service. Change its Startup type in Windows Services to disable boot startup.' }
    $details=Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\ReelMedia'
    if($details.Start -ne 2){throw 'Reel service automatic startup is disabled. Set it to Automatic (Delayed Start) in Windows Services.'}
    Write-Host 'Reel already starts as a Windows service before sign-in. No user Startup shortcut is needed.'
    return
}
$null=Get-ReelConfig $InstallDir;$path=Join-Path ([Environment]::GetFolderPath('Startup')) 'Reel Standalone.lnk'
if ($Disable) { if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path };Write-Host 'Automatic startup disabled.';return }
$shell=New-Object -ComObject WScript.Shell;$shortcut=$shell.CreateShortcut($path)
$shortcut.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$shortcut.Arguments='-NoProfile -ExecutionPolicy Bypass -File "'+(Join-Path $InstallDir 'windows\Start-Reel.ps1')+'" -InstallDir "'+$InstallDir+'" -NoBrowser'
$shortcut.WindowStyle=7;$shortcut.Save()
Write-Host 'Reel will start when this Windows user signs in. Locking Windows is fine; signing out stops it.'
