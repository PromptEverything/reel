#Requires -Version 5.1
<#
Lets a phone on the home Wi-Fi reach Reel by its Wi-Fi address, without the mesh VPN.

Reel answers a device only when both of these let it through:
  1. The Windows firewall. This keeps the rule Reel-HomePhones: Reel's port, Reel's own
     Python, and only the phone addresses listed in it.
  2. Reel's own address check. Its saved setting AllowLan lets Reel answer home network
     addresses at all; the firewall rule above decides which of them get through.
The mesh VPN rule, the mesh VPN devices and the TV companion are not changed.

The first phone turns AllowLan on, which restarts Reel for a few seconds (it refuses while
someone is watching). Further phones change only the firewall rule, with no restart.
-Replace swaps a phone's old address for its new one. -Remove takes a phone off the list;
removing the last one turns AllowLan off again.

Without -Apply it only reports what it would change. -AskToApply (used by
Allow-Home-Phone.cmd) asks for the address and for a key press before changing anything.
Any failure restores the previous firewall rule, setting and Reel.
#>
[CmdletBinding()]
param([string]$PhoneIp, [string]$Replace, [switch]$Remove, [switch]$Apply, [switch]$AskToApply)
$ErrorActionPreference = 'Stop'

$settingsPath = Join-Path $env:ProgramData 'ReelMediaService\service-settings.json'
$installRoot = [IO.Path]::GetFullPath((Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json).InstallDir)
$python = Join-Path $installRoot 'python\python.exe'
$configPath = Join-Path $installRoot 'reel-config.json'
$runtimePath = Join-Path $installRoot 'data\network-runtime.json'
$ruleName = 'Reel-HomePhones'
$ruleDisplay = 'Reel - home Wi-Fi phones only'
$resultPath = Join-Path $PSScriptRoot 'home-phone-result.json'
$all32 = [uint64]4294967295

