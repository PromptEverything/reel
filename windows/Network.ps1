Set-StrictMode -Version Latest

function ConvertTo-ReelPeerMeshIps([object[]]$Values,[switch]$Firewall) {
    $seen=@{}
    foreach ($value in $Values) {
        if ($value -isnot [string]) { throw 'Each mesh VPN peer must be an IPv4 string.' }
        $text=$value
        if ($Firewall -and $text.EndsWith('/32')) { $text=$text.Substring(0,$text.Length-3) }
        if ($text -cnotmatch '^(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})\.(0|[1-9][0-9]{0,2})$') { throw 'Use an exact dotted-decimal mesh VPN IPv4 address, without a subnet or wildcard.' }
        $address=$null
        if (-not [Net.IPAddress]::TryParse($text,[ref]$address) -or $address.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or $address.ToString() -cne $text) { throw 'Invalid mesh VPN IPv4 address.' }
        $bytes=$address.GetAddressBytes()
        if ($bytes[0] -ne 100 -or $bytes[1] -lt 64 -or $bytes[1] -gt 127) { throw 'Mesh VPN peers must be individual addresses in 100.64.0.0/10.' }
        if (-not $seen.ContainsKey($text)) { $seen[$text]=$true; $text }
    }
}

function Get-ReelPeerMeshIps($Config) {
    if ($Config.PSObject.Properties['PeerMeshIps']) {
        if ($null -eq $Config.PeerMeshIps -or $Config.PeerMeshIps -isnot [Array]) { throw 'PeerMeshIps must be an array.' }
        ConvertTo-ReelPeerMeshIps @($Config.PeerMeshIps)
    } elseif ($Config.PSObject.Properties['PeerMeshIp']) {
        if ($Config.PeerMeshIp -isnot [string]) { throw 'Legacy PeerMeshIp must be a string.' }
        if ($Config.PeerMeshIp -ne '') { ConvertTo-ReelPeerMeshIps @($Config.PeerMeshIp) }
    }
}

function Merge-ReelPeerMeshIps($Config,[object[]]$Additional) {
    ConvertTo-ReelPeerMeshIps (@(Get-ReelPeerMeshIps $Config)+@($Additional))
}

function Test-ReelPeerSet($Left,$Right,[switch]$Firewall) {
    try {
        $a=@(ConvertTo-ReelPeerMeshIps @($Left) | Sort-Object)
        $b=@(ConvertTo-ReelPeerMeshIps @($Right) -Firewall:$Firewall | Sort-Object)
        return [bool](($a -join ',') -ceq ($b -join ','))
    } catch { return $false }
}

function Resolve-ReelNetworkConfig($Config) {
    if (-not $Config.PSObject.Properties['Port'] -or $Config.Port -is [bool] -or ($Config.Port -isnot [int] -and $Config.Port -isnot [long]) -or $Config.Port -lt 1024 -or $Config.Port -gt 65535) { throw 'Invalid Reel port.' }
    if (-not $Config.PSObject.Properties['BindAddress'] -or $Config.BindAddress -notin @('127.0.0.1','0.0.0.0')) { throw 'Unsupported Reel binding.' }
    $lan=$false
    if ($Config.PSObject.Properties['AllowLan']) {
        if ($Config.AllowLan -isnot [bool]) { throw 'AllowLan must be a boolean.' }
        $lan=$Config.AllowLan
    }
    $peers=@(Get-ReelPeerMeshIps $Config)
    if ($peers.Count) {
        if ($Config.BindAddress -ne '0.0.0.0') { throw 'Saved peers require the remote binding. Run Enable-MeshVpn.ps1 to restore access.' }
    } elseif ($Config.BindAddress -ne '127.0.0.1' -or $lan) { throw 'Remote or LAN access requires explicit saved mesh VPN peers.' }
    $result=$Config | ConvertTo-Json -Depth 20 | ConvertFrom-Json
    $result | Add-Member -NotePropertyName PeerMeshIps -NotePropertyValue ([string[]]$peers) -Force
    $result | Add-Member -NotePropertyName AllowLan -NotePropertyValue ([bool]$lan) -Force
    $result.PSObject.Properties.Remove('PeerMeshIp')
    return $result
}

