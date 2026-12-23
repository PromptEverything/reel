# Reel for Roku

A SceneGraph channel for the [TV companion](../tv-companion/README.md). It supports browsing, search, subtitles, playback controls and casting. Create a Reel account first, configure the gateway to allow your device and use an address reachable from the TV.

## Build and test

Use Node.js and pnpm. Run these commands from the repository root.

```sh
pnpm --dir roku/tools install --frozen-lockfile
npm run check:roku
npm run test:roku
npm run build:roku
```

The package is written to `dist/reel-roku.zip`. Use the developer installer on a Roku device you control. Sideloading can replace the current development channel. Keep device credentials out of the project.

Enter the full companion origin, including the port when needed. Prefer HTTPS with a trusted certificate. Use the arrows and OK to navigate, Back to leave a view and Play to resume. If a device changes address, update the gateway's allowlist and the host firewall. Some devices limit remote launch in their external control settings.
