"""Phone -> core broker -> staged TV companion -> real HLS, with synthetic media only.

Run with --node, --playwright (package path), and --browser (Edge/Chromium path)
when those executables/packages are not on PATH. All servers bind loopback on
ephemeral ports and store test data in a temporary directory.
"""
import argparse
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Artwork, Reel, Server, password_hash


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', default=shutil.which('node'))
    parser.add_argument('--playwright', default='playwright')
    parser.add_argument('--browser', default='')
    suffix = '.exe' if os.name == 'nt' else ''
    parser.add_argument('--ffmpeg', default=str(ROOT / 'ffmpeg' / ('ffmpeg' + suffix)))
    parser.add_argument('--ffprobe', default=str(ROOT / 'ffmpeg' / ('ffprobe' + suffix)))
    args = parser.parse_args()
    if not args.node:
        parser.error('Supply --node or add Node.js to PATH.')
    creation = {'creationflags': 0x08000000} if os.name == 'nt' else {}
    with tempfile.TemporaryDirectory(prefix='casting-e2e-') as name:
        folder = pathlib.Path(name).resolve()
        assert folder.parent == pathlib.Path(tempfile.gettempdir()).resolve()
        movies = folder / 'movies'
        episodes = folder / 'shows' / 'Synthetic Show' / 'Season 01'
        movies.mkdir()
        episodes.mkdir(parents=True)
        sample = movies / 'Synthetic Cast Movie (2000).mp4'
        subprocess.run([
            args.ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=15',
            '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000',
            '-t', '60', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '28',
            '-pix_fmt', 'yuv420p', '-g', '30', '-c:a', 'aac', '-b:a', '96k',
            '-movflags', '+faststart', '-y', str(sample),
        ], check=True, timeout=60, **creation)
        shutil.copy2(sample, episodes / 'Synthetic Show S01E01.mp4')
        stage = folder / 'companion'
        shutil.copytree(ROOT / 'tv-companion', stage, ignore=shutil.ignore_patterns('__pycache__'))
        spec = importlib.util.spec_from_file_location('casting_e2e_gateway', stage / 'gateway.py')
        gateway = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gateway)
        # Poster lookups are unrelated to casting and are disabled in this fixture.
        with patch.object(Artwork, 'start_upgrade'):
            app = Reel(folder / 'data', args.ffmpeg, args.ffprobe)
        core = companion = None
        try:
            app._artwork = lambda *unused: None
            name, password = 'casting-e2e', 'Synthetic playback fixture'
            app.write('INSERT INTO users VALUES (?,?,?,0)', ('fixture-user', name, password_hash(password)))
            tv_name = 'casting-tv'
            app.write('INSERT INTO users VALUES (?,?,?,0)', ('fixture-tv', tv_name, password_hash(password)))
            # A saved TV, initially signed out, with a separate viewer allowed to cast to it.
            receiver = app.casting.register({'user_id': 'fixture-tv', 'token': None},
                                            {'name': 'Reel TV browser', 'kind': 'web'})
            app.write('INSERT INTO cast_receiver_shares VALUES (?,?)', (receiver['id'], 'fixture-user'))
            app.add_library('Synthetic movies', str(movies), 'movies')
            app.add_library('Synthetic shows', str(folder / 'shows'), 'tv')
            app.scan()
            deadline = time.monotonic() + 30
            while app.scan_state['running'] and time.monotonic() < deadline:
                time.sleep(.05)
            assert not app.scan_state['running'], 'Synthetic library scan timed out.'
            assert not app.scan_state['errors'], app.scan_state['errors']
            items = app.rows('SELECT i.id,l.kind FROM items i JOIN libraries l ON l.id=i.library_id')
            assert len(items) == 2, items
            ids = {item['kind']: item['id'] for item in items}
            for kind, position in [('movies', 12), ('tv', 20)]:
                app.write('INSERT INTO progress(user_id,item_id,position,updated,watched) VALUES (?,?,?,?,0)',
                          ('fixture-user', ids[kind], position, time.time()))
            core = Server(('127.0.0.1', 0), app)
            threading.Thread(target=core.serve_forever, daemon=True).start()
            core_origin = 'http://127.0.0.1:' + str(core.server_port)
            companion = gateway.TVServer(('127.0.0.1', 0), core_origin)
            threading.Thread(target=companion.serve_forever, daemon=True).start()
            tv_origin = 'http://127.0.0.1:' + str(companion.server_port)
            config = folder / 'browser-config.json'
            config.write_text(json.dumps({'core': core_origin, 'tv': tv_origin, 'name': name,
                                         'tvName': tv_name, 'receiver': receiver,
                                         'password': password, 'movieId': ids['movies'],
                                         'episodeId': ids['tv']}), encoding='utf-8')
            print('Synthetic casting fixture ready; testing phone and TV receiver through real HTTP/HLS.', flush=True)
            result = subprocess.run([args.node, str(ROOT / 'tests' / 'casting-e2e.cjs'), args.playwright,
                                     args.browser, str(config)], capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=180, **creation)
            if result.stdout:
                print(result.stdout, end='', flush=True)
            if result.stderr:
                print(result.stderr, end='', file=sys.stderr, flush=True)
            result.check_returncode()
            saved_movie = app.one('SELECT position FROM progress WHERE user_id=? AND item_id=?',
                                  ('fixture-tv', ids['movies']))
            saved_episode = app.one('SELECT position FROM progress WHERE user_id=? AND item_id=?',
                                    ('fixture-tv', ids['tv']))
            assert 17 <= saved_movie['position'] < 32, saved_movie
            assert 5 <= saved_episode['position'] < 15, saved_episode
            assert not app.jobs, 'Closing the TV player must release the HLS process.'
            print('PASS real core + staged gateway: movie/episode progress saved and HLS jobs released.', flush=True)
        finally:
            for httpd in (companion, core):
                if httpd:
                    httpd.shutdown()
                    httpd.server_close()
            app.close()


if __name__ == '__main__':
    main()
