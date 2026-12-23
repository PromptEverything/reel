# Third-party components

The [MIT license](LICENSE) covers the original Reel source. Third-party libraries and media retain their respective licenses.

## HLS playback

The server and TV companion both bundle [hls.js 1.7.2](https://github.com/video-dev/hls.js/tree/v1.7.2) in `web/vendor/hls.min.js.gz`. The compressed file contains the upstream minified player. Its uncompressed SHA-256 is `afcde07437ec84b072fe8782e772ceb5046eac751b2719f73ae0d83d763bc3f5`. Storage compression used Zopfli 0.2.3.post1 with 30 iterations.

See the [upstream copyright notices](web/vendor/hls.LICENSE), [Apache License 2.0](web/vendor/Apache-2.0.LICENSE) and [embedded dependency notices](web/vendor/hls.dependencies.LICENSE). The [TV companion](tv-companion/THIRD-PARTY-NOTICES.md) includes the same notices alongside its own player.

## QR generation

[qrcodegen.py](qrcodegen.py) includes [Project Nayuki’s Python QR Code generator 1.8.0](https://www.nayuki.io/page/qr-code-generator-library), including its original copyright and MIT license.

## Windows runtimes

The Windows installer downloads these dependencies separately and verifies the SHA-256 values in [runtime-manifest.json](runtime-manifest.json).

- [Python 3.13.15 embedded runtime](https://www.python.org/downloads/release/python-31315/) includes the Python Software Foundation license and third-party notices in the extracted runtime.
- [Gyan’s full FFmpeg and FFprobe 9.0.2 build](https://github.com/GyanD/codexffmpeg/releases/tag/9.0.2) is distributed under GPLv3. Reel invokes the executables as separate processes. See [build information](https://www.gyan.dev/ffmpeg/builds/), [FFmpeg license information](https://ffmpeg.org/legal.html) and [FFmpeg source](https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz). DVD support uses [libdvdnav](https://code.videolan.org/videolan/libdvdnav) and [libdvdread](https://code.videolan.org/videolan/libdvdread) inside FFmpeg. The installer retains upstream notices under `ffmpeg/upstream-notices/`. This source tree also contains [reference notices](ffmpeg/dvd-upstream-notices/).

## Optional TMDB artwork

This product uses the TMDB API but is not endorsed or certified by TMDB. Lookup is opt-in. No artwork, API credential or TMDB logo is supplied. Before enabling lookup, review [TMDB’s terms and attribution requirements](https://developer.themoviedb.org/docs/faq) and [image documentation](https://developer.themoviedb.org/docs/image-basics). Place the [approved logo](https://files.readme.io/29c6fee-blue_short.svg) at `web/vendor/tmdb-logo.svg` on your server for display in the artwork credits. Keep the logo local and restore it after replacing the web directory during an update. Artwork remains the property of its respective rights holders.

## Development tools

The mobile and Google TV apps build with JDK 17 and the Android SDK. Android provides System WebView. These platforms are separate installations.

[LinkeDOM 0.18.12](https://github.com/WebReflection/linkedom) is an ISC-licensed test dependency. See [package-lock.json](package-lock.json) for the dependency tree. The Roku build uses [BrighterScript](https://github.com/rokucommunity/brighterscript) and the dependencies listed in [roku/tools/package.json](roku/tools/package.json).
