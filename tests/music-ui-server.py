"""Temporary loopback Reel instance for manual Music page review."""
import pathlib
import secrets
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, password_hash

ffmpeg, ffprobe = sys.argv[1:3]
with tempfile.TemporaryDirectory(prefix='music-ui-') as name:
    temporary = pathlib.Path(name).resolve()
    assert temporary.parent == pathlib.Path(tempfile.gettempdir()).resolve()
    folder = temporary / 'tracks'
    folder.mkdir()
    for number, note in enumerate((440, 554, 659), 1):
        subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency={note}:duration=8', '-metadata', f'title=Sample Track {number}', '-metadata', 'artist=Reel Test Artist', '-metadata', 'album=Evening Mix', '-metadata', f'track={number}', '-codec:a', 'libmp3lame', '-y', str(folder / f'Sample Track {number}.mp3')], check=True, timeout=30)
    password = secrets.token_urlsafe(24)
    app = Reel(temporary / 'data', ffmpeg, ffprobe)
    app.write('INSERT INTO users VALUES (?,?,?,1)', ('admin', 'music-test', password_hash(password)))
    app.add_library('Music test', str(folder), 'music')
    app.scan()
    while app.scan_state['running']:
        time.sleep(.05)
    server = Server(('127.0.0.1', 0), app)
    print(f'Music test server http://127.0.0.1:{server.server_port}  User music-test  Password {password}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        app.close()
