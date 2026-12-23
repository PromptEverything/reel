[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$InstallDir)
. (Join-Path $PSScriptRoot 'Common.ps1')
# Repair always re-reads the complete saved policy; it cannot accept a scalar override.
$config=Get-ReelNetworkConfig $InstallDir
$lock=Enter-ReelNetworkLock $InstallDir
try {
    if (Test-Path -LiteralPath (Join-Path $InstallDir '.reel-network.pending.json')) { throw 'A network transaction needs recovery; automatic firewall repair is paused.' }
    $config=Get-ReelNetworkConfig $InstallDir
    $before=Get-ReelFirewallState
    $backup=Join-Path $InstallDir ('backups\firewall-'+[Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    $before|Export-Clixml -LiteralPath (Join-Path $backup 'mesh-firewall.xml') -Depth 8
    try { Set-ReelFirewallPolicy $InstallDir $config }
    catch {
        $failure=$_.Exception.Message
        try { Restore-ReelFirewallState $before } catch { throw "Firewall repair failed ($failure) and restoration failed ($($_.Exception.Message)). Backup: $backup" }
        throw "Firewall repair failed; previous rule restored. $failure"
    }
} finally { $lock.Dispose() }
