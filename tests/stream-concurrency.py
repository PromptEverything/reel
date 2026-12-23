"""Any number of devices can play compatible (converted) streams at the same time.

Six signed-in devices across two accounts start a conversion through the HTTP API at
once; each must be accepted and deliver segments. A device that starts again replaces
its own conversion instead of adding one.

Uses real FFmpeg on a generated clip in a temporary folder.
Usage: python tests/stream-concurrency.py --ffmpeg PATH --ffprobe PATH
No installed databases, accounts, media files or services are used.
"""
import argparse
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, digest, newest_segment, password_hash

DEVICES = 6


def wait_for(condition, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(.1)
    return condition()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--ffprobe', required=True)
    args = parser.parse_args()
    checks = 0

    def check(ok, label):
        nonlocal checks
        assert ok, label
        checks += 1
        print('PASS', label, flush=True)

    with tempfile.TemporaryDirectory(prefix='stream-concurrency-') as name:
        folder = pathlib.Path(name).resolve()
        media = folder / 'media'
        media.mkdir()
        clip = media / 'Concurrency Test (2024).mp4'
        subprocess.run([args.ffmpeg, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=25:d=60',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=60', '-c:v', 'libx264', '-preset', 'ultrafast',
                        '-pix_fmt', 'yuv420p', '-g', '50', '-c:a', 'aac', str(clip)], check=True, timeout=120, creationflags=0x08000000 if sys.platform=="win32" else 0)
        app = Reel(folder / 'data', args.ffmpeg, args.ffprobe)
        httpd = None
        try:
            app._artwork = lambda *args: None
            app.add_library('Concurrency movies', str(media), 'movies')
            app.scan()
            check(wait_for(lambda: not app.scan_state['running'], 30) and not app.scan_state['errors'], 'test clip scanned')
            item_id = app.one('SELECT id FROM items')['id']
            for user in ('parent', 'kid'):
                app.write('INSERT INTO users VALUES (?,?,?,0)', (user, user.title(), password_hash('Test password 123!')))
            devices = []
            for number in range(DEVICES):
                token, csrf = 'device-%d' % number, 'csrf-%d' % number
                app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(token), 'parent' if number % 2 else 'kid', csrf, time.time() + 3600))
                devices.append((token, csrf))

            httpd = Server(('127.0.0.1', 0), app)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = 'http://127.0.0.1:%d' % httpd.server_port

            def call(path, token, csrf=None, body=None):
                headers = {'Cookie': 'reel_session=' + token}
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    headers.update({'Content-Type': 'application/json', 'X-Reel-Request': '1', 'X-Reel-CSRF': csrf})
                request = urllib.request.Request(base + path, data=data, headers=headers, method='POST' if data else 'GET')
                try:
                    with urllib.request.urlopen(request, timeout=30) as response:
                        return response.status, response.read()
                except urllib.error.HTTPError as error:
                    return error.code, error.read()

            results = [None] * DEVICES

            def play(number):
                token, csrf = devices[number]
                results[number] = call('/api/items/%s/play' % item_id, token, csrf, {'position': 0, 'quality': '480'})

            threads = [threading.Thread(target=play, args=(number,)) for number in range(DEVICES)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            statuses = [result[0] for result in results]
            check(statuses == [201] * DEVICES, '%d devices starting at once are all accepted (%s)' % (DEVICES, statuses))
            check(len(app.jobs) == DEVICES, 'each device has its own conversion')
            started = [json.loads(result[1]) for result in results]
            check(wait_for(lambda: all(newest_segment(job['folder']) >= 0 for job in app.jobs.values()), 60),
                  'every conversion produces segments')
            for number, stream in enumerate(started):
                status, playlist = call(stream['url'], devices[number][0])
                check(status == 200 and b'000000.ts' in playlist, 'device %d reads its playlist' % number)
                status, segment = call(stream['url'].replace('index.m3u8', '000000.ts'), devices[number][0])
                check(status == 200 and len(segment) > 1000, 'device %d receives video' % number)

            token, csrf = devices[0]
            status, body = call('/api/items/%s/play' % item_id, token, csrf, {'position': 20, 'quality': '480'})
            check(status == 201 and len(app.jobs) == DEVICES and started[0]['id'] not in app.jobs,
                  'a device that starts again replaces its own conversion')
        finally:
            if httpd:
                httpd.shutdown()
                httpd.server_close()
            app.close()
    print(f'{checks} stream concurrency checks passed', flush=True)


if __name__ == '__main__':
    main()
