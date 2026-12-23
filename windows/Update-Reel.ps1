[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[switch]$NoLaunch)
. (Join-Path $PSScriptRoot 'Common.ps1')
if ($env:OS -ne 'Windows_NT') { throw 'Run this updater on your Windows Reel server.' }
$InstallDir=[IO.Path]::GetFullPath($InstallDir)
$source=[IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
if ($source.TrimEnd('\') -eq $InstallDir.TrimEnd('\') -or $source.StartsWith($InstallDir.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Extract this update into a separate folder outside your Reel installation, then run its windows\Update-Reel.ps1.' }
$config=Get-ReelConfig $InstallDir
$python=Join-Path $InstallDir 'python\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'The installed Python runtime is missing. Restore it before updating.' }
$payload=@('server.py','artwork.py','network_policy.py','dvd.py','casting.py','tv_control.py','media_analysis.py','offline_media.py','playback_connect.py','household_health.py','library_doctor.py','qrcodegen.py','screen_pairing.py','video_encoder.py','web','windows','README.md','THIRD-PARTY-NOTICES.md','LICENSE')
$manifest=Get-Content -LiteralPath (Join-Path $source 'update-manifest.json') -Raw | ConvertFrom-Json
foreach ($entry in $manifest.files) {
    $file=[IO.Path]::GetFullPath((Join-Path $source $entry.path))
    if (-not $file.StartsWith($source.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid update package path.' }
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing update file: $($entry.path)" }
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) { throw "Update file failed integrity check: $($entry.path)" }
}
& $python (Join-Path $source 'windows\Validate-Update.py') $source
if ($LASTEXITCODE -ne 0) { throw 'The installed Python runtime rejected this update. Your installation was not changed.' }
$service=Get-ReelService $InstallDir
if ($service -and $service.Status -ne 'Stopped') {
    Stop-ReelServer $InstallDir $null
} elseif (-not $service -and @(Get-ReelProcess $InstallDir).Count) {
    Write-Host 'Stopping Reel before backing up your accounts, catalogue and watch progress.'
    $session=Open-ReelAdmin $InstallDir
    Stop-ReelServer $InstallDir $session
}
$backup=Join-Path $InstallDir ('backups\before-update-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $backup -Force | Out-Null
$existing=@()
Write-Host 'Creating a private backup. Your NAS media stays in place.'
foreach ($name in @('data','reel-config.json')+$payload) {
    $path=Join-Path $InstallDir $name
    if (Test-Path -LiteralPath $path) {
        Copy-Item -LiteralPath $path -Destination $backup -Recurse -Force
        $existing+=,$name
    }
}
try {
    foreach ($name in $payload) {
        $incoming=Join-Path $source $name
        if (-not (Test-Path -LiteralPath $incoming)) { throw "Missing update file: $name" }
        $destination=Join-Path $InstallDir $name
        if (Test-Path -LiteralPath $destination) { Remove-Item -LiteralPath $destination -Recurse -Force }
        Copy-Item -LiteralPath $incoming -Destination $InstallDir -Recurse -Force
    }
} catch {
    $updateError=$_
    foreach ($name in $payload) {
        $destination=Join-Path $InstallDir $name
        if (Test-Path -LiteralPath $destination) { Remove-Item -LiteralPath $destination -Recurse -Force }
        if ($existing -contains $name) { Copy-Item -LiteralPath (Join-Path $backup $name) -Destination $InstallDir -Recurse -Force }
    }
    throw "Update failed; application files restored. Your data was not replaced. Backup: $backup. $updateError"
}
Write-Host 'Reel update installed. Accounts, progress, NAS paths, mesh VPN rules and runtimes were preserved.'
Write-Host "Backup: $backup"
if (-not $NoLaunch) { & (Join-Path $InstallDir 'windows\Start-Reel.ps1') -InstallDir $InstallDir }
