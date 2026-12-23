"""All / Kids / Non-kids on the TV page (LG and Google TV), and the paths the Roku app requests.

A disposable server and TV companion with stub media; the page is driven by remote keys in
Edge/Chromium. Runs once through the current companion and once through one that does not
relay /api/subsections, as companions before this change do not.
"""
import argparse
import http.client
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Artwork, Reel, Server, digest, password_hash

PASSWORD = 'Synthetic tabs fixture'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', default=shutil.which('node'))
    parser.add_argument('--playwright', default='playwright')
    parser.add_argument('--browser', default='')
    parser.add_argument('--screenshots', default='')
    parser.add_argument('--api-only', action='store_true', help='Test the gateway without launching a browser.')
    args = parser.parse_args()
    if not args.api_only and not args.node:
        parser.error('Supply --node or add Node.js to PATH.')
    creation = {'creationflags': 0x08000000} if os.name == 'nt' else {}
    with tempfile.TemporaryDirectory(prefix='tv-subsections-') as name:
        folder = pathlib.Path(name).resolve()
        assert folder.parent == pathlib.Path(tempfile.gettempdir()).resolve()
        with patch.object(Artwork, 'start_upgrade'):
            app = Reel(folder / 'data')
        servers = []
        try:
            app.probe = lambda path: {'format': {'duration': '1200'}, 'streams': [{'codec_type': 'video', 'codec_name': 'h264', 'width': 1280, 'height': 720}]}
            app._artwork = lambda *unused: None
            names = {'movies': [f'Movie {i:02}' for i in range(60)],
                     'tv': ['Forest Friends S01E01', 'Forest Friends S01E02', 'City Stories S01E01', 'Harbor Nights S01E01']}
            for kind, titles in names.items():
                media = folder / kind
                media.mkdir()
                for title in titles:
                    (media / (title + '.mp4')).write_bytes(b'test media')
                app.add_library(kind.title(), str(media), kind)
            app.scan()
            deadline = time.monotonic() + 30
            while app.scan_state['running'] and time.monotonic() < deadline:
                time.sleep(.02)
            assert not app.scan_state['running'] and not app.scan_state['errors'], app.scan_state
            for row in app.rows("SELECT id,title FROM items WHERE title LIKE 'Movie %'"):
                if int(row['title'].split()[1]) < 40:
                    app.set_item_subsection(row['id'], 'kids')
            app.set_item_subsection(app.one("SELECT id FROM items WHERE series='Forest Friends'")['id'], 'kids')
            app.write('INSERT INTO users VALUES (?,?,?,0)', ('viewer', 'tabs-viewer', password_hash(PASSWORD)))
            app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('roku'), 'viewer', 'csrf', time.time() + 3600))
            core = Server(('127.0.0.1', 0), app)
            servers.append(core)
            threading.Thread(target=core.serve_forever, daemon=True).start()
            for relays in (True, False):
                stage = folder / ('companion-new' if relays else 'companion-old')
                shutil.copytree(ROOT / 'tv-companion', stage, ignore=shutil.ignore_patterns('__pycache__'))
                source = (stage / 'gateway.py').read_text(encoding='utf-8')
                assert source.count('|subsections|') == 1
                if not relays:
                    (stage / 'gateway.py').write_text(source.replace('|subsections|', '|'), encoding='utf-8')
                spec = importlib.util.spec_from_file_location('tv_subsections_gateway_' + str(relays), stage / 'gateway.py')
                gateway = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(gateway)
                companion = gateway.TVServer(('127.0.0.1', 0), 'http://127.0.0.1:' + str(core.server_port))
                servers.append(companion)
                threading.Thread(target=companion.serve_forever, daemon=True).start()

                def get(path, token='roku'):
                    connection = http.client.HTTPConnection('127.0.0.1', companion.server_port, timeout=10)
                    try:
                        connection.request('GET', path, headers={'Cookie': 'reel_session=' + token})
                        response = connection.getresponse()
                        return response.status, json.loads(response.read())
                    finally:
                        connection.close()

                def total(path):
                    status, value = get(path)
                    assert status == 200, (path, status, value)
                    return value['total'] if isinstance(value, dict) else sorted(row['series'] for row in value)

                # Exactly the paths Sections.brs and ReelScene.brs build.
                base = '/api/items?limit=50&offset=0&kind=movies'
                assert (total(base), total(base + '&subsection=kids'), total(base + '&subsection=non-kids')) == (60, 40, 20)
                assert total('/api/series') == ['City Stories', 'Forest Friends', 'Harbor Nights']
                assert total('/api/series?subsection=kids') == ['Forest Friends']
                assert total('/api/series?subsection=non-kids') == ['City Stories', 'Harbor Nights']
                status, listed = get('/api/subsections')
                assert (status, listed) == (200, [{'id': 'kids', 'name': 'Kids'}, {'id': 'non-kids', 'name': 'Non-kids'}]) if relays else status == 404, (status, listed)
                assert get('/api/subsections', 'nobody')[0] == (401 if relays else 404)
                for path in ('/api/admin/items/x/subsection', '/api/admin/libraries/1/subsection', '/api/subsections/kids'):
                    assert get(path)[0] == 404, path
                print('PASS ' + ('new' if relays else 'older') + ' companion: Roku request paths, sign-in and admin paths', flush=True)
                if args.api_only:
                    continue
                config = folder / 'config.json'
                config.write_text(json.dumps({'tv': 'http://127.0.0.1:' + str(companion.server_port), 'name': 'tabs-viewer', 'password': PASSWORD,
                                              'relays': relays, 'screenshots': args.screenshots if relays else ''}), encoding='utf-8')
                result = subprocess.run([args.node, str(ROOT / 'tests' / 'tv-subsections.browser.cjs'), args.playwright, args.browser, str(config)],
                                        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=240, **creation)
                print(result.stdout, end='', flush=True)
                print(result.stderr, end='', file=sys.stderr, flush=True)
                result.check_returncode()
        finally:
            for httpd in servers:
                httpd.shutdown()
                httpd.server_close()
            app.close()


if __name__ == '__main__':
    main()
