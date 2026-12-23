# Working on Reel

Reel serves local media through a Python HTTP server, a browser UI, a restricted TV gateway and native clients. Each client relies on the same session, catalogue, casting and playback contracts.

- Keep fresh installs on loopback. Preserve exact peer checks, request and origin guards, administrator checks, pairing approval, file containment, media protocol restrictions and release integrity checks.
- Use synthetic media and disposable data directories for tests. Use loopback ports and simulated TVs. Keep actual devices, service registrations, firewall rules and personal media out of automated checks.
- Keep runtime data, screenshots, hostnames, signing files, tokens, media and build outputs out of commits. Do not embed a server address in a distributable client.
- Keep third-party headers and notices with vendored components. Verify both compressed HLS copies against the same upstream source when updating them.
- Keep release file lists in `windows/Validate-Update.py` and `windows/household_updates.py` in sync with distributed assets. Keep the MIT license copies for Roku and the TV companion identical to the root license.
- Run the relevant checks in README.md. Keep API paths in sync with the gateway allowlist and update Android and Roku clients when contracts change.
- Treat Windows installation, ADB pairing and scheduled maintenance as explicit operator actions. They are unnecessary for development.
