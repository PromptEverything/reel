"""Paused viewers do not keep FFmpeg converting, and compatible streams start quickly.

Uses real FFmpeg on a generated two-minute clip in a temporary folder.
Usage: python tests/stream-throttle.py --ffmpeg PATH --ffprobe PATH
No installed databases, accounts, media files or services are used.
"""
import argparse
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
from server import Reel, Server, digest, newest_segment, password_hash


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

    with tempfile.TemporaryDirectory(prefix='stream-throttle-') as name:
        folder = pathlib.Path(name).resolve()
        media = folder / 'media'
        media.mkdir()
        clip = media / 'Throttle Test (2024).mp4'
        subprocess.run([args.ffmpeg, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=640x360:r=25:d=120',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:duration=120', '-c:v', 'libx264', '-preset', 'ultrafast',
                        '-pix_fmt', 'yuv420p', '-g', '50', '-c:a', 'aac', str(clip)], check=True, timeout=120, creationflags=0x08000000 if sys.platform=='win32' else 0)
        app = Reel(folder / 'data', args.ffmpeg, args.ffprobe)
        httpd = None
        try:
            app._artwork = lambda *args: None
            app.add_library('Throttle movies', str(media), 'movies')
            app.scan()
            check(wait_for(lambda: not app.scan_state['running'], 30) and not app.scan_state['errors'], 'test clip scanned')
            item = app.item(app.one('SELECT id FROM items')['id'])
            app.write('INSERT INTO users VALUES (?,?,?,1)', ('viewer', 'Viewer', password_hash('Test password 123!')))
            app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('throttle-test'), 'viewer', 'csrf', time.time() + 3600))
            user = app.session('throttle-test')

            def first_segment_seconds(burst):
                server.HLS_START_BURST = burst
                started = time.monotonic()
                job = app.start_job(item, user, 30, '480', None)
                folder = app.jobs[job['id']]['folder']
                ready = wait_for(lambda: newest_segment(folder) >= 0, 20)
                elapsed = time.monotonic() - started
                app.stop_job(job['id'])
                return ready, elapsed
            ready_paced, paced = first_segment_seconds(0)
            ready_burst, burst = first_segment_seconds(10)
            print(f'First 4-second segment: {paced:.1f}s paced, {burst:.1f}s with a 10s start burst', flush=True)
            check(ready_paced and ready_burst, 'compatible streams produce a first segment')
            check(burst < paced, 'the start burst delivers the first segment sooner')

            server.HLS_SUSPEND_LEAD, server.HLS_RESUME_LEAD = 3, 1
            created = app.start_job(item, user, 0, '480', None)
            key = created['id']
            job = app.jobs[key]
            app.segment_requested(job, 0)  # The player fetched its first segment, then paused.
            check(wait_for(lambda: newest_segment(job['folder']) >= 3, 30), 'conversion runs ahead of a paused player')
            app.throttle_jobs()
            check(job['suspended'] and job['process'].poll() is None, 'a conversion far ahead of the player is paused, not ended')
            held = newest_segment(job['folder'])
            time.sleep(6)
            check(newest_segment(job['folder']) == held, 'no segments are produced while paused')
            app.throttle_jobs()
            check(job['suspended'], 'a paused conversion stays paused')

            httpd = Server(('127.0.0.1', 0), app)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            request = urllib.request.Request(f'http://127.0.0.1:{httpd.server_port}/api/hls/{key}/{held:06}.ts', headers={'Cookie': 'reel_session=throttle-test'})
            with urllib.request.urlopen(request, timeout=20) as response:
                check(response.status == 200 and len(response.read()) > 1000, 'the player keeps fetching held segments')
            check(not job['suspended'] and job['requested'] == held, 'fetching near the newest segment continues the conversion')
            check(wait_for(lambda: newest_segment(job['folder']) > held, 15), 'segments are produced again after continuing')

            check(wait_for(lambda: newest_segment(job['folder']) >= held + 3, 30), 'the continued conversion runs ahead again')
            app.throttle_jobs()
            check(job['suspended'], 'paused again')
            process = job['process']
            app.stop_job(key)
            check(process.poll() is not None and key not in app.jobs and not job['folder'].exists(), 'a paused conversion can still be stopped and cleaned up')
        finally:
            if httpd:
                httpd.shutdown()
                httpd.server_close()
            app.close()
    print(f'{checks} stream throttle checks passed', flush=True)


if __name__ == '__main__':
    main()
