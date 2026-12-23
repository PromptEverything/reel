[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[Alias('PhoneMeshIp')][string[]]$PeerMeshIps=@(),[switch]$AllowLan)
. (Join-Path $PSScriptRoot 'Common.ps1')
$config=Get-ReelNetworkConfig $InstallDir
if ($PSBoundParameters.ContainsKey('AllowLan') -and [bool]$AllowLan -ne $config.AllowLan) { throw 'Adding a device preserves the current AllowLan setting. Do not pass -AllowLan to change LAN access.' }
if (-not $PeerMeshIps.Count) {
    $inputPeer=Read-Host ('Mesh VPN IPv4 address to ADD (Enter keeps saved peers: '+($config.PeerMeshIps -join ', ')+')')
    if ($inputPeer) { $PeerMeshIps=@($inputPeer) }
}
$merged=@(Merge-ReelPeerMeshIps $config $PeerMeshIps)
if (-not $merged.Count) { throw 'At least one exact mesh VPN peer address is required.' }
# Validate all caller input before elevation, login, firewall or configuration changes.
$identity=[Security.Principal.WindowsIdentity]::GetCurrent()
$isAdmin=([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    $literal='@('+((@($PeerMeshIps)|ForEach-Object { ConvertTo-ReelPSLiteral $_ }) -join ',')+')'
    # An empty input is replaced by the already validated full set to avoid prompting twice.
    if (-not $PeerMeshIps.Count) { $literal='@('+((@($merged)|ForEach-Object { ConvertTo-ReelPSLiteral $_ }) -join ',')+')' }
    Invoke-ReelElevatedScript $PSCommandPath $InstallDir ('-PeerMeshIps '+$literal)
    return
}
# Re-read under the elevated identity; eventual migration preserves the actual saved phone.
$hash=(Get-FileHash -LiteralPath (Join-Path $InstallDir 'reel-config.json') -Algorithm SHA256).Hash
$config=Get-ReelNetworkConfig $InstallDir
$config.PeerMeshIps=[string[]]@(Merge-ReelPeerMeshIps $config $PeerMeshIps)
$config.BindAddress='0.0.0.0'
$config=Resolve-ReelNetworkConfig $config
$session=Open-ReelAdmin $InstallDir
Invoke-ReelNetworkTransaction $InstallDir $config $session $hash
try { Invoke-RestMethod -Uri "$($session.Base)/api/logout" -Method Post -WebSession $session.Web -Headers $session.Headers -ContentType 'application/json' -Body '{}' | Out-Null } catch { }
Write-Host ('Allowed mesh VPN devices: '+($config.PeerMeshIps -join ', '))
Write-Host "Use your server mesh VPN IPv4 address and port $($config.Port) on each allowed device."
Write-Host 'Enable the mesh VPN on each device and allow its incoming connections on the Windows peer. Test the phone and every added device.'
