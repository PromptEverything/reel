# Reel TV companion

The companion serves the browser-based TV client and forwards an allowlist of media requests to one Reel server. Create your account on the main server first. From the repository root, start the gateway with Python 3.11 or later.

```sh
python tv-companion/gateway.py
```

The default page is http://127.0.0.1:8098/tv/ and the upstream is http://127.0.0.1:8097/. Open this page locally to check sign-in and playback.

On a trusted LAN, set `--host` to the gateway computer's private interface and repeat `--allow-peer` with the exact private IPv4 address of each TV. Match those addresses in your host firewall. The gateway accepts a CIDR as well, which grants access to every address in the range. No port forwarding is needed. Keep administrative access on the main server.

Set `--port` if needed. Set `--upstream` to your server origin without a path or credentials. For HTTPS provide both `--tls-cert` and `--tls-key` and use a certificate trusted by the client. With plain HTTP, usernames, media and sessions are visible to observers on the network. `--diagnostics` records client addresses, decisions and status codes. Treat its output as private.

Use the configured gateway address on [Google TV](../googletv/README.md) or [Roku](../roku/README.md). Sign in on the TV or use pairing when the approving browser can reach the main server. Casting requires the receiver to be registered and available. Some TV models require an additional on-screen prompt. A webOS launcher, if installed, must use the app ID `com.reelmedia.tv` for remote launch.