function Read-Policy([string]$path) {
    # Reel's own validator decides whether a configuration is valid, exactly as at startup.
    $code = 'import json,sys;sys.path.insert(0,sys.argv[1]);import network_policy as p;print(json.dumps(p.read_network_config(sys.argv[2])))'
    $out = & $python -I -c $code $installRoot $path
    if ($LASTEXITCODE -ne 0) { throw ('Reel does not accept the network settings in ' + $path + '.') }
    return ($out | ConvertFrom-Json)
}
function ConvertTo-Number([string]$ip) {
    $bytes = [Net.IPAddress]::Parse($ip).GetAddressBytes(); [Array]::Reverse($bytes)
    return [uint64][BitConverter]::ToUInt32($bytes, 0)
}
function Test-SameNetwork([string]$a, [string]$b, [int]$prefix) {
    $mask = ($all32 -shl (32 - $prefix)) -band $all32
    return ((ConvertTo-Number $a) -band $mask) -eq ((ConvertTo-Number $b) -band $mask)
}
function ConvertTo-HomeIp([string]$value) {
    $text = ([string]$value).Trim()
    $parsed = $null
    if ($text -cnotmatch '^(0|[1-9][0-9]{0,2})(\.(0|[1-9][0-9]{0,2})){3}$' -or -not [Net.IPAddress]::TryParse($text, [ref]$parsed) -or $parsed.ToString() -cne $text) {
        throw ('"' + $text + '" is not a canonical IPv4 address. The Reel app shows the phone''s Wi-Fi address on its connect screen.')
    }
    $b = $parsed.GetAddressBytes()
    if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
        throw ($text + ' is not a home network address (10.x, 172.16-31.x or 192.168.x).')
    }
    return $text
}
function Get-HomeNetworks {
    # This computer's addresses on networks that have a router (home Wi-Fi or Ethernet);
    # host-only virtual adapters have none. VPN addresses are not home addresses.
    foreach ($item in @(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter -and $_.NetAdapter.Status -eq 'Up' })) {
        foreach ($address in @($item.IPv4Address)) {
            if (-not $address) { continue }
            try { [void](ConvertTo-HomeIp $address.IPAddress) } catch { continue }
            [pscustomobject]@{ Alias = $item.InterfaceAlias; Address = $address.IPAddress; Prefix = [int]$address.PrefixLength; Gateway = [string]@($item.IPv4DefaultGateway)[0].NextHop }
        }
    }
}
function Get-RulePhones {
    $rules = @(Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue)
    if ($rules.Count -gt 1) { throw ('There is more than one firewall rule named ' + $ruleName + '. Nothing was changed.') }
    if (-not $rules.Count) { return [pscustomobject]@{ Exists = $false; Phones = @() } }
    $rule = $rules[0]
    $port = $rule | Get-NetFirewallPortFilter
    $app = $rule | Get-NetFirewallApplicationFilter
    if ([string]$rule.Direction -ne 'Inbound' -or [string]$rule.Action -ne 'Allow' -or [string]$port.Protocol -ne 'TCP' -or [string]$port.LocalPort -ne [string]$policy.Port -or [string]$app.Program -ine $python) {
        throw ('The firewall rule ' + $ruleName + ' is not the one this script made (someone edited it). Remove it in Windows Defender Firewall, then run this again.')
    }
    $phones = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress | ForEach-Object { ([string]$_) -replace '/(32|255\.255\.255\.255)$', '' } | Where-Object { $_ -and $_ -ne 'Any' })
    return [pscustomobject]@{ Exists = $true; Phones = $phones; Enabled = ([string]$rule.Enabled -eq 'True') }
}
function Read-Runtime {
    try { return (Get-Content -LiteralPath $runtimePath -Raw | ConvertFrom-Json) } catch { return $null }
}
function Test-LanAnswer([string]$computerIp) {
    # From this computer to its own home address: Reel sees a home network address, so it
    # answers only while AllowLan is on. (The firewall does not filter this computer's own traffic.)
    try {
        $status = Invoke-RestMethod ('http://' + $computerIp + ':' + $policy.Port + '/api/status') -TimeoutSec 5
        return $status.app -eq 'ReelMedia'
    } catch { return $false }
}
function Wait-Reel([int]$oldPid) {
    for ($i = 0; $i -lt 60; $i++) {
        $runtime = Read-Runtime
        if ($runtime -and $runtime.Pid -ne $oldPid) {
            try { $status = Invoke-RestMethod ('http://127.0.0.1:' + $policy.Port + '/api/status') -TimeoutSec 2; if ($status.app -eq 'ReelMedia') { return $runtime } } catch { }
        }
        Start-Sleep -Milliseconds 500
    }
    throw 'Reel did not come back after restarting.'
}
function Restart-Reel {
    $before = Read-Runtime
    $oldPid = if ($before) { [int]$before.Pid } else { -1 }
    Stop-Service ReelMedia
    (Get-Service ReelMedia).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(45))
    Start-Service ReelMedia
    return (Wait-Reel $oldPid)
}
function Write-ConfigText([string]$text) {
    $temporary = $configPath + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllBytes($temporary, [Text.UTF8Encoding]::new($false).GetBytes($text))
        [IO.File]::Replace($temporary, $configPath, [NullString]::Value)
    } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force } }
}

# Current state.
$configBytes = [IO.File]::ReadAllBytes($configPath)
$configText = [Text.UTF8Encoding]::new($false).GetString($configBytes)
$policy = Read-Policy $configPath
$current = Get-RulePhones
$oldPhones = @($current.Phones)
$homes = @(Get-HomeNetworks)
if (-not $homes.Count) { throw 'This computer is not on a home network right now (no Wi-Fi or Ethernet with a router).' }

if ($AskToApply -and -not $PhoneIp) {
    Write-Output ('Phones allowed on the home Wi-Fi now: ' + $(if ($oldPhones.Count) { $oldPhones -join ', ' } else { 'none' }))
    Write-Output 'Open Reel Media on the phone (connected to the home Wi-Fi). Its connect screen shows "This phone''s Wi-Fi address".'
    $PhoneIp = Read-Host 'Type that address here'
    if ($oldPhones.Count -and -not $Remove) {
        $Replace = Read-Host 'If this phone was allowed before under a different address, type the old address to replace it. Otherwise just press Enter'
    }
}
if (-not $PhoneIp) { throw 'Give the phone''s Wi-Fi address with -PhoneIp.' }
$PhoneIp = ConvertTo-HomeIp $PhoneIp
if ($Replace) { $Replace = ConvertTo-HomeIp $Replace }

