[CmdletBinding()]
param([string]$InstallDir=(Join-Path $env:LOCALAPPDATA 'ReelMediaStandalone'),[ValidateRange(1024,65535)][int]$Port=8097,[switch]$NoLaunch)
. (Join-Path $PSScriptRoot 'Common.ps1')
if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitOperatingSystem) { throw 'Reel requires 64-bit Windows 10/11 or a supported Windows Server.' }
if ($InstallDir.StartsWith('\\')) { throw 'Install Reel on the Windows local drive. Your media can stay on the NAS.' }
$InstallDir=[IO.Path]::GetFullPath($InstallDir)
$source=Split-Path $PSScriptRoot -Parent
if (Test-Path -LiteralPath (Join-Path $InstallDir 'reel-config.json')) {
    if (-not (Test-Path -LiteralPath (Join-Path $source 'update-manifest.json') -PathType Leaf)) {
        throw 'Reel is already installed. Build a standalone update as described in README.md, then run its windows\Update-Reel.ps1.'
    }
    Write-Host 'Reel is already installed. Applying this update while preserving your data.'
    & (Join-Path $PSScriptRoot 'Update-Reel.ps1') -InstallDir $InstallDir -NoLaunch:$NoLaunch
    return
}
if ((Test-Path -LiteralPath $InstallDir) -and @(Get-ChildItem -LiteralPath $InstallDir -Force).Count) { throw 'Choose an empty folder. Reel will not overwrite unrelated files.' }
if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) { throw "Port $Port is already in use. Run this script with -Port and a free port." }
$manifest=Get-Content -LiteralPath (Join-Path $source 'runtime-manifest.json') -Raw | ConvertFrom-Json
$stage=Join-Path ([IO.Path]::GetTempPath()) ('Reel-Install-'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
    $ProgressPreference='SilentlyContinue'
    foreach ($dependency in @('python','ffmpeg')) {
        $entry=$manifest.$dependency
        $extension=if ($entry.PSObject.Properties['archive'] -and $entry.archive -eq '7z') { '.7z' } else { '.zip' }
        $archive=Join-Path $stage ($dependency+$extension)
        Write-Host "Downloading $dependency $($entry.version)..."
        Invoke-WebRequest -UseBasicParsing -Uri $entry.url -OutFile $archive -TimeoutSec 900
        if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $entry.sha256) { throw "$dependency checksum mismatch. The downloaded file will not be executed." }
        if ($extension -eq '.7z') {
            $unpacked=Join-Path $stage $dependency
            New-Item -ItemType Directory -Path $unpacked -Force | Out-Null
            & tar.exe -xf $archive -C $unpacked
            if ($LASTEXITCODE -ne 0) { throw 'FFmpeg archive extraction failed.' }
        } else { Expand-Archive -LiteralPath $archive -DestinationPath (Join-Path $stage $dependency) }
        Remove-Item -LiteralPath $archive
    }
    $app=Join-Path $stage 'app';New-Item -ItemType Directory -Path $app | Out-Null
    foreach ($module in @('server.py','artwork.py','network_policy.py','dvd.py','casting.py','tv_control.py','media_analysis.py','offline_media.py','playback_connect.py','household_health.py','library_doctor.py','qrcodegen.py','screen_pairing.py','video_encoder.py')) { Copy-Item -LiteralPath (Join-Path $source $module) -Destination $app }
    Copy-Item -LiteralPath (Join-Path $source 'web') -Destination $app -Recurse
    Copy-Item -LiteralPath (Join-Path $source 'windows') -Destination $app -Recurse
    Copy-Item -LiteralPath (Join-Path $source 'runtime-manifest.json') -Destination $app
    foreach ($file in @('README.md','THIRD-PARTY-NOTICES.md','LICENSE')) { Copy-Item -LiteralPath (Join-Path $source $file) -Destination $app }
    Move-Item -LiteralPath (Join-Path $stage 'python') -Destination $app
    New-Item -ItemType Directory -Path (Join-Path $app 'ffmpeg') | Out-Null
    foreach ($binary in @('ffmpeg.exe','ffprobe.exe')) {
        $matches=@(Get-ChildItem -LiteralPath (Join-Path $stage 'ffmpeg') -Filter $binary -File -Recurse)
        if ($matches.Count -ne 1) { throw 'Unexpected FFmpeg archive layout.' }
        Copy-Item -LiteralPath $matches[0].FullName -Destination (Join-Path $app 'ffmpeg')
    }
    $notices=Join-Path $app 'ffmpeg\upstream-notices';New-Item -ItemType Directory -Path $notices | Out-Null
    $ffRoot=@(Get-ChildItem -LiteralPath (Join-Path $stage 'ffmpeg') -Directory)[0].FullName
    Get-ChildItem -LiteralPath $ffRoot | Where-Object { $_.Name -ne 'bin' } | Copy-Item -Destination $notices -Recurse
    @{Version='2.8.2';Port=$Port;BindAddress='127.0.0.1';PeerMeshIps=@();AllowLan=$false} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $app 'reel-config.json') -Encoding UTF8
    New-Item -ItemType Directory -Path (Join-Path $app 'data') | Out-Null
    if (Test-Path -LiteralPath $InstallDir) { Remove-Item -LiteralPath $InstallDir } # Previously verified empty.
    $null=New-Item -ItemType Directory -Path (Split-Path $InstallDir -Parent) -Force
    Move-Item -LiteralPath $app -Destination $InstallDir
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl=[Security.AccessControl.DirectorySecurity]::new()
    $acl.SetOwner($sid);$acl.SetAccessRuleProtection($true,$false)
    foreach ($identity in @($sid,[Security.Principal.SecurityIdentifier]::new('S-1-5-18'),[Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))) {
        $rule=[Security.AccessControl.FileSystemAccessRule]::new($identity,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $InstallDir -AclObject $acl
    $shell=New-Object -ComObject WScript.Shell
    foreach ($entry in @(@('Reel Media','Start-Reel.ps1'),@('Reel - Enable mesh VPN','Enable-MeshVpn.ps1'),@('Reel - Diagnostics','Test-Reel.ps1'))) {
        $shortcut=$shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) ($entry[0]+'.lnk')))
        $shortcut.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
        $shortcut.Arguments='-NoProfile -ExecutionPolicy Bypass -NoExit -File "'+(Join-Path $InstallDir ('windows\'+$entry[1]))+'" -InstallDir "'+$InstallDir+'"'
        $shortcut.WorkingDirectory=$InstallDir;$shortcut.Save()
    }
    Write-Host "Installed in $InstallDir"
    Write-Host 'Reel starts on localhost. Create your account and add NAS folders in the browser.'
    Write-Host 'Use Enable-MeshVpn.ps1 only when you want to allow an additional device.'
} finally { if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Force -Recurse } }
if (-not $NoLaunch) { & (Join-Path $InstallDir 'windows\Start-Reel.ps1') -InstallDir $InstallDir }
