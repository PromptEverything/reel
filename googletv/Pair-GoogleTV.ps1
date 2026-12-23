# Pair one device using the endpoint shown by its Wireless debugging dialog.
# The pairing code is entered directly in adb and never saved here.
[CmdletBinding()]
param([string]$Endpoint)
$ErrorActionPreference = 'Stop'
$adb = if ($env:ANDROID_HOME) { Join-Path $env:ANDROID_HOME 'platform-tools\adb.exe' } else { (Get-Command adb.exe -ErrorAction Stop).Source }
if (-not (Test-Path -LiteralPath $adb -PathType Leaf)) { throw 'Install the Android SDK Platform Tools and set ANDROID_HOME.' }
if (-not $Endpoint) {
    Write-Host 'On the TV open Developer options > Wireless debugging > Pair device with pairing code.'
    $Endpoint = Read-Host 'Enter the private IPv4 address and pairing port shown on that TV (address:port)'
}
$address = $null
if ($Endpoint -notmatch '^([0-9.]+):([1-9][0-9]{0,4})$' -or [int]$Matches[2] -gt 65535 -or
    -not [System.Net.IPAddress]::TryParse($Matches[1], [ref]$address) -or $Matches[1] -cne $address.ToString()) {
    throw 'Enter a canonical IPv4 address and a valid pairing port.'
}
$b = $address.GetAddressBytes()
if (-not ($b[0] -eq 10 -or ($b[0] -eq 172 -and $b[1] -ge 16 -and $b[1] -le 31) -or ($b[0] -eq 192 -and $b[1] -eq 168))) {
    throw 'Pairing is restricted to a local private network.'
}
& $adb pair $Endpoint
if ($LASTEXITCODE -ne 0) { throw 'Pairing failed. Check the current endpoint and pairing code.' }
Write-Host 'Paired. Use the connection port from Wireless debugging for adb connect.'