function Get-ReelNetworkConfig([string]$InstallDir) { Resolve-ReelNetworkConfig (Get-ReelConfig $InstallDir) }

function Get-ReelFirewallIssues([string]$InstallDir,$Config) {
    $peers=@(Get-ReelPeerMeshIps $Config)
    if (-not $peers.Count) { return }
    $rules=@(Get-NetFirewallRule -PolicyStore ActiveStore -Name 'ReelStandalone-MeshVpn' -ErrorAction SilentlyContinue)
    if ($rules.Count -ne 1) { 'The mesh VPN firewall rule is missing or ambiguous.'; return }
    $rule=$rules[0]
    $address=$rule | Get-NetFirewallAddressFilter
    $port=$rule | Get-NetFirewallPortFilter
    $app=$rule | Get-NetFirewallApplicationFilter
    $interface=$rule | Get-NetFirewallInterfaceFilter
    $interfaceType=$rule | Get-NetFirewallInterfaceTypeFilter
    $exe=[IO.Path]::GetFullPath((Join-Path $InstallDir 'python\python.exe'))
    if ([string]$rule.Enabled -ne 'True' -or [string]$rule.Direction -ne 'Inbound' -or [string]$rule.Action -ne 'Allow') { 'The mesh VPN firewall rule is disabled or does not allow inbound connections.' }
    if ([string]$rule.Profile -ne 'Any') { 'The mesh VPN firewall rule does not cover all network profiles.' }
    if (-not (Test-ReelPeerSet $peers @($address.RemoteAddress) -Firewall)) { 'The firewall peer set differs from the saved exact mesh VPN peer set.' }
    if ([string]$address.LocalAddress -ne 'Any') { 'The firewall rule is tied to a local address that can change.' }
    if ([string]$interface.InterfaceAlias -ne 'Any' -or [string]$interfaceType.InterfaceType -ne 'Any') { 'The firewall rule is tied to a particular network adapter or type.' }
    if ([string]$port.Protocol -notin @('TCP','6') -or [string]$port.LocalPort -ne [string]$Config.Port -or [string]$port.RemotePort -ne 'Any') { 'The firewall TCP port differs from Reel configuration.' }
    if ([string]$app.Program -ine $exe) { 'The firewall rule targets a different Python executable.' }
    if ([string]$rule.EdgeTraversalPolicy -ne 'Block') { 'The firewall rule permits edge traversal.' }
}

function ConvertTo-ReelPSLiteral([string]$Value) { return "'"+$Value.Replace("'","''")+"'" }
function Invoke-ReelElevatedScript([string]$Script,[string]$InstallDir,[string]$Extra='',[switch]$NonInteractive) {
    # Encode the command, not peer data in command-line array syntax. Paths are quoted as PS literals.
    $command='try { & '+(ConvertTo-ReelPSLiteral $Script)+' -InstallDir '+(ConvertTo-ReelPSLiteral $InstallDir)+' '+$Extra+'; exit 0 } catch { Write-Error $_; exit 1 }'
    $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
    $windowStyle=if ($NonInteractive) { 'Hidden' } else { 'Normal' }
    $process=Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Verb RunAs -WindowStyle $windowStyle -ArgumentList @('-NoProfile','-ExecutionPolicy','RemoteSigned','-EncodedCommand',$encoded) -PassThru -Wait
    if ($process.ExitCode -ne 0) { throw 'The elevated network operation failed or was cancelled. Review its error and any retained backup before retrying.' }
}

function Assert-ReelFirewall([string]$InstallDir,$Config,[switch]$Repair) {
    $issues=@(Get-ReelFirewallIssues $InstallDir $Config)
    if (-not $issues.Count) { return }
    if (-not $Repair) { throw ($issues -join ' ') }
    Write-Warning ($issues -join ' ')
    Write-Host 'Restoring the complete saved mesh VPN peer set. Existing LAN rules are unchanged.'
    Invoke-ReelElevatedScript (Join-Path $InstallDir 'windows\Set-Firewall.ps1') $InstallDir -NonInteractive
    $issues=@(Get-ReelFirewallIssues $InstallDir $Config)
    if ($issues.Count) { throw ('Firewall verification failed after repair: '+($issues -join ' ')) }
}

