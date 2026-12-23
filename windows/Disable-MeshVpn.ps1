[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'))
. (Join-Path $PSScriptRoot 'Common.ps1')
$config=Get-ReelNetworkConfig $InstallDir
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Invoke-ReelElevatedScript $PSCommandPath $InstallDir
    return
}
$hash=(Get-FileHash -LiteralPath (Join-Path $InstallDir 'reel-config.json') -Algorithm SHA256).Hash
$config=Get-ReelNetworkConfig $InstallDir
$session=Open-ReelAdmin $InstallDir
$config.BindAddress='127.0.0.1';$config.PeerMeshIps=[string[]]@();$config.AllowLan=$false
Invoke-ReelNetworkTransaction $InstallDir $config $session $hash -DisableRemote
try { Invoke-RestMethod -Uri "$($session.Base)/api/logout" -Method Post -WebSession $session.Web -Headers $session.Headers -ContentType 'application/json' -Body '{}' | Out-Null } catch { }
Write-Host 'Reel now accepts local connections only. Existing firewall entries are inert while Reel binds to localhost.'
