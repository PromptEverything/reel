"""Posters and web files are cached safely; everything else stays uncached.

Uses a local test poster on a stubbed scan in a temporary folder, so it needs no
media, FFmpeg, network access or live database. Run: python tests/http-caching.py
"""
import gzip
import hashlib
import http.client
import json
import pathlib
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, digest, password_hash

PROBE = {'format': {'duration': '1200'}, 'streams': [{'index': 0, 'codec_type': 'video', 'codec_name': 'h264', 'width': 1280, 'height': 720}]}
FOREVER = 'private, max-age=31536000, immutable'


class HttpCaching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='http-caching-')
        folder = pathlib.Path(cls.temp.name)
        show = folder / 'TV' / 'Kite Club' / 'Season 1'
        show.mkdir(parents=True)
        (show / 'Kite Club S01E01.mp4').write_bytes(b'test media')
        (show.parent / 'poster.png').write_bytes((ROOT / 'roku/images/icon-hd.png').read_bytes())
        cls.app = Reel(folder / 'data')
        cls.app.probe = lambda path: PROBE
        cls.app.add_library('TV', str(folder / 'TV'), 'tv')
        cls.app.scan()
        deadline = time.monotonic() + 10
        while cls.app.scan_state['running'] and time.monotonic() < deadline:
            time.sleep(.01)
        cls.app.write('INSERT INTO users VALUES (?,?,?,1)', ('viewer', 'Viewer', password_hash('Test password 123!')))
        cls.app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('cache-test'), 'viewer', 'csrf', time.time() + 3600))
        cls.httpd = Server(('127.0.0.1', 0), cls.app)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.app.close()
        cls.temp.cleanup()

    def get(self, path, **headers):
        connection = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request('GET', path, headers={'Cookie': 'reel_session=cache-test', **headers})
        response = connection.getresponse()
        return response, response.read()

    def large_series(self):
        db = self.app.db
        library = self.app.one('SELECT id FROM libraries')['id']
        with self.app.db_lock, db:
            db.execute("INSERT INTO users VALUES ('second','Second','-',0)")
            db.execute("INSERT INTO sessions VALUES (?,'second','-',?)", (digest('second'), time.time()+3600))
            db.executemany("""INSERT INTO items(id,library_id,path,title,series,season,episode,duration,added)
                VALUES (?,?,?,'Pilot','Other',1,?,1200,?)""",
                [(f'{n:032x}',library,str(n),n,n) for n in range(1,501)])
            db.execute("INSERT INTO progress(user_id,item_id,position) VALUES ('viewer',?,75)", (f'{1:032x}',))
        def cleanup():
            with self.app.db_lock, db:
                db.execute("DELETE FROM items WHERE series='Other'")
                db.execute("DELETE FROM users WHERE id='second'")
        self.addCleanup(cleanup)

    def test_next_episode_skips_exclusions_without_reading_every_other_show(self):
        self.large_series()
        self.app.write("UPDATE items SET unavailable=1 WHERE series='Other' AND episode=3")
        path = f'/api/items/{1:032x}/next?continuous=1&exclude={2:032x}'
        steps = []
        self.app.db.set_progress_handler(lambda: steps.append(1), 1000)
        try:
            result = json.loads(self.get(path)[1])
        finally:
            self.app.db.set_progress_handler(None, 0)
        self.assertEqual((result['reason'],result['item']['episode']), ('sequence',4))
        self.assertLess(len(steps), 50)
        last = f'/api/items/{500:032x}/next'
        self.assertIsNone(json.loads(self.get(last)[1])['item'])
        self.assertEqual(json.loads(self.get(last+'?continuous=1')[1])['reason'], 'similar')

    def test_first_episode_page_shares_artwork_and_keeps_individual_links(self):
        self.large_series()
        poster = self.app.one("SELECT poster FROM artwork WHERE poster<>''")['poster']
        self.app.write("INSERT INTO artwork(item_id,poster,source) VALUES (?,?,'local')", (f'{500:032x}',poster))
        # Fetching 48 episodes should not scan 500 siblings for every card.
        steps = []
        self.app.db.set_progress_handler(lambda: steps.append(1), 1000)
        try:
            result = json.loads(self.get('/api/items?kind=tv&series=Other&limit=48')[1])
        finally:
            self.app.db.set_progress_handler(None, 0)
        self.assertEqual(result['total'], 500)
        self.assertEqual([item['image'] for item in result['items']],
                         [f'/api/art/{n:032x}?v={poster[:16]}' for n in range(1,49)])
        self.assertLess(len(steps), 100)

    def test_repeat_browse_skips_catalogue_work_but_honors_changes_and_auth(self):
        self.large_series()
        db = self.app.db
        path = '/api/items?kind=tv&series=Other&limit=48'
        response, cold = self.get(path)
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        self.assertEqual(json.loads(cold)['items'][0]['position'], 75)
        # Activity on another screen (including TV polls) must not evict the library.
        self.app.write("UPDATE sessions SET expires=expires+1 WHERE user_id='second'")
        self.app.write("INSERT INTO progress(user_id,item_id,position) VALUES ('second',?,90)", (f'{2:032x}',))
        # A repeated request should only need the indexed session and revision checks.
        steps = []
        db.set_progress_handler(lambda: steps.append(1), 1000)
        try:
            self.assertEqual(self.get(path)[1], cold)
        finally:
            db.set_progress_handler(None, 0)
        self.assertLess(len(steps), 2)
        self.assertEqual(self.get(path, Cookie='')[0].status, 401)
        other = json.loads(self.get(path, Cookie='reel_session=second')[1])
        self.assertEqual(other['items'][0]['position'], 0)
        self.assertEqual(other['items'][1]['position'], 90)
        self.assertEqual(json.loads(self.get(path+'&offset=48')[1])['items'][0]['episode'], 49)
        self.app.write("UPDATE progress SET position=96 WHERE user_id='viewer'")
        self.assertEqual(json.loads(self.get(path)[1])['items'][0]['position'], 96)
        with sqlite3.connect(self.app.data/'reel.db') as external:
            external.execute("UPDATE items SET unavailable=1 WHERE series='Other' AND episode=1")
        external.close()
        self.assertEqual(json.loads(self.get(path)[1])['total'], 499)

    def poster_url(self):
        item_id = self.app.one('SELECT id FROM items')['id']
        response, body = self.get('/api/items/' + item_id)
        self.assertEqual(response.status, 200)
        url = json.loads(body)['image']
        self.assertRegex(url, r'^/api/art/[a-f0-9]{32}\?v=[a-f0-9]{16}$', 'the local poster is applied')
        return url

    def test_current_poster_is_cached_for_good(self):
        response, body = self.get(self.poster_url())
        self.assertEqual(response.status, 200)
        self.assertGreater(len(body), 1000)
        self.assertEqual(response.getheader('Cache-Control'), FOREVER)

    def test_stale_or_missing_poster_version_is_not_cached(self):
        url = self.poster_url()
        for stale in (url.split('?')[0], url.split('?')[0] + '?v=0000000000000000', url[:-4]):
            response, _ = self.get(stale)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader('Cache-Control'), 'no-store', stale)

    def test_web_files_revalidate_and_unchanged_files_answer_304(self):
        response, body = self.get('/app.js')
        etag = response.getheader('ETag')
        self.assertEqual(response.status, 200)
        self.assertTrue(body)
        self.assertEqual(response.getheader('Cache-Control'), 'private, no-cache')
        self.assertRegex(etag, r'^"[0-9a-f]+-[0-9a-f]+"$')
        response, body = self.get('/app.js', **{'If-None-Match': etag})
        self.assertEqual((response.status, body, response.getheader('ETag')), (304, b'', etag))
        self.assertIsNone(response.getheader('Content-Length'))
        response, body = self.get('/app.js', **{'If-None-Match': '"other"'})
        self.assertEqual(response.status, 200)
        self.assertTrue(body)
        response, _ = self.get('/', **{'If-None-Match': etag})
        self.assertEqual(response.status, 200, 'another file does not match')

    def test_launch_assets_use_content_versions_and_negotiate_compression(self):
        response, html = self.get('/')
        self.assertEqual(response.getheader('Cache-Control'), 'private, no-cache')
        paths = re.findall(r'(?:src|href)="(/[^"]+\.(?:js|css)\?v=[0-9a-f]+)"',html.decode())
        self.assertIn('/app.js', [p.split('?')[0] for p in paths])
        path = next(p for p in paths if p.startswith('/vendor/hls.min.js?'))
        plain, raw = self.get(path)
        self.assertEqual(plain.getheader('Cache-Control'), FOREVER)
        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         'afcde07437ec84b072fe8782e772ceb5046eac751b2719f73ae0d83d763bc3f5')
        unversioned, body = self.get('/vendor/hls.min.js')
        self.assertEqual(body, raw)
        self.assertEqual(unversioned.getheader('Cache-Control'), 'private, no-cache')
        compressed, data = self.get(path, **{'Accept-Encoding':'deflate, gzip, br'})
        self.assertEqual(compressed.getheader('Content-Encoding'), 'gzip')
        self.assertEqual(compressed.getheader('Vary'), 'Accept-Encoding')
        self.assertNotEqual(plain.getheader('ETag'), compressed.getheader('ETag'))
        self.assertLess(len(data), 200000)
        self.assertEqual(gzip.decompress(data), raw)
        unchanged, data = self.get(path, **{'Accept-Encoding':'gzip','If-None-Match':compressed.getheader('ETag')})
        self.assertEqual((unchanged.status,data),(304,b''))
        identity, data = self.get(path, **{'Accept-Encoding':'gzip;q=0, *;q=1'})
        self.assertIsNone(identity.getheader('Content-Encoding'))
        self.assertEqual(data, raw)
        part, data = self.get(path, Range='bytes=3-19', **{'Accept-Encoding':'gzip'})
        self.assertEqual((part.status, data),(206,raw[3:20]))
        stale, _ = self.get(path+'0')
        self.assertEqual(stale.getheader('Cache-Control'), 'private, no-cache')

    def test_launch_art_is_versioned_and_also_works_with_older_styles(self):
        _, html = self.get('/', Cookie='')
        style = re.search(rb'href="(/home\.css\?v=[0-9a-f]+)"', html)[1].decode()
        _, css = self.get(style, Cookie='')
        art = re.search(rb'url\((/horizon\.svg\?v=[0-9a-f]+)\)', css)
        self.assertIsNotNone(art, 'The launch artwork should be reusable with its matching stylesheet')
        url = art[1].decode()
        for path in (url, '/horizon.svg', url+'0'):
            response, body = self.get(path, Cookie='', **{'Accept-Encoding':'gzip'})
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader('Content-Type'), 'image/svg+xml')
            self.assertIn("img-src 'self' data:", response.getheader('Content-Security-Policy'))
            self.assertEqual(response.getheader('Cache-Control'), FOREVER if path == url else 'private, no-cache')
            if response.getheader('Content-Encoding') == 'gzip':
                body = gzip.decompress(body)
            self.assertEqual(body, (ROOT/'web'/'horizon.svg').read_bytes())

    def test_api_responses_stay_uncached(self):
        for path in ('/api/me', '/api/status', '/api/libraries'):
            response, _ = self.get(path)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.getheader('Cache-Control'), 'no-store', path)
            self.assertIsNone(response.getheader('ETag'), path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
