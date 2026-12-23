"""A poster match that renames a show must also cover episodes added later.

Media probing and the TMDB image download are stubbed, so this needs no media,
FFmpeg, network access, or live database. Run: python tests/series-aliases.py
"""
import pathlib
import sys
import sqlite3
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel

PROBE = {'format': {'duration': '1200'}, 'streams': [{'index': 0, 'codec_type': 'video', 'codec_name': 'h264', 'width': 1280, 'height': 720}]}
JPEG = b'\xff\xd8\xff\xe0series-alias-test'


class SeriesAliases(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='series-aliases-')
        folder = pathlib.Path(self.temp.name)
        self.media = folder / 'TV'
        self.show = self.media / 'Sky Ferries (2002)'
        self.show.mkdir(parents=True)
        (self.media / 'City Stories').mkdir()
        self.app = Reel(folder / 'data')
        self.app.probe = lambda path: PROBE
        self.app.artwork.image = lambda path, size='w500': (JPEG, '.jpg')
        self.episode('Sky Ferries (2002) - S01E01.mp4')
        self.episode('City Stories S01E01.mp4', self.media / 'City Stories')
        self.library = self.app.add_library('TV', str(self.media), 'tv')
        self.scan()

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def episode(self, name, folder=None):
        (folder or self.show).joinpath(name).write_bytes(b'test media')

    def scan(self):
        self.assertTrue(self.app.scan())
        deadline = time.monotonic() + 10
        while self.app.scan_state['running'] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.app.scan_state['running'])
        self.assertEqual(self.app.scan_state['errors'], [])

    def series_of(self, name):
        matches = [row for row in self.app.rows('SELECT id,path,series FROM items') if pathlib.Path(row['path']).name == name]
        self.assertEqual(len(matches), 1, name)
        return matches[0]

    def shows(self):
        return {row['series']: row['count'] for row in self.app.series({})}

    def match(self, name, title):
        entry = {'id': 42, 'name': title, 'first_air_date': '2002-01-01', 'poster_path': '/sample.jpg'}
        self.app.artwork._apply(self.app.item(self.series_of(name)['id']), entry, 'tv', locked=True)

    def test_manual_match_applies_to_episodes_added_later(self):
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries (2002)': 1})
        self.app.set_item_subsection(self.series_of('Sky Ferries (2002) - S01E01.mp4')['id'], 'kids')
        self.match('Sky Ferries (2002) - S01E01.mp4', 'Sky Ferries')
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries': 1})

        self.episode('Sky Ferries (2002) - S01E02.mp4')
        self.scan()
        added = self.series_of('Sky Ferries (2002) - S01E02.mp4')
        self.assertEqual(added['series'], 'Sky Ferries')
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries': 2})
        item = self.app.item(added['id'])
        self.assertEqual(item['subsection'], 'kids', 'the new episode keeps the show label')
        self.assertTrue(self.app.artwork.public(added['id'])['image'], 'the new episode shares the show poster')

        # A second manual match moves the remembered file name along with the show.
        self.match('Sky Ferries (2002) - S01E02.mp4', 'Sky Ferries Revival')
        self.episode('Sky Ferries (2002) - S01E03.mp4')
        self.scan()
        self.assertEqual(self.series_of('Sky Ferries (2002) - S01E03.mp4')['series'], 'Sky Ferries Revival')
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries Revival': 3})

    def test_rename_made_before_this_fix_is_learned_and_rejoins_split_episodes(self):
        # Simulate an older server: the show was renamed without recording an alias.
        self.app.write('UPDATE items SET series=? WHERE series=?', ('Sky Ferries', 'Sky Ferries (2002)'))
        self.assertIsNone(self.app.one('SELECT * FROM series_aliases'))
        # S00E01 sorts before the unchanged S01E01, so it is first filed under the
        # file name; the unchanged episode then teaches the mapping in the same scan.
        self.episode('Sky Ferries (2002) - S00E01.mp4')
        self.scan()
        self.assertEqual(self.series_of('Sky Ferries (2002) - S00E01.mp4')['series'], 'Sky Ferries')
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries': 2})
        self.episode('Sky Ferries (2002) - S01E02.mp4')
        self.scan()
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries': 3})

    def test_unrelated_new_show_stays_separate(self):
        self.match('Sky Ferries (2002) - S01E01.mp4', 'Sky Ferries')
        (self.media / 'Forest Friends').mkdir()
        self.episode('Forest Friends S01E01.mp4', self.media / 'Forest Friends')
        self.scan()
        self.assertEqual(self.shows(), {'City Stories': 1, 'Sky Ferries': 1, 'Forest Friends': 1})

    def test_series_lookup_tracks_changes_and_preserves_ambiguous_order(self):
        app, lib = self.app, self.library
        lookup = lambda: app.canonical_series(lib, 'Blue-Moon')
        self.assertEqual(lookup(), 'Blue-Moon')
        app.write("INSERT INTO items(id,path,library_id,series) VALUES('b','one',?,'Blue Moon')", (lib,))
        self.assertEqual(lookup(), 'Blue Moon')
        app.write("INSERT INTO items(id,path,library_id,series) VALUES('a','two',?,'Blue.Moon')", (lib,))
        self.assertEqual(lookup(), 'Blue.Moon')
        app.write("DELETE FROM items WHERE id='a'")
        self.assertEqual(lookup(), 'Blue Moon')
        app.write("UPDATE items SET series='Other' WHERE id='b'")
        self.assertEqual(lookup(), 'Blue-Moon')
        other = sqlite3.connect(app.data / 'reel.db')
        try:
            with other:
                other.execute("UPDATE items SET series='BLUE MOON' WHERE id='b'")
            self.assertEqual(lookup(), 'BLUE MOON')
        finally:
            other.close()

    def test_removing_the_library_removes_its_aliases(self):
        self.match('Sky Ferries (2002) - S01E01.mp4', 'Sky Ferries')
        self.assertEqual(self.app.one('SELECT COUNT(*) AS n FROM series_aliases')['n'], 1)
        self.app.write('DELETE FROM libraries WHERE id=?', (self.library,))
        self.assertEqual(self.app.one('SELECT COUNT(*) AS n FROM series_aliases')['n'], 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