function Get-ReelService([string]$InstallDir) {
    $service=Get-Service -Name ReelMedia -ErrorAction SilentlyContinue
    if (-not $service) { return $null }
    $settingsPath=Join-Path $env:ProgramData 'ReelMediaService\service-settings.json'
    if (-not (Test-Path -LiteralPath $settingsPath)) { throw 'ReelMedia service exists without its installation settings.' }
    $settings=Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
    if ([IO.Path]::GetFullPath($settings.InstallDir).TrimEnd('\') -ine [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')) { throw 'ReelMedia service belongs to another installation.' }
    return $service
}

function Get-ReelRuntimeStatus([string]$InstallDir,$Config) {
    # A restricted process inspection is NOT proof that the running policy is stale.
    # This distinction prevents an ordinary Diagnostics/Start call restarting a healthy service.
    try { $expected=Resolve-ReelNetworkConfig $Config } catch { return [PSCustomObject]@{State='Unverifiable';Reason=$_.Exception.Message} }
    $listeners=@(Get-NetTCPConnection -State Listen -LocalPort $expected.Port -ErrorAction SilentlyContinue)
    if (-not $listeners.Count) {
        # Do not launch a second standalone server against the same data after a manual port edit.
        try {
            $prior=Get-Content -LiteralPath (Join-Path $InstallDir 'data\network-runtime.json') -Raw|ConvertFrom-Json
            if ($prior.PSObject.Properties['Port'] -and $prior.PSObject.Properties['Pid'] -and ($prior.Port -is [int] -or $prior.Port -is [long]) -and $prior.Port -ge 1024 -and $prior.Port -le 65535 -and $prior.Port -ne $expected.Port) {
                $priorListeners=@(Get-NetTCPConnection -State Listen -LocalPort $prior.Port -ErrorAction SilentlyContinue|Where-Object { $_.OwningProcess -eq $prior.Pid })
                if ($priorListeners.Count) { return [PSCustomObject]@{State='Unverifiable';Reason='The recorded Reel process still listens on the previous port. Stop that verified instance before changing the saved port; no new process was launched.'} }
            }
        } catch { }
        return [PSCustomObject]@{State='Stale';Reason='No listener on the saved port.'}
    }
    try { $runtime=Get-Content -LiteralPath (Join-Path $InstallDir 'data\network-runtime.json') -Raw|ConvertFrom-Json }
    catch { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime metadata is unreadable. No automatic restart was requested.'} }
    if (-not $runtime.PSObject.Properties['Pid'] -or ($runtime.Pid -isnot [int] -and $runtime.Pid -isnot [long])) { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime process identity is unavailable.'} }
    try {
        $process=Get-Process -Id $runtime.Pid -ErrorAction Stop
        if (-not $process -or -not $process.Path -or -not $process.StartTime) { return [PSCustomObject]@{State='Unverifiable';Reason='Windows did not expose the running process path/start time. Run diagnostics from an approved elevated session; no automatic restart was requested.'} }
        $exe=[IO.Path]::GetFullPath((Join-Path $InstallDir 'python\python.exe'))
        if ($process.Path -ine $exe) { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime PID belongs to another executable.'} }
        $matching=@($listeners|Where-Object { $_.OwningProcess -eq $runtime.Pid })
        if (-not $matching.Count) { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime PID does not own the saved listening port.'} }
        if (-not $runtime.PSObject.Properties['PeerMeshIps'] -or -not $runtime.PSObject.Properties['StartedUnix']) { return [PSCustomObject]@{State='Stale';Reason='Running Reel predates the full peer-set runtime schema.'} }
        if ($runtime.StartedUnix -isnot [double] -and $runtime.StartedUnix -isnot [decimal] -and $runtime.StartedUnix -isnot [long] -and $runtime.StartedUnix -isnot [int]) { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime process creation time is invalid.'} }
        $epoch=[DateTime]::SpecifyKind([DateTime]'1970-01-01',[DateTimeKind]::Utc)
        $started=($process.StartTime.ToUniversalTime()-$epoch).TotalSeconds
        if ([Math]::Abs($started-[double]$runtime.StartedUnix) -ge 2) { return [PSCustomObject]@{State='Unverifiable';Reason='Runtime PID was reused or its creation identity does not match.'} }
        $actual=Resolve-ReelNetworkConfig $runtime
        $bindMatches=@($matching|Where-Object { $_.LocalAddress -eq $expected.BindAddress }).Count -gt 0
        if ($bindMatches -and $actual.Port -eq $expected.Port -and $actual.BindAddress -eq $expected.BindAddress -and $actual.AllowLan -eq $expected.AllowLan -and (Test-ReelPeerSet $expected.PeerMeshIps $actual.PeerMeshIps)) { return [PSCustomObject]@{State='Current';Reason='Full policy and process identity verified.'} }
        return [PSCustomObject]@{State='Stale';Reason='Verified Reel process has a different saved network policy.'}
    } catch { return [PSCustomObject]@{State='Unverifiable';Reason='Cannot inspect the running network policy: '+$_.Exception.Message} }
}
function Test-ReelRuntimeConfig([string]$InstallDir,$Config) { return [bool]((Get-ReelRuntimeStatus $InstallDir $Config).State -eq 'Current') }

# Only the application-owned mesh VPN rule is changed. LAN and unrelated rules are untouched.
function Get-ReelFirewallState {
    $rules=@(Get-NetFirewallRule -PolicyStore PersistentStore -Name 'ReelStandalone-MeshVpn' -ErrorAction SilentlyContinue)
    if ($rules.Count -gt 1) { throw 'Ambiguous persistent mesh VPN rule; nothing was changed.' }
    if (-not $rules.Count) { return @{Existed=$false;Parameters=@{}} }
    $rule=$rules[0];$address=$rule|Get-NetFirewallAddressFilter;$port=$rule|Get-NetFirewallPortFilter;$app=$rule|Get-NetFirewallApplicationFilter;$interface=$rule|Get-NetFirewallInterfaceFilter;$type=$rule|Get-NetFirewallInterfaceTypeFilter
    return @{Existed=$true;Parameters=@{Name='ReelStandalone-MeshVpn';Direction=[string]$rule.Direction;Action=[string]$rule.Action;Enabled=[string]$rule.Enabled;Profile=[string]$rule.Profile;EdgeTraversalPolicy=[string]$rule.EdgeTraversalPolicy;Protocol=[string]$port.Protocol;LocalPort=@($port.LocalPort);RemotePort=@($port.RemotePort);LocalAddress=@($address.LocalAddress);RemoteAddress=@($address.RemoteAddress);Program=[string]$app.Program;InterfaceAlias=@($interface.InterfaceAlias);InterfaceType=[string]$type.InterfaceType}}
}

function Restore-ReelFirewallState($State) {
    if (-not $State.Existed) {
        Get-NetFirewallRule -PolicyStore PersistentStore -Name 'ReelStandalone-MeshVpn' -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction Stop
    } else {
        $parameters=$State.Parameters
        Set-NetFirewallRule @parameters -PolicyStore PersistentStore -ErrorAction Stop | Out-Null
    }
    $restored=Get-ReelFirewallState
    if ($restored.Existed -ne $State.Existed) { throw 'Firewall restoration could not be verified.' }
    if ($State.Existed) {
        foreach ($key in $State.Parameters.Keys) {
            $expected=@($State.Parameters[$key] | ForEach-Object { ([string]$_).ToLowerInvariant() -replace '/32$','' } | Sort-Object -Unique) -join ','
            $actual=@($restored.Parameters[$key] | ForEach-Object { ([string]$_).ToLowerInvariant() -replace '/32$','' } | Sort-Object -Unique) -join ','
            if ($actual -cne $expected) { throw "Firewall restoration differs at $key." }
        }
    }
}

function Set-ReelFirewallPolicy([string]$InstallDir,$Config) {
    $config=Resolve-ReelNetworkConfig $Config
    if (-not $config.PeerMeshIps.Count) { return } # localhost binding makes existing rule inert
    $exe=(Resolve-Path -LiteralPath (Join-Path $InstallDir 'python\python.exe')).Path
    $parameters=@{Name='ReelStandalone-MeshVpn';Direction='Inbound';Action='Allow';Enabled='True';Protocol='TCP';LocalPort=$config.Port;RemotePort='Any';LocalAddress='Any';RemoteAddress=[string[]]$config.PeerMeshIps;Program=$exe;Profile='Any';InterfaceAlias='Any';InterfaceType='Any';EdgeTraversalPolicy='Block'}
    if (Get-NetFirewallRule -Name 'ReelStandalone-MeshVpn' -PolicyStore PersistentStore -ErrorAction SilentlyContinue) { Set-NetFirewallRule @parameters -PolicyStore PersistentStore -ErrorAction Stop | Out-Null }
    else { New-NetFirewallRule @parameters -DisplayName 'Reel - exact mesh VPN peers' -PolicyStore PersistentStore -ErrorAction Stop | Out-Null }
    Assert-ReelFirewall $InstallDir $config
}

function Enter-ReelNetworkLock([string]$InstallDir) {
    try { return [IO.File]::Open((Join-Path $InstallDir '.reel-network.lock'),[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None) }
    catch { throw 'Another Reel network operation is running. Wait for it to finish.' }
}
function Write-ReelConfigBytes([string]$InstallDir,[byte[]]$Bytes) {
    $path=Join-Path $InstallDir 'reel-config.json';$temporary=$path+'.'+[Guid]::NewGuid().ToString('N')+'.tmp'
    try { [IO.File]::WriteAllBytes($temporary,$Bytes);[IO.File]::Replace($temporary,$path,[NullString]::Value) }
    finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force } }
}
function Write-ReelConfig([string]$InstallDir,$Config) {
    $validated=Resolve-ReelNetworkConfig $Config
    Write-ReelConfigBytes $InstallDir ([Text.UTF8Encoding]::new($false).GetBytes(($validated|ConvertTo-Json -Depth 20)))
}
function Test-ReelWasRunning([string]$InstallDir) {
    $service=Get-ReelService $InstallDir
    if ($service) { return [bool]($service.Status -ne 'Stopped') }
    return [bool](@(Get-ReelProcess $InstallDir).Count)
}
function Start-ReelNetworkServer([string]$InstallDir) { & (Join-Path $InstallDir 'windows\Start-Reel.ps1') -InstallDir $InstallDir -NoBrowser -NetworkTransaction }

function Write-ReelTransactionMarker([string]$Path,$State) {
    $temporary=$Path+'.'+[Guid]::NewGuid().ToString('N')+'.tmp'
    try {
        [IO.File]::WriteAllText($temporary,($State|ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))
        if (Test-Path -LiteralPath $Path) { [IO.File]::Replace($temporary,$Path,[NullString]::Value) }
        else { [IO.File]::Move($temporary,$Path) }
    } finally { if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force } }
}

function Invoke-ReelNetworkTransaction([string]$InstallDir,$DesiredConfig,$Session,[string]$ExpectedConfigHash='',[switch]$DisableRemote) {
    $desired=Resolve-ReelNetworkConfig $DesiredConfig
    $lock=Enter-ReelNetworkLock $InstallDir
    $lease=$null;$leasePath=$null
    $pending=Join-Path $InstallDir '.reel-network.pending.json'
    try {
        if (Test-Path -LiteralPath $pending) { throw 'An earlier network operation needs recovery. Review .reel-network.pending.json and its backup before retrying.' }
        $configPath=Join-Path $InstallDir 'reel-config.json'
        if ($ExpectedConfigHash -and (Get-FileHash -LiteralPath $configPath -Algorithm SHA256).Hash -ne $ExpectedConfigHash) { throw 'Configuration changed while preparing. Retry against the new configuration.' }
        $original=[IO.File]::ReadAllBytes($configPath)
        $old=Get-ReelNetworkConfig $InstallDir
        if ($DisableRemote -and ($desired.PeerMeshIps.Count -or $desired.BindAddress -ne '127.0.0.1' -or $desired.AllowLan)) { throw 'DisableRemote requires a local-only policy.' }
        if (-not $DisableRemote -and $desired.AllowLan -ne $old.AllowLan) { throw 'This operation preserves AllowLan. It cannot enable or disable LAN access.' }
        $firewall=Get-ReelFirewallState
        $wasRunning=Test-ReelWasRunning $InstallDir
        $backup=Join-Path $InstallDir ('backups\network-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $backup -Force | Out-Null
        [IO.File]::WriteAllBytes((Join-Path $backup 'reel-config.json'),$original)
        $firewall | Export-Clixml -LiteralPath (Join-Path $backup 'mesh-firewall.xml') -Depth 8
        $leaseName='.reel-network.start-'+[Guid]::NewGuid().ToString('N')+'.lock'
        $leasePath=Join-Path $InstallDir $leaseName
        $lease=[IO.File]::Open($leasePath,[IO.FileMode]::CreateNew,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        $epoch=[DateTime]::SpecifyKind([DateTime]'1970-01-01',[DateTimeKind]::Utc)
        $transaction=@{Backup=$backup;WasRunning=$wasRunning;Created=(Get-Date -Format o);Phase='Prepared';StartupLeaseFile=$leaseName;TransactionPid=$PID;TransactionStartedUnix=([Diagnostics.Process]::GetCurrentProcess().StartTime.ToUniversalTime()-$epoch).TotalSeconds}
        Write-ReelTransactionMarker $pending $transaction
        try {
            Stop-ReelServer $InstallDir $Session
            Set-ReelFirewallPolicy $InstallDir $desired
            Write-ReelConfig $InstallDir $desired
            $transaction.Phase='Starting';Write-ReelTransactionMarker $pending $transaction
            Start-ReelNetworkServer $InstallDir
            Remove-Item -LiteralPath $pending -Force
            Write-Host "Network policy verified. Previous configuration and firewall snapshot: $backup"
        } catch {
            $failure=$_.Exception.Message;$rollback=@();$stopped=$false
            try { $transaction.Phase='Recovering';Write-ReelTransactionMarker $pending $transaction } catch { $rollback+='marker: '+$_.Exception.Message }
            try { Stop-ReelServer $InstallDir $Session;$stopped=$true } catch { $rollback+='stop: '+$_.Exception.Message }
            try { Write-ReelConfigBytes $InstallDir $original } catch { $rollback+='config: '+$_.Exception.Message }
            try { Restore-ReelFirewallState $firewall } catch { $rollback+='firewall: '+$_.Exception.Message }
            if ($wasRunning -and $stopped -and -not $rollback.Count) { try { $transaction.Phase='Restoring';Write-ReelTransactionMarker $pending $transaction;Start-ReelNetworkServer $InstallDir } catch { $rollback+='restart: '+$_.Exception.Message } }
            if (-not $rollback.Count) { Remove-Item -LiteralPath $pending -Force;throw "Network change failed; previous state restored. Backup: $backup. Cause: $failure" }
            try { $transaction.Phase='RecoveryRequired';Write-ReelTransactionMarker $pending $transaction } catch { $rollback+='marker: '+$_.Exception.Message }
            throw "Network change failed ($failure). Recovery is incomplete: $($rollback -join '; '). Keep the pending marker; use backup $backup and the rollback instructions."
        }
    } finally {
        if ($lease) { $lease.Dispose() }
        if ($lease -and $leasePath -and (Test-Path -LiteralPath $leasePath)) { try { Remove-Item -LiteralPath $leasePath -Force } catch { Write-Warning 'An inactive startup lease file remains; it grants no access without its exclusive lock.' } }
        $lock.Dispose()
    }
}