# The phone must be on this computer's home network, and not the computer, router or a TV.
$homeNet = @($homes | Where-Object { Test-SameNetwork $PhoneIp $_.Address $_.Prefix })[0]
if (-not $homeNet) { throw ($PhoneIp + ' is not on this computer''s home network (' + (($homes | ForEach-Object { $_.Alias + ' ' + $_.Address + '/' + $_.Prefix }) -join ', ') + '). Check the address on the phone.') }
if ($homeNet.Prefix -lt 8 -or $homeNet.Prefix -gt 30) { throw ('Unexpected home network size /' + $homeNet.Prefix + '. Nothing was changed.') }
$mask = ($all32 -shl (32 - $homeNet.Prefix)) -band $all32
$number = ConvertTo-Number $PhoneIp
if (-not $Remove) {
    if ($PhoneIp -eq $homeNet.Address) { throw ($PhoneIp + ' is this computer''s own address. Use the address the Reel app shows on the phone.') }
    if ($PhoneIp -eq $homeNet.Gateway) { throw ($PhoneIp + ' is the router''s address. Use the address the Reel app shows on the phone.') }
    if (($number -band (-bnot $mask -band $all32)) -eq 0 -or ($number -bor (-bnot $mask -band $all32)) -eq $number) { throw ($PhoneIp + ' is not a device address on this network.') }
    foreach ($tv in @(Get-NetFirewallRule -Name 'Reel-TV-*' -ErrorAction SilentlyContinue)) {
        if (@(($tv | Get-NetFirewallAddressFilter).RemoteAddress) -contains $PhoneIp) { throw ($PhoneIp + ' belongs to a TV (' + $tv.DisplayName + '). Use the address the Reel app shows on the phone.') }
    }
}

# Planned phone list.
if ($Remove) {
    if (-not ($oldPhones -contains $PhoneIp)) { Write-Output ('Nothing to change: ' + $PhoneIp + ' is not on the list of home phones (' + $(if ($oldPhones.Count) { $oldPhones -join ', ' } else { 'none' }) + ').'); return }
    $newPhones = @($oldPhones | Where-Object { $_ -ne $PhoneIp })
} else {
    if ($Replace -and -not ($oldPhones -contains $Replace)) { throw ($Replace + ' is not on the list of home phones (' + $(if ($oldPhones.Count) { $oldPhones -join ', ' } else { 'none' }) + '), so there is nothing to replace.') }
    $newPhones = @($oldPhones | Where-Object { $_ -ne $Replace -and $_ -ne $PhoneIp }) + @($PhoneIp)
}
$wantLan = [bool]$newPhones.Count
if ($wantLan -and -not @($policy.PeerMeshIps).Count) { throw 'Reel allows home network devices only while at least one mesh VPN device is saved (Enable-MeshVpn.ps1). Nothing was changed.' }
$runtime = Read-Runtime
$runningLan = if ($runtime) { [bool]$runtime.AllowLan } else { $null }
$ruleChange = (-not $current.Exists -and $wantLan) -or ($current.Exists -and (-not $wantLan -or (($oldPhones | Sort-Object) -join ',') -ne (($newPhones | Sort-Object) -join ',') -or -not $current.Enabled))
$configChange = [bool]$policy.AllowLan -ne $wantLan
$restart = $configChange -or $runningLan -ne $wantLan
$appUrl = 'http://' + $homeNet.Address + ':' + $policy.Port

