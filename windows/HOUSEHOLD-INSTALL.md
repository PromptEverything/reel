# Windows maintenance

## Standalone installation

Use 64-bit Windows with PowerShell 5.1 and a `tar.exe` capable of extracting 7z archives. Run `windows/Install-Reel.ps1` from a trusted source copy. This downloads the Python and FFmpeg archives listed in `runtime-manifest.json` and verifies their hashes before extraction. Choose an empty local directory with `-InstallDir`. Use `-NoLaunch` to defer startup.

The standalone installer creates a per-user installation and shortcuts. Use the installed `windows/Start-Reel.ps1` and `windows/Stop-Reel.ps1` scripts with the same installation directory. The default is `ReelMediaStandalone` under local application data. Add remote peers only after initial setup. The mesh VPN scripts validate peer addresses, the running policy and the matching firewall rule.

## Advanced service integration

The maintenance worker is intended for an administrator-managed Windows deployment with a preconfigured `ReelMedia` service, its `ReelMediaService/service-settings.json` file under ProgramData, a managed TV companion task and scoped firewall rules. It changes services, scheduled tasks and inbound rules. The standalone installer does not register these services. Leave maintenance disabled for a normal local install.

Managed health and update checks require plain HTTP on loopback for both the server and the companion. The gateway must answer on `127.0.0.1` at the port used by its scheduled task. A gateway bound only to a LAN address or serving only HTTPS cannot satisfy these checks. Keep inbound firewall rules narrowly scoped for any additional interfaces.

The service must use the installation's own `python/python.exe` and `data/` folder. The companion task must launch the matching gateway, and the server policy must already allow private LAN access. Phone enrollment uses a separate private-network listener on port 8101. A TV address change is eligible for automatic tracking only after the administrator confirms its hardware address and the worker verifies it on the configured interface. Protect the installation, update directory and backups with restrictive permissions.

To prepare an update for this integration, run the following from a clean, trusted checkout on Windows. Use the version declared in `server.py`.

```powershell
python windows/build-subtitle-ocr.py
python windows/household_updates.py pack . tv-companion windows/Reel.release.zip 2.8.2
```

Keep the root `LICENSE` file one directory above the installer. The kit also requires the exact embedded Python archive specified in `runtime-manifest.json` beside `Install-Household.cmd`. Review the installer and its elevated tasks first. The worker accepts newer versions, stages a rehearsal on loopback and waits for playback to become idle. An internal checksum can detect a damaged file. It cannot establish who built an update. Restrict the inbox to a trusted operator and verify the source independently.
