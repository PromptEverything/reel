[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[switch]$NoBrowser,[switch]$NetworkTransaction)
. (Join-Path $PSScriptRoot 'Common.ps1')
if (-not $NetworkTransaction -and (Test-Path -LiteralPath (Join-Path $InstallDir '.reel-network.pending.json'))) { throw 'An interrupted network operation needs recovery. Use its retained backup before starting Reel.' }
$config=Get-ReelNetworkConfig $InstallDir
$service=Get-ReelService $InstallDir
$runtimeStatus=Get-ReelRuntimeStatus $InstallDir $config
if ((-not $service -or $service.Status -eq 'Running') -and $runtimeStatus.State -eq 'Unverifiable') { throw $runtimeStatus.Reason }
if ($NetworkTransaction) { Assert-ReelFirewall $InstallDir $config }
else { Assert-ReelFirewall $InstallDir $config -Repair }
if ($service) {
    if ($service.Status -eq 'Running') {
        $runtimeStatus=Get-ReelRuntimeStatus $InstallDir $config
        if ($runtimeStatus.State -eq 'Unverifiable') { throw $runtimeStatus.Reason }
        if ($runtimeStatus.State -eq 'Stale') { Restart-Service -Name ReelMedia }
    } else { Start-Service -Name ReelMedia }
} else {
    $runtimeStatus=Get-ReelRuntimeStatus $InstallDir $config
    if ($runtimeStatus.State -eq 'Unverifiable') { throw $runtimeStatus.Reason }
    if (@(Get-ReelProcess $InstallDir).Count -and $runtimeStatus.State -eq 'Stale') {
        Write-Host 'The running Reel has a stale network policy. Sign in to restart it safely.'
        $session=Open-ReelAdmin $InstallDir
        Stop-ReelServer $InstallDir $session
    }
    if (@(Get-ReelProcess $InstallDir).Count -eq 0) {
        if (Get-NetTCPConnection -State Listen -LocalPort $config.Port -ErrorAction SilentlyContinue) { throw 'The configured port belongs to another process. Reel was not started.' }
        $arguments=@(('"'+(Join-Path $InstallDir 'server.py')+'"'),'--data',('"'+(Join-Path $InstallDir 'data')+'"'),'--ffmpeg',('"'+(Join-Path $InstallDir 'ffmpeg\ffmpeg.exe')+'"'),'--ffprobe',('"'+(Join-Path $InstallDir 'ffmpeg\ffprobe.exe')+'"'),'--network-config',('"'+(Join-Path $InstallDir 'reel-config.json')+'"'))
        Start-Process -FilePath (Join-Path $InstallDir 'python\python.exe') -ArgumentList $arguments -WorkingDirectory $InstallDir -WindowStyle Hidden | Out-Null
    }
}
$ready=$false;$base="http://127.0.0.1:$($config.Port)"
for ($i=0;$i -lt 30;$i++) {
    try {
        $status=Invoke-RestMethod -Uri "$base/api/status" -TimeoutSec 2
        if ($status.app -ne 'ReelMedia') { throw 'Wrong service on this port.' }
        if (-not (Test-ReelRuntimeConfig $InstallDir $config)) { throw 'Waiting for the complete running network policy and process identity.' }
        $ready=$true;break
    } catch { Start-Sleep -Seconds 1 }
}
if (-not $ready) { throw "Reel did not become ready with the saved peer set. Check $InstallDir\data\reel.log and run Reel Diagnostics." }
$url=$base+'/'
if ($status.setupRequired) { $key=(Get-Content -LiteralPath (Join-Path $InstallDir 'data\setup-key.txt') -Raw).Trim();$url+='?setup='+$key }
if ($service) { Write-Host "Reel is running as a background Windows service at $base." }
else { Write-Host "Reel is running in the background at $base." }
if ($config.PeerMeshIps.Count) { Write-Host ('Saved mesh VPN peers: '+($config.PeerMeshIps -join ', ')+'. Exact firewall and runtime sets verified; test actual connectivity on each device.') }
if (-not $NoBrowser) { Start-Process $url }
