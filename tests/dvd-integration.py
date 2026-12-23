"""DVD scanner, navigation metadata, availability, and authorization regressions."""
import json
import pathlib
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import dvd
from server import Reel, Server, digest


def ifo_fixture(folder):
    folder.mkdir(parents=True)
    vmg = bytearray(4096)
    vmg[:12] = b'DVDVIDEO-VMG'
    struct.pack_into('>I', vmg, 0xc4, 1)
    struct.pack_into('>H', vmg, 2048, 3)
    for i in range(3):
        struct.pack_into('>BBHHBBI', vmg, 2056 + i * 12, 0, 1, 1, 0, 1, i + 1, 0)
    vts = bytearray(8192)
    vts[:12] = b'DVDVIDEO-VTS'
    struct.pack_into('>II', vts, 0xc8, 1, 2)
    struct.pack_into('>H', vts, 2048, 3)
    for i in range(3):
        struct.pack_into('>I', vts, 2056 + i * 4, 20 + i * 4)
        struct.pack_into('>HH', vts, 2068 + i * 4, i + 1, 1)
    struct.pack_into('>H', vts, 4096, 3)
    for i in range(3):
        offset = 64 + i * 300
        struct.pack_into('>I', vts, 4108 + i * 8, offset)
        p = 4096 + offset
        vts[p + 2:p + 8] = bytes([1, 1, 0, 0x20, 0, 0x40])
        struct.pack_into('>HH', vts, p + 230, 236, 240)
        vts[p + 236] = 1
        vts[p + 244:p + 248] = bytes([0, 0x20, 0, 0x40])
        # Titles 1/2 alias exactly; title 3 has the same duration but new content.
        struct.pack_into('>I', vts, p + 248, 0 if i < 2 else 20)
        struct.pack_into('>I', vts, p + 260, 19 if i < 2 else 39)
    (folder / 'VIDEO_TS.IFO').write_bytes(vmg)
    (folder / 'VTS_01_0.IFO').write_bytes(vts)
    (folder / 'VTS_01_1.VOB').write_bytes(b'fixture')
    return folder / 'VIDEO_TS.IFO'


PROBE = {'format': {'duration': '1200'}, 'streams': [
    {'index': 0, 'codec_type': 'video', 'codec_name': 'mpeg2video', 'width': 720, 'height': 576, 'pix_fmt': 'yuv420p'},
    {'index': 1, 'codec_type': 'audio', 'codec_name': 'ac3', 'tags': {'language': 'eng'}}]}


class DVDTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='dvd-test-')
        self.folder = pathlib.Path(self.temp.name)
        self.media = self.folder / 'tv'
        self.source = ifo_fixture(self.media / 'Cartoons' / 'Disc One' / 'VIDEO_TS')
        self.app = Reel(self.folder / 'data')
        self.app._artwork = lambda *args: None
        self.app._dvd_tools_ready = True
        self.probes = []
        self.app.probe_dvd = lambda path, title: self.probes.append(title) or PROBE
        self.app.probe = lambda path: PROBE
        self.library = self.app.add_library('TV', str(self.media), 'tv')
        self.app.write('INSERT INTO users VALUES (?,?,?,1)', ('admin', 'Test', 'unused'))
        self.app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('fixture-token'), 'admin', 'fixture-csrf', time.time() + 3600))

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def scan(self):
        self.app.scan(self.library)
        deadline = time.monotonic() + 10
        while self.app.scan_state['running'] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.app.scan_state['running'])

    def test_title_aliases_equal_durations_and_bounds(self):
        titles = dvd.titles(self.source, self.media)
        self.assertEqual([t['number'] for t in titles], [1, 3])
        self.assertTrue(all(t['duration'] == 1200 and t['sequential'] for t in titles))
        self.source.write_bytes(b'DVDVIDEO-VMG')
        with self.assertRaises(dvd.DVDError):
            dvd.titles(self.source, self.media)

    def test_scan_rescan_progress_and_restart(self):
        self.scan()
        rows = self.app.rows('SELECT * FROM items WHERE unavailable=0')
        self.assertEqual(len(rows), 2)  # No raw VOB/menu cards.
        self.assertEqual(self.probes, [1, 3])
        item = self.app.item(rows[0]['id'])
        self.assertEqual(self.app.media_path(item), self.source)
        public = self.app.public_item(item)
        self.assertFalse(public['direct'])
        self.assertEqual(public['dvdTitle'], 1)
        self.assertNotIn('dvd_source', public)
        self.app.write('INSERT INTO progress(user_id,item_id,position,favorite) VALUES (?,?,?,1)', ('admin', item['id'], 234))
        self.app.set_item_subsection(item['id'], 'kids')
        self.scan()
        self.assertEqual(self.probes, [1, 3])
        self.assertEqual(len(self.app.series({'subsection': 'kids'})), 1)
        self.assertEqual(self.app.one('SELECT position FROM progress')['position'], 234)
        self.app.close()
        self.app = Reel(self.folder / 'data')
        self.assertEqual(self.app.one('SELECT position FROM progress')['position'], 234)
        self.assertEqual(len(self.app.series({'subsection': 'kids'})), 1)

    def test_removed_and_returning_disc(self):
        self.scan()
        self.source.rename(self.source.with_suffix('.bak'))
        # Remove VOB fixture from discovery as well, simulating the whole disc gone.
        vob = self.source.parent / 'VTS_01_1.VOB'
        vob.rename(vob.with_suffix('.bak'))
        self.scan()
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 0)
        self.source.with_suffix('.bak').rename(self.source)
        vob.with_suffix('.bak').rename(vob)
        self.scan()
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 2)
        self.assertEqual(self.probes, [1, 3])

    def test_changed_disc_retires_removed_title_without_resurrecting_on_cache(self):
        self.scan()
        data = bytearray(self.source.read_bytes())
        struct.pack_into('>H', data, 2048, 1)
        self.source.write_bytes(data + b'changed')
        self.scan()
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 1)
        self.scan()
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 1)

    def test_missing_videos_explained_and_vob_supported(self):
        for folder, suffix in [('Metadata Only', '.nfo'), ('Torrent Only', '.torrent')]:
            p = self.media / folder
            p.mkdir()
            (p / ('show' + suffix)).write_text('reference')
        (self.media / 'Standalone.vob').write_bytes(b'fixture')
        self.scan()
        error = self.app.one('SELECT error FROM libraries')['error']
        self.assertIn('metadata only', error)
        self.assertIn('torrent reference only', error)
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 3)

    def test_probe_failure_preserves_existing_and_retries(self):
        self.scan()
        self.source.write_bytes(self.source.read_bytes() + b'changed')
        with patch.object(self.app, 'probe_dvd', side_effect=dvd.DVDError('unreadable')):
            self.scan()
        self.assertEqual(self.app.one('SELECT count(*) n FROM items WHERE unavailable=0')['n'], 2)
        self.assertIn('could not be read', self.app.one('SELECT error FROM libraries')['error'])
        self.scan()
        self.assertFalse(self.app.one('SELECT error FROM libraries')['error'])

    def test_path_escape_and_invalid_title_rejected(self):
        outside = self.folder / 'outside.iso'
        outside.write_bytes(b'not a DVD')
        with self.assertRaises(ValueError):
            dvd.safe_file(outside, self.media)
        for value in (0, 100, '1', True):
            with self.assertRaises(dvd.DVDError):
                dvd.input_args(self.source, value)
        self.assertEqual(dvd.input_args(self.source, 3)[-1], str(self.source.parent))

    def test_http_no_direct_iso_download_and_details(self):
        self.scan()
        item = self.app.one('SELECT id FROM items')['id']
        httpd = Server(('127.0.0.1', 0), self.app)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f'http://127.0.0.1:{httpd.server_port}'
        try:
            def get(path, token='fixture-token'):
                request = urllib.request.Request(base + path, headers={'Cookie': 'reel_session=' + token})
                try:
                    with urllib.request.urlopen(request) as response:
                        return response.status, json.load(response)
                except urllib.error.HTTPError as error:
                    return error.code, json.load(error)
            self.assertEqual(get('/api/items/' + item, '')[0], 401)
            status, detail = get('/api/items/' + item)
            self.assertEqual(status, 200)
            self.assertIn('dvdTitle', detail)
            self.assertFalse(detail['direct'])
            self.assertEqual(get('/api/items/' + item + '/stream')[0], 409)
            self.assertEqual(len(get('/api/series')[1]), 1)
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
