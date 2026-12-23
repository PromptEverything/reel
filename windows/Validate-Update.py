"""Create or validate a standalone update before anything in an installation changes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil


# Only release files belong in the package. Local configuration and runtime
# output may exist next to the source, even in a developer checkout.
MODULES = """
server.py artwork.py network_policy.py dvd.py casting.py tv_control.py media_analysis.py
offline_media.py playback_connect.py household_health.py library_doctor.py qrcodegen.py
screen_pairing.py video_encoder.py
""".split()

WEB = """
app.js artwork-ui.js book-player.js cast.css cast.js connect-client.js continuous.js
experience.css experience.js home.css home.js horizon.svg household.js icon.svg index.html
library-tools.css library-tools.js media-markers.js player-fullscreen.css
player-fullscreen.js style.css subsections.css subsections.js update-client.js
vendor/Apache-2.0.LICENSE vendor/hls.LICENSE vendor/hls.dependencies.LICENSE
vendor/hls.min.js.gz
""".split()

WINDOWS = """
Common.ps1 Disable-MeshVpn.ps1 Enable-MeshVpn.ps1 HOUSEHOLD-INSTALL.md Install-Household.cmd
Install-Reel.ps1 Network.ps1 ReelSubtitleOcr.cs ReelSubtitleOcr.exe Set-Autostart.ps1
Set-Firewall.ps1 Start-Reel.ps1 Stop-Reel.ps1 Test-Reel.ps1 Update-Reel.ps1
Validate-Update.py build-subtitle-ocr.py household_updates.py household_windows.py
""".split()

REQUIRED = (set(MODULES) | {'LICENSE', 'THIRD-PARTY-NOTICES.md', 'README.md'}
            | {'web/' + name for name in WEB} | {'windows/' + name for name in WINDOWS})
MANIFEST = 'update-manifest.json'


def member(root, name):
    path = root / name
    if not path.is_file() or path.resolve(strict=True) != path:
        raise SystemExit('Missing or linked update file: ' + name)
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(source, destination):
    files = {name: member(source, name) for name in sorted(REQUIRED)}
    destination.mkdir(parents=True, exist_ok=False)
    entries = []
    for name, src in files.items():
        dest = destination / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        entries.append({'path': name, 'sha256': digest(dest)})
    (destination / MANIFEST).write_text(json.dumps({'files': entries}, indent=2), encoding='utf-8')


def verify(root):
    manifest = json.loads(member(root, MANIFEST).read_text(encoding='utf-8'))
    seen = set()
    for entry in manifest['files']:
        name = entry['path']
        if name not in REQUIRED or name in seen:
            raise SystemExit('Invalid or duplicate update package path.')
        if digest(member(root, name)) != entry['sha256']:
            raise SystemExit('Update integrity check failed: ' + name)
        seen.add(name)
    if seen != REQUIRED:
        raise SystemExit('The update package is incomplete.')
    # The Windows updater copies whole directories. Reject extra members.
    for path in root.rglob('*'):
        if path.resolve(strict=True) != path:
            raise SystemExit('Linked paths are not allowed in an update.')
        if not path.is_dir() and path.relative_to(root).as_posix() not in seen | {MANIFEST}:
            raise SystemExit('Unlisted update file: ' + path.name)
    for name in seen:
        if name.endswith('.py'):
            path = root / name
            compile(path.read_bytes(), str(path), 'exec')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', action='store_true', help='create a new update directory from this source tree')
    parser.add_argument('directory', type=Path)
    options = parser.parse_args()
    root = options.directory.resolve()
    if options.build:
        build(Path(__file__).resolve().parents[1], root)
    verify(root)
    print('Update files verified.')
