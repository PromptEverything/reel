"""Catalog grouping must preserve individual DVD playback identities and progress."""
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import dvd
from server import Reel, Server, digest


class MovieDVDGroups(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.media = self.root / 'movies'
        self.media.mkdir()
        self.app = Reel(self.root / 'data')
        self.app._artwork = lambda *args: None
        self.app._dvd_tools_ready = True
        self.library = self.app.add_library('Movies', str(self.media), 'movies')
        self.lib = self.app.one('SELECT * FROM libraries WHERE id=?', (self.library,))
        self.app.write('INSERT INTO users VALUES (?,?,?,1)', ('viewer', 'Test viewer', 'unused'))
        self.app.write('INSERT INTO users VALUES (?,?,?,0)', ('other', 'Other viewer', 'unused'))
        self.user = {'user_id': 'viewer'}
        self.sources = []
        for folder, disc in [('The.Beacon.2001.DVDRip.DVD-R', 'THE_BEACON_SIDE_A'),
                             ('The.Beacon.2001.DVDRip.DVD-R', 'THE_BEACON_SIDE_B'),
                             ('The.Beacon.2020', 'Disc 1')]:
            source = self.media / folder / disc / 'VIDEO_TS/VIDEO_TS.IFO'
            source.parent.mkdir(parents=True)
            source.write_bytes(b'fixture')
            self.sources.append(source)
        self.app.probe_dvd = lambda path, title: {'format': {'duration': 5300 if title < 3 else 330}, 'streams': [
            {'codec_type': 'video', 'codec_name': 'mpeg2video', 'width': 720, 'height': 576},
            {'codec_type': 'audio', 'codec_name': 'ac3', 'index': 1}]}
        self.rescan()

    def rescan(self):
        titles = [{'number': n, 'duration': 5300 if n < 3 else 330, 'sequential': True} for n in (1, 2, 5)]
        with patch.object(dvd, 'titles', return_value=titles):
            for source in self.sources:
                self.app.scan_dvd(source, self.lib, set(), [])

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def group(self):
        return next(i for i in self.app.list_items(self.user, {'kind': 'movies'})['items'] if i['year'] == '2001')

    def test_evening_counts_remaining_discs_before_paging(self):
        parts = self.app.movie_parts(self.app.item(self.group()['id']))
        query = {'kind':'movies','minutesLeft':'2','limit':'1','search':'Beacon'}
        self.assertEqual(self.app.list_items(self.user,query)['total'],0)
        for row in parts:
            self.app.write('INSERT INTO progress(user_id,item_id,position,watched) VALUES (?,?,?,?)',
                           ('viewer',row['id'],row['duration']-90, int(row!=parts[-1])))
        self.assertEqual(self.app.list_items(self.user,query)['total'],1)
        self.assertEqual(self.app.list_items({'user_id':'other'},query)['total'],0)
        self.app.write("UPDATE progress SET watched=1 WHERE user_id='viewer'")
        self.assertEqual(self.app.list_items(self.user,query)['total'],0)

    def test_one_card_pagination_search_and_home(self):
        page = self.app.list_items(self.user, {'kind': 'movies', 'limit': '1'})
        self.assertEqual((page['total'], len(page['items'])), (2, 1))
        second = self.app.list_items(self.user, {'kind': 'movies', 'limit': '1', 'offset': '1'})
        self.assertNotEqual(page['items'][0]['id'], second['items'][0]['id'])
        self.assertEqual(self.group()['title'], 'The Beacon')
        self.assertEqual(self.group()['moviePartCount'], 6)
        self.assertEqual(self.app.list_items(self.user, {'search': 'BEACON'})['total'], 2)
        self.assertEqual(self.app.home(self.user)['counts']['movies'], 2)
        self.assertFalse(self.app.series({}))

    def test_complete_shelves_reuse_parts_for_duration_artwork_and_resume(self):
        first = self.app.item(self.group()['id'])
        parts = self.app.movie_parts(first)
        third = parts[2]
        self.app.write('INSERT INTO progress(user_id,item_id,position,updated) VALUES (?,?,?,?)',
                       ('viewer', third['id'], 321, time.time()))
        with patch.object(self.app.artwork, 'image', return_value=(b'image', '.jpg')), patch.object(self.app.artwork, '_store', return_value='b'*64+'.jpg'):
            self.app.artwork._apply(parts[-1], {'id': 1, 'title': 'The Beacon', 'poster_path': '/poster.jpg'}, 'movie', locked=True)
        with patch.object(self.app.artwork, '_valid', return_value=True), patch.object(self.app, 'movie_parts', wraps=self.app.movie_parts) as scans:
            home = self.app.home(self.user)
            card = self.group()
            scans.assert_not_called()
            self.assertEqual(card['duration'], sum(part['duration'] for part in parts))
            self.assertEqual(card['moviePartCount'], 6)
            self.assertIn('?v=' + 'b'*16, card['image'])
            resume = home['resume'][0]
            self.assertEqual((resume['id'], resume['position'], resume['duration'], resume['moviePartCount']),
                             (third['id'], 321, third['duration'], 6))
            self.assertNotIn(json.dumps(str(self.media))[1:-1], json.dumps(home))
            # A filtered view can contain just the resumed part. It still needs
            # the other parts for total count and a sibling's artwork.
            filtered = self.app.list_items(self.user, {'view': 'continue'})['items'][0]
            self.assertEqual((filtered['moviePartCount'], filtered['image']), (6, resume['image']))

    def test_filtered_page_fetches_siblings_once_per_visible_library(self):
        # Only one favorite part per movie, with a different viewer's progress
        # on another part. Counts and durations include every available sibling.
        second = self.root / 'more-movies'
        source = second / 'The.Beacon.2001' / 'Disc 1' / 'VIDEO_TS' / 'VIDEO_TS.IFO'
        source.parent.mkdir(parents=True)
        source.write_bytes(b'fixture')
        other_library = self.app.add_library('More movies', str(second), 'movies')
        lib = self.app.one('SELECT * FROM libraries WHERE id=?', (other_library,))
        with patch.object(dvd, 'titles', return_value=[{'number': 1, 'duration': 5300, 'sequential': True}]):
            self.app.scan_dvd(source, lib, set(), [])
        movies = self.app.list_items(self.user, {'kind': 'movies'})['items']
        self.assertEqual(len(movies), 3)
        for movie in movies:
            parts = self.app.movie_parts(self.app.item(movie['id']))
            self.app.write('INSERT INTO progress(user_id,item_id,favorite) VALUES (?,?,1)', ('viewer', parts[-1]['id']))
            self.app.write('INSERT INTO progress(user_id,item_id,position) VALUES (?,?,?)', ('other', parts[0]['id'], 111))
        with patch.object(self.app, '_library_dvds', wraps=self.app._library_dvds) as scans:
            favorites = self.app.list_items(self.user, {'view': 'favorites'})['items']
            self.assertCountEqual([call.args[0] for call in scans.call_args_list], [self.library, other_library])
            scans.reset_mock()
            page = self.app.list_items(self.user, {'view': 'favorites', 'limit': '1', 'offset': '1'})
            self.assertEqual(page['items'], favorites[1:2])
            scans.assert_called_once_with(favorites[1]['library_id'])
        def summary(rows):
            return sorted((r['library_id'], r['year'], r['duration'], r['moviePartCount']) for r in rows)
        self.assertEqual(summary(favorites), summary(movies))
        self.assertTrue(all(r['favorite'] and r['position'] == 0 for r in favorites))
        self.assertEqual(self.app.list_items({'user_id': 'other'}, {'view': 'favorites'})['total'], 0)

    def test_parts_sequence_progress_favorites_and_rescan(self):
        first = self.app.item(self.group()['id'])
        parts = self.app.movie_parts(first, self.user)
        self.assertEqual([p['dvd_title'] for p in parts], [1, 2, 1, 2, 5, 5])
        third = parts[2]
        self.app.write('INSERT INTO progress(user_id,item_id,position,updated) VALUES (?,?,?,?)', ('viewer', third['id'], 321, time.time()))
        self.app.set_favorite(self.user, first, True)
        self.assertEqual(self.app.home(self.user)['counts']['favorites'], 1)
        self.assertEqual(self.app.list_items(self.user, {'view': 'favorites'})['total'], 1)
        self.assertEqual(self.app.home(self.user)['resume'][0]['id'], third['id'])
        self.assertEqual(self.app.movie_parts(first, {'user_id': 'other'})[2]['position'], 0)
        self.assertEqual(self.app.next_item(self.user, parts[1], {})['item']['id'], third['id'])
        ids = [p['id'] for p in parts]
        self.app.set_item_subsection(first['id'], 'kids')
        self.rescan()
        self.assertEqual([p['id'] for p in self.app.movie_parts(first)], ids)
        self.assertEqual(self.app.list_items(self.user, {'kind': 'movies', 'subsection': 'kids'})['total'], 1)
        self.assertEqual(self.app.one('SELECT position FROM progress WHERE item_id=?', (third['id'],))['position'], 321)
        self.app.set_favorite(self.user, first, False)
        self.assertEqual(self.app.list_items(self.user, {'view': 'favorites'})['total'], 0)

    def test_details_no_private_paths_and_missing_side(self):
        first = self.app.item(self.group()['id'])
        self.app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest('fixture'), 'viewer', 'fixture-csrf', time.time()+600))
        httpd = Server(('127.0.0.1', 0), self.app)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            req = urllib.request.Request(f'http://127.0.0.1:{httpd.server_port}/api/items/{first["id"]}', headers={'Cookie': 'reel_session=fixture'})
            parts = self.app.movie_parts(first)
            self.app.write('INSERT INTO progress(user_id,item_id,position,favorite) VALUES (?,?,?,1)', ('viewer', parts[2]['id'], 321))
            self.app.write('INSERT INTO progress(user_id,item_id,position) VALUES (?,?,?)', ('other', parts[1]['id'], 111))
            with patch.object(self.app, 'movie_parts', wraps=self.app.movie_parts) as scans, \
                    patch.object(self.app, 'rows', wraps=self.app.rows) as queries:
                with urllib.request.urlopen(req) as response: detail = json.load(response)
                self.assertEqual(scans.call_count, 1)
                artwork = [q for q in queries.call_args_list if 'FROM artwork WHERE item_id IN' in q.args[0]]
                self.assertEqual(len(artwork), 1, 'Read shared artwork once for the entire DVD')
            self.assertEqual([p['id'] for p in detail['movieParts']], [p['id'] for p in parts])
            self.assertEqual([p['position'] for p in detail['movieParts']], [0, 0, 321, 0, 0, 0])
            self.assertTrue(detail['favorite'])
            self.assertNotIn(json.dumps(str(self.media))[1:-1], json.dumps(detail))
            self.assertEqual(detail['id'], first['id'])
            self.app.write('UPDATE items SET unavailable=1 WHERE dvd_source=?', (str(self.sources[1]),))
            self.assertEqual(self.group()['moviePartCount'], 3)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_cover_shared_without_reclassifying_or_renaming_movies(self):
        first = self.app.item(self.group()['id'])
        # Exercise a TV artwork match for a miniseries kept in the Movies library.
        with patch.object(self.app.artwork, 'image', return_value=(b'image', '.jpg')), patch.object(self.app.artwork, '_store', return_value='a'*64+'.jpg'):
            self.app.artwork._apply(first, {'id': 1, 'name': 'The Beacon', 'first_air_date': '2001-01-01', 'poster_path': '/poster.jpg'}, 'tv', locked=True)
        with patch.object(self.app.artwork, '_valid', return_value=True):
            sibling = self.app.movie_parts(first)[1]
            self.assertEqual(self.app.artwork._effective(sibling['id'])['tmdb_id'], 1)
        self.assertEqual(self.app.item(first['id'])['series'], '')
        self.assertEqual(self.app.item(first['id'])['kind'], 'movies')
        self.assertEqual(self.app.artwork.identity(first), ('The Beacon', '2001', 'movie'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