Write-Output ('Reel computer on the home network: ' + $homeNet.Address + ' (' + $homeNet.Alias + '). The phone app connects to ' + $appUrl + '.')
Write-Output ('Phones allowed now: ' + $(if ($oldPhones.Count) { $oldPhones -join ', ' } else { 'none' }) + '. Reel''s home network setting (AllowLan) is ' + $(if ($policy.AllowLan) { 'on' } else { 'off' }) + '.')
if (-not $Remove) {
    if (Test-Connection -ComputerName $PhoneIp -Count 1 -Quiet -ErrorAction SilentlyContinue) {
        $neighbor = @(Get-NetNeighbor -IPAddress $PhoneIp -ErrorAction SilentlyContinue | Where-Object { $_.LinkLayerAddress -and $_.LinkLayerAddress -ne '00-00-00-00-00-00' })[0]
        Write-Output ($PhoneIp + ' answers on the network' + $(if ($neighbor) { ' (hardware address ' + $neighbor.LinkLayerAddress + ')' } else { '' }) + '.')
    } else {
        Write-Output ($PhoneIp + ' did not answer just now. That is fine if the phone''s screen is off; check the address if it is on.')
    }
}
if (-not $ruleChange -and -not $restart) { Write-Output ('Nothing to change: ' + $PhoneIp + $(if ($Remove) { ' is not allowed.' } else { ' is already allowed. On the phone, tap Connect to Reel.' })); return }
if ($ruleChange) {
    if (-not $wantLan) { Write-Output ('Will remove firewall rule ' + $ruleName + '.') }
    elseif ($current.Exists) { Write-Output ('Will change firewall rule ' + $ruleName + ' to allow: ' + ($newPhones -join ', ') + '.') }
    else { Write-Output ('Will add firewall rule ' + $ruleName + ' for ' + ($newPhones -join ', ') + ' (TCP ' + $policy.Port + ', Reel''s Python only).') }
}
if ($configChange) { Write-Output ('Will turn Reel''s home network setting (AllowLan) ' + $(if ($wantLan) { 'on' } else { 'off' }) + '.') }
if ($restart) { Write-Output 'Will restart Reel. That takes a few seconds and stops anything playing, on phones and TVs; it refuses while someone is watching.' }
if (-not $Apply -and -not $AskToApply) { Write-Output 'Nothing was changed. Run again with -Apply to make these changes.'; return }
if ($AskToApply) { [void](Read-Host 'Press Enter to apply this, or close this window to cancel') }

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from an administrator window (Allow-Home-Phone.cmd asks for permission itself).'
}
# Hold Reel's network lock so Enable-MeshVpn.ps1 or a firewall repair cannot run at the same time.
try { $lock = [IO.File]::Open((Join-Path $installRoot '.reel-network.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None) }
catch { throw 'Another Reel network change is running. Wait for it to finish, then run this again.' }
try {
    if (Test-Path -LiteralPath (Join-Path $installRoot '.reel-network.pending.json')) { throw 'An earlier Reel network change needs recovery (.reel-network.pending.json). Nothing was changed.' }
    if ([Convert]::ToBase64String($configBytes) -cne [Convert]::ToBase64String([IO.File]::ReadAllBytes($configPath))) { throw 'Reel''s settings changed while this was running. Run it again.' }
    if ($restart) {
        # A restart interrupts playback, including TVs routed through Reel and the companion.
        @'
import pathlib,sqlite3,sys,time
c=sqlite3.connect((pathlib.Path(sys.argv[1])/'data/reel.db').as_uri()+'?mode=ro',uri=True)
sys.exit(3 if c.execute('SELECT COUNT(*) FROM progress WHERE updated>?',(time.time()-120,)).fetchone()[0] else 0)
'@ | & $python -I - $installRoot
        if ($LASTEXITCODE -ne 0) { throw 'Someone is watching on Reel right now. Run this again when viewing has finished. Nothing was changed.' }
        $jobs = @(Get-ChildItem -LiteralPath (Join-Path $installRoot 'data\cache') -Directory -Filter 'job-*' -ErrorAction SilentlyContinue)
        $writing = @($jobs | Where-Object { @(Get-ChildItem -LiteralPath $_.FullName -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) }).Count })
        if ($writing.Count) { throw 'Reel is converting a video for someone right now. Run this again when viewing has finished. Nothing was changed.' }
    }

    # Planned setting, checked by Reel's own validator before it is saved.
    $newText = $configText
    if ($configChange) {
        $found = [regex]::Matches($configText, '("AllowLan"\s*:\s*)(true|false)')
        if ($found.Count -ne 1) { throw 'Reel''s settings file does not have exactly one AllowLan entry. Nothing was changed.' }
        $value = $found[0].Groups[2]
        $newText = $configText.Substring(0, $value.Index) + $(if ($wantLan) { 'true' } else { 'false' }) + $configText.Substring($value.Index + $value.Length)
        $check = Join-Path $env:TEMP ('reel-config-check-' + [Guid]::NewGuid().ToString('N') + '.json')
        try { [IO.File]::WriteAllBytes($check, [Text.UTF8Encoding]::new($false).GetBytes($newText)); $planned = Read-Policy $check } finally { Remove-Item -LiteralPath $check -Force -ErrorAction SilentlyContinue }
        if ([bool]$planned.AllowLan -ne $wantLan -or $planned.Port -ne $policy.Port -or $planned.BindAddress -ne $policy.BindAddress -or ((@($planned.PeerMeshIps) | Sort-Object) -join ',') -ne ((@($policy.PeerMeshIps) | Sort-Object) -join ',')) { throw 'The new settings would change more than AllowLan. Nothing was changed.' }
    }

    $backup = Join-Path $installRoot ('backups\home-phone-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    [IO.File]::WriteAllBytes((Join-Path $backup 'reel-config.json'), $configBytes)
    [ordered]@{ firewallRule = $ruleName; ruleExisted = $current.Exists; phones = $oldPhones; allowLan = [bool]$policy.AllowLan } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $backup 'previous.json') -Encoding UTF8

    $ruleCreated = $false; $ruleChanged = $false; $ruleRemoved = $false; $configWritten = $false; $restarted = $false
    try {
        if ($ruleChange) {
            if (-not $wantLan) { Remove-NetFirewallRule -Name $ruleName; $ruleRemoved = $true }
            elseif ($current.Exists) { Set-NetFirewallRule -Name $ruleName -RemoteAddress ([string[]]$newPhones) -Enabled True; $ruleChanged = $true }
            else {
                New-NetFirewallRule -Name $ruleName -DisplayName $ruleDisplay -Description 'Made by Allow-Home-Phone.ps1. Each address is one phone on the home Wi-Fi.' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $policy.Port -RemoteAddress ([string[]]$newPhones) -Program $python -Profile Any -EdgeTraversalPolicy Block | Out-Null
                $ruleCreated = $true
            }
        }
        if ($configChange) { Write-ConfigText $newText; $configWritten = $true }
        if ($restart) { $restarted = $true; $runtime = Restart-Reel }

        # Checks.
        $saved = Read-Policy $configPath
        if ([bool]$saved.AllowLan -ne $wantLan) { throw 'Reel''s saved AllowLan setting is not what was planned.' }
        if ([bool]$runtime.AllowLan -ne $wantLan) { throw 'The running Reel did not take the AllowLan setting.' }
        if (((@($runtime.PeerMeshIps) | Sort-Object) -join ',') -ne ((@($policy.PeerMeshIps) | Sort-Object) -join ',')) { throw 'The running Reel lost a mesh VPN device.' }
        $after = Get-RulePhones
        if ($wantLan -and (-not $after.Exists -or (($after.Phones | Sort-Object) -join ',') -ne (($newPhones | Sort-Object) -join ','))) { throw 'The firewall rule does not list the planned phones.' }
        if (-not $wantLan -and $after.Exists) { throw 'The firewall rule is still there.' }
        if ((Test-LanAnswer $homeNet.Address) -ne $wantLan) { throw $(if ($wantLan) { 'Reel does not answer on its home network address.' } else { 'Reel still answers on its home network address.' }) }
    } catch {
        $failure = $_
        $problems = @()
        try {
            if ($ruleCreated) { Remove-NetFirewallRule -Name $ruleName }
            if ($ruleChanged) { Set-NetFirewallRule -Name $ruleName -RemoteAddress ([string[]]$oldPhones) -Enabled $(if ($current.Enabled) { 'True' } else { 'False' }) }
            if ($ruleRemoved) { New-NetFirewallRule -Name $ruleName -DisplayName $ruleDisplay -Description 'Made by Allow-Home-Phone.ps1. Each address is one phone on the home Wi-Fi.' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $policy.Port -RemoteAddress ([string[]]$oldPhones) -Program $python -Profile Any -EdgeTraversalPolicy Block | Out-Null }
        } catch { $problems += ('firewall: ' + $_.Exception.Message) }
        try { if ($configWritten) { Write-ConfigText $configText } } catch { $problems += ('settings: ' + $_.Exception.Message) }
        try { if ($restarted -or (Get-Service ReelMedia).Status -ne 'Running') { [void](Restart-Reel) } } catch { $problems += ('restart: ' + $_.Exception.Message) }
        if ($problems.Count) { throw ('This did not work (' + $failure + ') and putting things back was incomplete: ' + ($problems -join '; ') + '. The previous settings are in ' + $backup + '.') }
        throw ('This did not work, so the previous settings were restored. ' + $failure)
    }
} finally { $lock.Dispose() }

$result = [ordered]@{ changedAt = (Get-Date).ToString('o'); computer = $homeNet.Address; appAddress = $appUrl; phones = $newPhones; previousPhones = $oldPhones; allowLan = $wantLan; firewallRule = $ruleName; restartedReel = $restart; backup = $backup }
$result | ConvertTo-Json | Set-Content -LiteralPath $resultPath -Encoding UTF8
if ($Remove) { Write-Output ('Done. ' + $PhoneIp + ' can no longer reach Reel. Phones still allowed: ' + $(if ($newPhones.Count) { $newPhones -join ', ' } else { 'none' }) + '.') }
else { Write-Output ('Done. The phone at ' + $PhoneIp + ' can reach Reel at ' + $appUrl + '. On the phone, tap Connect to Reel and sign in.' + $(if ($restart) { ' Reopen Reel on the TVs if they were open.' } else { '' })) }
