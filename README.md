# Reel

**Quick start** · Extract the source ZIP and open [QUICKSTART.html](QUICKSTART.html) in your browser.

Reel is a local media server for movies, television, music and audiobooks. Browse and stream in a browser, resume on another screen, or download a copy to the Android app. The server keeps the catalogue, accounts, viewing progress and artwork on your computer.

## Try it with one clip

You need Python 3.11 or later and FFmpeg, which includes FFprobe. Use a short video you made yourself for the first try. Reel was tested this way on Windows 11 and Linux. It should also work on a Mac, but that is untested.

1. **Install the two tools.** On Windows, open Terminal and run the commands below. Then close Terminal so that it finds them next time.

   ```powershell
   winget install --id Python.Python.3.13 -e
   winget install --id Gyan.FFmpeg -e
   ```

   On Debian or Ubuntu, run `sudo apt install python3 ffmpeg`. On a Mac with Homebrew, run `brew install python ffmpeg`.
2. **Get Reel.** On its GitHub page, choose **Code → Download ZIP** and extract it. Open the extracted folder that contains `server.py`. On Windows 11, right-click an empty area there and choose **Open in Terminal**.
3. **Start it.** Keep this window open while you use Reel.

   ```sh
   python server.py --open
   ```

   Use `python3` instead of `python` on Linux and Mac.
4. **Create your account.** Your browser opens a setup page. Choose a name and a password of at least 12 characters. Both stay on your computer.
5. **Add your clip.** Put it in a new folder, such as `C:\ReelTest\Movies`, and name it like `Paper Boats (2024).mp4`. In Reel, choose **Add a library**, enter a name and the full folder path, then choose **Add library and scan**.
6. **Play it.** Stop partway through and close the player. Open **Details** for the clip. The button now says **Resume**.

Press Ctrl+C in the Terminal window to stop Reel. Run the same command to start it again. If Reel says the port is in use, another program or copy of Reel is running. Stop it or add `--port 8100`.

**Remove it.** Stop Reel and delete its folder. Your account, settings and viewing history are in the `data` and `backups` folders inside it. Reel reads your media where it is and does not move it.

## Server options

Reel listens at http://127.0.0.1:8097/ by default. The first run prints a private setup link and opens it when you pass `--open`. Use it on the server computer to create an administrator. Keep the link private. In **Server → Media libraries**, add an absolute path to a media folder and start a scan. A TV episode can be named `Kite Club/Season 1/Kite Club S01E02.mp4`.

Use `--data` to select a private writable directory and `--ffmpeg` and `--ffprobe` to specify executable paths. Keep media separate from server data. The default `data/` directory and its sibling `backups/` may contain account data, keys, local network details, media excerpts and tokens. Restrict access and keep private backups before upgrading. Stop the server with Ctrl+C.

## Playback and artwork

- Browser-compatible files can play directly. Conversion requires an FFmpeg build with suitable decoders, H.264, AAC and HLS support. DVD folders and images need the `dvdvideo` demuxer in both tools.
- Use `Movie Name (Year)-poster.jpg` next to a movie or `poster.png` inside a series directory. Local art works offline. Optional TMDB lookup sends title and year searches and image requests to TMDB. Supply your own read access token in **Server → Movie & TV posters** after reviewing [the attribution notes](THIRD-PARTY-NOTICES.md).
- Optional analysis can use Chromaprint, Tesseract and a local Whisper model under `data/analysis/ggml-base.bin`. Supply these separately. The Windows subtitle helper can be built with `python windows/build-subtitle-ocr.py`.
- Viewer accounts can browse the shared libraries. Section labels organize content. They do not restrict access to particular titles.

## Connect another screen

The [TV companion](tv-companion/README.md) runs on loopback port 8098 by default. It forwards a limited set of requests to the server and serves the TV interface. [Google TV](googletv/README.md) and [Roku](roku/README.md) use this gateway. The Android phone app connects directly to the media server.

Choose one gateway per installation. The standalone Reel TV gateway uses the same default port. Use the bundled companion for managed Windows updates. On a shared display, use a separate browser profile signed in as a viewer. A browser can send the same session cookie to both ports on the same host.

For remote access, choose a trusted private network and restrict inbound firewall rules to the intended client addresses and ports. Avoid public port forwarding. Plain HTTP can expose session data. Use `--tls-cert` and `--tls-key` together with your own trusted certificate and matching private key on each listener where needed.

The server requires an explicit `--host 0.0.0.0` and at least one `--allow-peer` with an exact mesh VPN IPv4 address for network access. Repeat that flag for each peer. `--allow-lan` additionally accepts all three RFC 1918 ranges at the application layer. Use narrowly scoped firewall rules before enabling it. Inspect a planned configuration with `--check-config`.

## Build the Android apps

Install JDK 17, Android SDK Platform 35 and Build Tools 35.0.0. Set `JAVA_HOME` and `ANDROID_HOME`. Set `REEL_SIGNING_DIR` to a dedicated private directory outside this checkout. The first build creates a signing key and a password file there. Keep both secure for future updates. Leave `REEL_DEFAULT_SERVER` unset for a portable build.

```sh
python android/build.py
python googletv/build.py
```

The phone APK is written under `android/` and the TV APK under `dist/`. Set `REEL_APK_OUT` to override the output file for one build. The phone remote can discover local Roku and LG devices and requests approval where supported. Use it only on a trusted LAN. LG control requests permission with an unsigned registration. Firmware requiring a vendor signature may decline it. Some TV control protocols use unencrypted connections or self-signed certificates.

## Windows

The optional `windows/Install-Reel.ps1` installer downloads the runtimes in `runtime-manifest.json`, checks their SHA-256 digests and creates a per-user installation. Review downloads and paths before running it. [Windows maintenance](windows/HOUSEHOLD-INSTALL.md) and [phone enrollment](home-phone/README.md) require additional service and network configuration.

To prepare a standalone update from a clean checkout, run the following on Windows with .NET Framework 4 and Windows metadata installed.

```powershell
python windows/build-subtitle-ocr.py
python windows/Validate-Update.py --build dist/update
```

Use a new destination each time. Review the source before running `dist\update\windows\Update-Reel.ps1` outside the installed folder. If the installation uses a custom path, pass it with `-InstallDir`. The manifest detects missing or modified files. It does not authenticate the source.

## Development

Run checks from the repository root. These examples create disposable test data.

```sh
python tests/library-rules.py
python tests/http-caching.py
python tests/request-guards.py
python tests/port-in-use.py
python tests/household-network.py
python tests/household-quality.py
python tests/household-updates.py
python tests/tv-subsections.py --api-only
python tests/phone-remote.py
node --test tests/cast-receiver.test.cjs
```

The remote test requires `JAVA_HOME`. Additional UI checks use Node.js and LinkeDOM via `npm ci` followed by `npm test`, `npm run test:catalog` and `npm run test:cast`. Browser checks require a separate Playwright installation. `npm audit` can list issues in packages that LinkeDOM uses. Only these tests load LinkeDOM. The server and apps do not include it. See [third-party notices](THIRD-PARTY-NOTICES.md) for dependency sources and licenses.

## Credits

Reel is a [Prompt Everything](https://github.com/PromptEverything) project. Prompt Everything decides how it should work, tests it and keeps asking for changes. Codex and Claude contribute code.

## License

Reel’s original code and icons are covered by the [MIT license](LICENSE). Bundled libraries retain their [own licenses](THIRD-PARTY-NOTICES.md).
