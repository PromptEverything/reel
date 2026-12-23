"""Roku's HTTP contract against a disposable server and the unchanged TV gateway.

Usage: python tests/roku-api-integration.py --ffmpeg PATH --ffprobe PATH --gateway PATH
No installed databases, accounts, media files, services or TV settings are changed.
"""
import argparse
import importlib.util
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
from server import Reel, Server, digest, password_hash


def main():
    parser = argparse.ArgumentParser()
    for name in ('ffmpeg', 'ffprobe', 'gateway'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location('reel_tv_gateway', args.gateway)
    gateway = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gateway)
    checks = 0

    def check(ok, label):
        nonlocal checks
        assert ok, label
        checks += 1
        print('PASS', label, flush=True)

    with tempfile.TemporaryDirectory(prefix='roku-api-') as name:
        folder = pathlib.Path(name).resolve()
        assert folder.parent == pathlib.Path(tempfile.gettempdir()).resolve()
        media = folder / 'media'
        media.mkdir()
        for i in range(123):
            (media / f'Movie {i:03}.mp4').write_bytes(b'fixture')
        real = media / 'Movie 060.mp4'
        subprocess.run([args.ffmpeg, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=blue:s=1280x720:r=5:d=12',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=12', '-f', 'lavfi', '-i', 'sine=frequency=880:duration=12',
                        '-map', '0:v', '-map', '1:a', '-map', '2:a', '-c:v', 'libx264', '-preset', 'ultrafast',
                        '-pix_fmt', 'yuv420p', '-g', '20', '-c:a', 'aac', '-metadata:s:a:0', 'language=eng',
                        '-metadata:s:a:1', 'language=spa', str(real)], check=True, timeout=30, creationflags=0x08000000 if sys.platform=="win32" else 0)
        real.with_suffix('.en.srt').write_text('1\n00:00:02,000 --> 00:00:05,000\nCaption two seconds in\n', encoding='utf-8')
        app = Reel(folder / 'data', args.ffmpeg, args.ffprobe)
        upstream = companion = None
        try:
            probe = app.probe(real)
            app.probe = lambda path: probe
            app._artwork = lambda *args: None
            app.add_library('Roku test movies', str(media), 'movies')
            app.scan()
            deadline = time.monotonic() + 20
            while app.scan_state['running'] and time.monotonic() < deadline:
                time.sleep(.05)
            assert not app.scan_state['running'] and not app.scan_state['errors'], app.scan_state
            app.write('INSERT INTO users VALUES (?,?,?,1)', ('test', 'Roku test', password_hash('Test password 123!')))
            app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('roku-test'), 'test', 'test-csrf', time.time() + 3600))
            upstream = Server(('127.0.0.1', 0), app)
            threading.Thread(target=upstream.serve_forever, daemon=True).start()
            companion = gateway.TVServer(('127.0.0.1', 0), f'http://127.0.0.1:{upstream.server_port}')
            threading.Thread(target=companion.serve_forever, daemon=True).start()
            base = f'http://127.0.0.1:{companion.server_port}'

            def request(path, data=None, method=None, token='roku-test'):
                headers = {'Cookie': 'reel_session=' + token}
                if data is not None:
                    headers.update({'X-Reel-Request': '1', 'X-Reel-CSRF': 'test-csrf', 'Content-Type': 'application/json'})
                req = urllib.request.Request(base + path, headers=headers, data=None if data is None else json.dumps(data).encode(), method=method)
                try:
                    with urllib.request.urlopen(req, timeout=30) as response:
                        body = response.read()
                        return response.status, json.loads(body) if response.headers.get_content_type() == 'application/json' else body
                except urllib.error.HTTPError as error:
                    return error.code, error.read()

            pages = [request(f'/api/items?kind=movies&limit=50&offset={i}')[1] for i in (0, 50, 100)]
            ids = [item['id'] for page in pages for item in page['items']]
            check([len(page['items']) for page in pages] == [50, 50, 23], 'Gateway returns complete 50/50/23 pages')
            check(len(set(ids)) == 123 and all(page['total'] == 123 for page in pages), '123 catalog titles without omissions or duplicates')
            item = request('/api/items?kind=movies&search=Movie%20060')[1]['items'][0]
            status, detail = request('/api/items/' + item['id'])
            check(status == 200 and [t['index'] for t in detail['audioTracks']] == [1, 2], 'Full details expose both audio stream indexes')
            check('eng' in detail['audioTracks'][0]['label'] and 'spa' in detail['audioTracks'][1]['label'], 'Language metadata reaches Roku through gateway')
            caption_path = '/api/items/' + item['id'] + '/subtitles/' + detail['subtitles'][0]['id']
            status, vtt = request(caption_path)
            check(status == 200 and b'WEBVTT' in vtt and b'00:00:02.000 --> 00:00:05.000' in vtt, 'Authenticated SRT conversion retains absolute caption times')
            check(request(caption_path, token='wrong')[0] == 401, 'Captions remain protected by session authentication')
            for quality, maximum in [('auto', 720), ('1080', 720), ('720', 720), ('480', 480)]:
                status, job = request('/api/items/' + item['id'] + '/play', {'position': 2, 'quality': quality, 'audio': 2})
                assert status == 201, job
                command = app.jobs[job['id']]['process'].args
                check(job['offset'] == 2 and '0:2' in command and '0:1' not in command, quality + ' starts at requested time with selected language')
                status, manifest = request(job['url'])
                assert status == 200 and b'#EXTM3U' in manifest, manifest
                segment = next(line for line in manifest.decode().splitlines() if line and not line.startswith('#'))
                status, payload = request(job['url'].rsplit('/', 1)[0] + '/' + segment)
                assert status == 200, status
                output = folder / (quality + '.ts')
                output.write_bytes(payload)
                info = json.loads(subprocess.check_output([args.ffprobe, '-v', 'error', '-show_streams', '-of', 'json', str(output)], timeout=15, creationflags=0x08000000 if sys.platform=="win32" else 0))
                video = next(s for s in info['streams'] if s['codec_type'] == 'video')
                audio = next(s for s in info['streams'] if s['codec_type'] == 'audio')
                check(video['codec_name'] == 'h264' and video['height'] <= maximum and audio['codec_name'] == 'aac', quality + ' delivers playable H.264/AAC at the requested maximum height')
                check(request('/api/hls/' + job['id'], {}, 'DELETE')[0] == 200, quality + ' job cleanup succeeds')
            print(f'{checks} Roku API integration checks passed', flush=True)
        finally:
            for httpd in (companion, upstream):
                if httpd:
                    httpd.shutdown()
                    httpd.server_close()
            app.close()


if __name__ == '__main__':
    main()
