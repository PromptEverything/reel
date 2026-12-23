# Windows phone access

`Allow-Home-Phone.ps1` is an optional administration tool for a Windows installation with an existing `ReelMedia` service and its service settings. A standalone Python server does not use it.

The helper verifies the phone address against the active private network, checks Reel's network policy and scopes a Windows firewall rule to the server executable, port and approved phones. A saved mesh VPN peer is required by the server policy. LAN access also depends on maintaining a restrictive firewall.

From an elevated PowerShell window, pass the phone's current Wi-Fi address with `-PhoneIp`. The script previews the change by default. Review the proposal before supplying `-Apply`. `-Replace` accepts the old address and `-Remove` removes a phone. The interactive launcher asks before applying.

The first addition or last removal can restart the service. Keep the generated result file and backups private. Recheck rules whenever clients move to new addresses.
