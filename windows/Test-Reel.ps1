[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[string]$NasPath='')
. (Join-Path $PSScriptRoot 'Common.ps1')
$config=Get-ReelNetworkConfig $InstallDir;$failed=0
function Check([string]$Name,[scriptblock]$Action) { try { $value=& $Action;Write-Host "PASS  $Name  $value" -ForegroundColor Green } catch { $script:failed++;Write-Host "FAIL  $Name  $($_.Exception.Message)" -ForegroundColor Red } }
Check 'Server health' { $s=Invoke-RestMethod "http://127.0.0.1:$($config.Port)/api/status" -TimeoutSec 5;if ($s.app -ne 'ReelMedia') { throw 'Wrong application on this port.' };"Reel $($s.version), setup required: $($s.setupRequired)" }
Check 'Playback tools' { & (Join-Path $InstallDir 'ffmpeg\ffmpeg.exe') -version | Select-Object -First 1;if ($LASTEXITCODE -ne 0) { throw 'FFmpeg did not run.' }; & (Join-Path $InstallDir 'ffmpeg\ffprobe.exe') -version | Select-Object -First 1;if ($LASTEXITCODE -ne 0) { throw 'FFprobe did not run.' } }
Check 'Web interface' { $page=Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$($config.Port)/" -TimeoutSec 5;if ($page.StatusCode -ne 200 -or $page.Content -notmatch '(?i)reel') { throw 'Unexpected web interface.' } }
Check 'Saved network configuration' { $null=Get-ReelNetworkConfig $InstallDir; 'Saved exact mesh VPN peer set and network binding are consistent.' }
if ($config.PeerMeshIps.Count) { Check 'Windows mesh VPN firewall rule' { Assert-ReelFirewall $InstallDir $config; 'Matches every saved peer, executable, TCP port and all profiles.' } }
$service=Get-ReelService $InstallDir
if ($service) {
    Check 'Windows service' { if($service.Status -ne 'Running'){throw "Service is $($service.Status)."};$details=Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\ReelMedia';if($details.Start -ne 2){throw 'Automatic startup is not enabled.'};'Running; automatic startup enabled.' }
    $runtimePath=Join-Path $InstallDir 'data\network-runtime.json'
    if(Test-Path -LiteralPath $runtimePath){$runtime=Get-Content -LiteralPath $runtimePath -Raw|ConvertFrom-Json;Write-Host ('Service storage checks: '+($runtime.Nas|ConvertTo-Json -Compress))}
}
Check 'Running network policy and process identity' { $runtimeStatus=Get-ReelRuntimeStatus $InstallDir $config;if($runtimeStatus.State -ne 'Current'){throw $runtimeStatus.Reason};'Current saved peer set loaded.' }
if ($NasPath) { Check 'NAS read access' { if (-not (Test-Path -LiteralPath $NasPath -PathType Container)) { throw 'Folder inaccessible. Sign into the share in File Explorer first.' };$file=Get-ChildItem -LiteralPath $NasPath -File -Recurse | Where-Object { $_.Extension -match '^\.(mkv|mp4|avi|webm|m4v)$' } | Select-Object -First 1;if (-not $file) { throw 'No media file found.' };$stream=[IO.File]::OpenRead($file.FullName);try { $null=$stream.ReadByte() } finally { $stream.Dispose() };'First media file is readable' } }
Write-Host "`nBinding: $($config.BindAddress)  Port: $($config.Port)  Allowed mesh VPN peers: $($config.PeerMeshIps -join ', ')"
Write-Host 'On each allowed device, copy the Windows server address from your mesh VPN app.'
Write-Host 'These are server-side checks, not proof of device reachability. Test from the phone and each added device with the mesh VPN enabled.'
Write-Host 'A request from the server LAN/mesh VPN IP can be rejected intentionally: only loopback, the saved exact peers, and any previously enabled LAN policy are allowed.'
if ($failed) { exit 1 }
