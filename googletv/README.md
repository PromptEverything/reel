# Reel for Google TV

This Android TV app loads the [TV companion](../tv-companion/README.md) in a full-screen WebView. Start the media server and gateway, create an account and allow your TV's address before connecting.

Follow the [Android build instructions](../README.md#build-the-android-apps) and run `python googletv/build.py`. The application ID is `com.reelmedia.reel.tv`. Use a test device you control. The app starts with an empty server address.

For wireless development installation, enable Wireless debugging and open **Pair device with pairing code** on the TV. Run `Pair-GoogleTV.ps1` from this folder, enter the pairing endpoint displayed on that TV and supply the one-time code to adb. Use `adb connect` with the connection endpoint on the main debugging page. Install the APK with `adb -s` and the connected device's identifier followed by `install -r` and the APK path. Disconnect adb and disable debugging afterward.

Enter the companion's origin. HTTP accepts private IPv4 addresses and defaults to port 8098. HTTPS requires a trusted certificate and defaults to port 443. For a different port include it explicitly. Back returns to the address screen from sign-in. TV control pairing is separate from adb pairing.
