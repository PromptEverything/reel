"""Exercise Music scanning, upload authorization, and playback in isolated data."""
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, digest, password_hash


def wait_scan(app):
    for _ in range(200):
        if not app.scan_state['running']:
            return
        time.sleep(.05)
    raise AssertionError('scan did not finish')


def request(base, path, token, csrf=None, data=None, headers=None):
    supplied = {'Cookie': 'reel_session=' + token, **(headers or {})}
    if data is not None:
        supplied.update({'X-Reel-Request': '1', 'X-Reel-CSRF': csrf or '', 'Content-Type': 'audio/mpeg'})
    req = urllib.request.Request(base + path, data=data, headers=supplied, method='POST' if data is not None else 'GET')
    try:
        with urllib.request.urlopen(req, timeout=10) as result:
            body = result.read()
            return result.status, dict(result.headers), json.loads(body) if result.headers.get_content_type() == 'application/json' else body
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), json.loads(error.read())


def main(ffmpeg, ffprobe):
    with tempfile.TemporaryDirectory(prefix='music-integration-') as name:
        temporary = pathlib.Path(name).resolve()
        assert temporary.parent == pathlib.Path(tempfile.gettempdir()).resolve()
        folder = temporary / 'library'
        folder.mkdir()
        recording = folder / 'tune.mp3'
        subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2', '-metadata', 'title=Test Tune', '-metadata', 'artist=Test Artist', '-metadata', 'album=Test Album', '-metadata', 'track=2', '-codec:a', 'libmp3lame', '-y', str(recording)], check=True, timeout=30)
        app = Reel(temporary / 'data', ffmpeg, ffprobe)
        httpd = None
        try:
            app.add_library('Test music', str(folder), 'music')
            app.scan()
            wait_scan(app)
            admin_id = 'admin'
            viewer_id = 'viewer'
            app.write('INSERT INTO users VALUES (?,?,?,1)', (admin_id, 'Admin', password_hash('123456789012')))
            app.write('INSERT INTO users VALUES (?,?,?,0)', (viewer_id, 'Viewer', password_hash('123456789012')))
            token = 'test-admin-token'
            viewer = 'test-viewer-token'
            csrf = 'test-csrf-token'
            app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(token), admin_id, csrf, time.time() + 3600))
            app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(viewer), viewer_id, 'viewer-csrf', time.time() + 3600))
            httpd = Server(('127.0.0.1', 0), app)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f'http://127.0.0.1:{httpd.server_port}'
            status, _, listing = request(base, '/api/items?kind=music', token)
            assert status == 200 and listing['total'] == 1, listing
            track = listing['items'][0]
            assert (track['title'], track['artist'], track['album'], track['track']) == ('Test Tune', 'Test Artist', 'Test Album', 2), track
            assert track['kind'] == 'music' and track['mime'] == 'audio/mpeg', track
            session = app.session(token)
            job = app.start_job(app.item(track['id']), session, 0, 'auto', None)
            assert job['mode'] == 'Compatible · AAC audio', job
            playlist = app.jobs[job['id']]['folder'] / 'index.m3u8'
            for _ in range(100):
                if playlist.exists():
                    break
                time.sleep(.05)
            assert playlist.exists(), 'compatible audio playlist was not created'
            app.stop_job(job['id'])
            status, _, home = request(base, '/api/home', token)
            assert status == 200 and home['counts']['music'] == 1, home
            stream_status, stream_headers, payload = request(base, '/api/items/' + track['id'] + '/stream', token, headers={'Range': 'bytes=0-99'})
            assert stream_status == 206 and len(payload) == 100 and stream_headers['Content-Type'] == 'audio/mpeg'
            upload_path = '/api/admin/music/upload?name=' + urllib.parse.quote('Another Tune.mp3')
            audio = recording.read_bytes()
            assert request(base, upload_path, viewer, 'viewer-csrf', audio)[0] == 403
            assert request(base, upload_path, token, 'wrong-csrf', audio)[0] == 403
            assert request(base, upload_path, token, csrf, b'not audio')[0] == 422
            assert request(base, upload_path, token, csrf, audio)[0] == 201
            wait_scan(app)
            status, _, listing = request(base, '/api/items?kind=music', token)
            assert status == 200 and listing['total'] == 2, listing
            assert app.home({'user_id': admin_id})['counts']['music'] == 2
            print('Music integration passed: scan, tags, home, range playback, compatible conversion, protected upload, invalid file')
        finally:
            if httpd:
                httpd.shutdown()
                httpd.server_close()
            app.close()


if __name__ == '__main__':
    main(*sys.argv[1:3])
