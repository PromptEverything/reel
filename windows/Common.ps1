Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
function Get-ReelConfig([string]$InstallDir) {
    $path=Join-Path $InstallDir 'reel-config.json'
    if (-not (Test-Path -LiteralPath $path)) { throw 'Run Install-Reel.ps1 before starting Reel.' }
    return Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
}
function Get-ReelProcess([string]$InstallDir) {
    $exe=[IO.Path]::GetFullPath((Join-Path $InstallDir 'python\python.exe'))
    $config=Get-ReelConfig $InstallDir
    # Only this installation's configured listener belongs to this operation.
    # An unrelated Python application must not be waited on or stopped.
    $listeners=@(Get-NetTCPConnection -State Listen -LocalPort $config.Port -ErrorAction SilentlyContinue)
    $owners=@($listeners | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($owner in $owners) {
        $process=Get-Process -Id $owner -ErrorAction SilentlyContinue
        if ($process) { try { if ($process.Path -ieq $exe) { $process } } catch { } }
    }
}
function Open-ReelAdmin([string]$InstallDir) {
    $config=Get-ReelConfig $InstallDir
    $base="http://127.0.0.1:$($config.Port)"
    $name=Read-Host 'Reel administrator username'
    $secure=Read-Host 'Reel administrator password' -AsSecureString
    $credential=[Management.Automation.PSCredential]::new($name,$secure)
    try {
        $body=@{name=$name;password=$credential.GetNetworkCredential().Password}|ConvertTo-Json
        $me=Invoke-RestMethod -Uri "$base/api/login" -Method Post -Headers @{'X-Reel-Request'='1'} -ContentType 'application/json' -Body $body -SessionVariable webSession
    } finally { $body=$null; $credential=$null; $secure=$null }
    if (-not $me.admin) { throw 'An administrator account is required.' }
    return @{Base=$base;Web=$webSession;Headers=@{'X-Reel-Request'='1';'X-Reel-CSRF'=$me.csrf}}
}
function Stop-ReelServer([string]$InstallDir,$Session) {
    $service=Get-ReelService $InstallDir
    if ($service) {
        if ($service.Status -ne 'Stopped') { Stop-Service -Name ReelMedia; $service.WaitForStatus('Stopped',[TimeSpan]::FromSeconds(60)) }
        return
    }
    $processes=@(Get-ReelProcess $InstallDir)
    if (-not $processes.Count) { return }
    Invoke-RestMethod -Uri "$($Session.Base)/api/admin/shutdown" -Method Post -WebSession $Session.Web -Headers $Session.Headers -ContentType 'application/json' -Body '{}' | Out-Null
    foreach ($process in $processes) { if (-not $process.WaitForExit(45000)) { throw 'Reel is still stopping. Wait for its server window to close, then retry.' } }
}
. (Join-Path $PSScriptRoot 'Network.ps1')
