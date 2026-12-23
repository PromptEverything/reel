"""Episode codes at the start of a file name or written apart, and overlapping library folders.

Media probing is stubbed, so this needs no media, FFmpeg, network access, or live
database. Run: python tests/library-rules.py
"""
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import APIError, Reel, title_info

PROBE = {'format': {'duration': '1200'}, 'streams': [{'index': 0, 'codec_type': 'video', 'codec_name': 'h264', 'width': 1280, 'height': 720}]}


class EpisodeCodes(unittest.TestCase):
    def info(self, name, kind='tv'):
        found = title_info(pathlib.Path('/library') / name, kind)
        return found['series'], found['season'], found['episode'], found['title']

    def test_a_tv_file_may_begin_with_its_episode_code(self):
        self.assertEqual(self.info('Show/Season 1/S01E02.mkv'), ('Show', 1, 2, 'Episode 2'))
        self.assertEqual(self.info('Show/Season 1/S01E02 - The Title.mkv'), ('Show', 1, 2, 'The Title'))
        self.assertEqual(self.info('Show/Season 1/s01e02.the.title.mkv'), ('Show', 1, 2, 'the title'))
        self.assertEqual(self.info('Show/1x02.mkv'), ('Show', 1, 2, 'Episode 2'))
        self.assertEqual(self.info('Show/Season 2/2x10 - Finale.mkv'), ('Show', 2, 10, 'Finale'))
        self.assertEqual(self.info('Show/12X105.mkv'), ('Show', 12, 105, 'Episode 105'))

    def test_names_that_carry_the_show_are_read_as_before(self):
        self.assertEqual(self.info('Show/Season 1/Show.S01E02.Title.mkv'), ('Show', 1, 2, 'Title'))
        self.assertEqual(self.info('Show/Other Name - 3x04.mkv'), ('Other Name', 3, 4, 'Episode 4'))
        self.assertEqual(self.info('Movies/Show.S01E02.mkv', 'movies'), ('Show', 1, 2, 'Episode 2'))

    def test_other_leading_numbers_are_not_episode_codes(self):
        self.assertEqual(self.info('Show/720x480 sample.mkv')[:3], ('Show', 0, 0))
        self.assertEqual(self.info('Show/1920x1080.mkv')[:3], ('Show', 0, 0))
        self.assertEqual(self.info('Show/Season 1/Sesame.mkv')[:3], ('Show', 0, 0))

    def test_movie_libraries_keep_such_titles(self):
        found = title_info(pathlib.Path('/library/Movies/12x09 (2018).mkv'), 'movies')
        self.assertEqual((found['series'], found['season'], found['episode'], found['title'], found['year']), ('', 0, 0, '12x09', '2018'))
        self.assertEqual(self.info('Movies/S01E02.mkv', 'movies'), ('', 0, 0, 'S01E02'))
        self.assertEqual(self.info('Movies/Show_S01_E02 Title.mkv', 'movies'), ('', 0, 0, 'Show S01 E02 Title'))

    def test_the_season_and_episode_may_be_written_apart(self):
        self.assertEqual(self.info('Show Name/Show Name_S01_E01  Pilot.mp4'), ('Show Name', 1, 1, 'Pilot'))
        self.assertEqual(self.info("It's a Sample/It's a Sample_S1_E10_First, Then Second.m4v"), ("It's a Sample", 1, 10, 'First, Then Second'))
        self.assertEqual(self.info('Show/Show.S02.E03.Title.mkv'), ('Show', 2, 3, 'Title'))
        self.assertEqual(self.info('Show/Other Name - S2 - E3 - Title.mkv'), ('Other Name', 2, 3, 'Title'))
        self.assertEqual(self.info('Show/Show_S03_E11.mkv'), ('Show', 3, 11, 'Episode 11'))
        self.assertEqual(self.info('Show/Show_S04_E12  42.mp4'), ('Show', 4, 12, '42'))
        self.assertEqual(self.info('Show/Season 1/S01_E02 - Title.mkv'), ('Show', 1, 2, 'Title'))
        self.assertEqual(self.info('Show/Season 1/s1 e2.mkv'), ('Show', 1, 2, 'Episode 2'))

    def test_brackets_that_belong_to_an_episode_name_are_kept(self):
        self.assertEqual(self.info("Show/Show_S7_E2_(It's Only) Example.m4v")[3], "(It's Only) Example")
        self.assertEqual(self.info("Show/Show_S6_E3_Sample's Title (It's Here!).m4v")[3], "Sample's Title (It's Here!)")
        self.assertEqual(self.info('Show/Show.S01E02.The.Sample.(Part.1).720p.WEB.mkv')[3], 'The Sample (Part 1)')
        self.assertEqual(self.info('Show/Show S01E06 (One) and (Two).mkv')[3], '(One) and (Two)')
        # Brackets around the whole name, a bracket left open, and a bracketed release note still go.
        self.assertEqual(self.info('Show/Show S01E03 (Pilot).mkv')[3], 'Pilot')
        self.assertEqual(self.info('Show/Show_S1_E4_The Example (.mp4')[3], 'The Example')
        self.assertEqual(self.info('Show/Show S01E05 Title (1080p).mkv')[3], 'Title')

    def test_a_separated_code_needs_both_numbers(self):
        self.assertEqual(self.info('Show/Show S1 Extras.mkv')[:3], ('Show', 0, 0))
        self.assertEqual(self.info('Show/Show S5 E-book.mkv')[:3], ('Show', 0, 0))
        self.assertEqual(self.info('Show/Show E12.mkv')[:3], ('Show', 0, 0))
        self.assertEqual(self.info('Show/Show S01E02 S9_E9.mkv')[:3], ('Show', 1, 2), 'a joined code is read first, as before')


class Indexing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='library-rules-')
        self.media = pathlib.Path(self.temp.name) / 'media'
        for folder in ('TV/Kite Club/Season 1', 'Movies/Kids', 'Movies/Soundtracks', 'Music'):
            (self.media / folder).mkdir(parents=True)
        self.app = Reel(pathlib.Path(self.temp.name) / 'data')
        self.app.probe = lambda path: PROBE

    def tearDown(self):
        self.app.close()
        self.temp.cleanup()

    def scan(self):
        self.assertTrue(self.app.scan())
        deadline = time.monotonic() + 10
        while self.app.scan_state['running'] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.app.scan_state['running'])
        self.assertEqual(self.app.scan_state['errors'], [])

    def episodes(self):
        rows = self.app.rows('SELECT id,path,series,season,episode,title FROM items ORDER BY path')
        return {pathlib.Path(row['path']).name: row for row in rows}

    def test_episodes_indexed_without_numbers_are_numbered_on_rescan(self):
        season = self.media / 'TV' / 'Kite Club' / 'Season 1'
        for name in ('S01E01.mp4', 'S01E02 - Rainstorm.mp4'):
            (season / name).write_bytes(b'test media')
        self.app.add_library('TV', str(self.media / 'TV'), 'tv')
        self.scan()
        first, second = self.episodes()['S01E01.mp4'], self.episodes()['S01E02 - Rainstorm.mp4']
        self.assertEqual((first['series'], first['season'], first['episode'], first['title']), ('Kite Club', 1, 1, 'Episode 1'))
        self.assertEqual((second['series'], second['season'], second['episode'], second['title']), ('Kite Club', 1, 2, 'Rainstorm'))

        # An older server stored these files with no numbers; the files themselves are unchanged.
        self.app.write("UPDATE items SET season=0,episode=0,title='S01E01' WHERE id=?", (first['id'],))
        self.app.write("UPDATE items SET season=0,episode=0,title='S01E02 - Rainstorm' WHERE id=?", (second['id'],))
        self.app.write('INSERT INTO users VALUES (?,?,?,0)', ('viewer', 'viewer', 'unused'))
        self.app.write('INSERT INTO progress(user_id,item_id,position,updated) VALUES (?,?,?,?)', ('viewer', second['id'], 321, time.time()))
        self.scan()
        again = self.episodes()
        self.assertEqual({name: (row['id'], row['season'], row['episode'], row['title']) for name, row in again.items()},
                         {'S01E01.mp4': (first['id'], 1, 1, 'Episode 1'), 'S01E02 - Rainstorm.mp4': (second['id'], 1, 2, 'Rainstorm')})
        self.assertEqual(self.app.one('SELECT position FROM progress WHERE item_id=?', (second['id'],))['position'], 321)
        following = self.app.next_item({'user_id': 'viewer'}, self.app.item(first['id']), {})
        self.assertEqual(following['item']['id'], second['id'], 'Next follows the episode order')

    def test_separated_codes_stored_without_numbers_are_numbered_on_rescan(self):
        show = self.media / 'TV' / 'Kite Club'
        names = ('Kite Club_S01_E01  Paper Planes.mp4', 'Kite Club_S1_E2_Rainstorm.m4v', 'Kite Club Extras.mp4')
        for name in names:
            (show / name).write_bytes(b'test media')
        self.app.add_library('TV', str(self.media / 'TV'), 'tv')
        self.scan()
        before = self.episodes()
        # What 2.5.1 and earlier stored for these names: the whole file name as the title, no numbers.
        for name in names[:2]:
            self.app.write('UPDATE items SET season=0,episode=0,title=? WHERE id=?', (pathlib.Path(name).stem.replace('_', ' '), before[name]['id']))
        self.scan()
        self.assertEqual({name: (row['id'], row['series'], row['season'], row['episode'], row['title']) for name, row in self.episodes().items()},
                         {names[0]: (before[names[0]]['id'], 'Kite Club', 1, 1, 'Paper Planes'), names[1]: (before[names[1]]['id'], 'Kite Club', 1, 2, 'Rainstorm'),
                          names[2]: (before[names[2]]['id'], 'Kite Club', 0, 0, 'Kite Club Extras')})

    def test_a_library_cannot_overlap_one_holding_the_same_media(self):
        movies = self.app.add_library('Movies', str(self.media / 'Movies'), 'movies')
        for path, kind in ((self.media / 'Movies' / 'Kids', 'movies'), (self.media / 'Movies' / 'Kids', 'tv'), (self.media, 'tv')):
            with self.assertRaises(APIError) as refused:
                self.app.add_library('Overlap', str(path), kind)
            self.assertEqual(refused.exception.status, 409)
            self.assertIn('“Movies”', refused.exception.message)
        self.assertEqual([row['id'] for row in self.app.rows('SELECT id FROM libraries')], [movies])

    def test_separate_folders_and_other_media_are_accepted(self):
        self.app.add_library('Movies', str(self.media / 'Movies'), 'movies')
        self.app.add_library('TV', str(self.media / 'TV'), 'tv')
        # Audio and video libraries index different files, so one may sit inside the other.
        self.app.add_library('Soundtracks', str(self.media / 'Movies' / 'Soundtracks'), 'music')
        with self.assertRaises(APIError) as refused:
            self.app.add_library('Albums', str(self.media / 'Movies' / 'Soundtracks'), 'audiobooks')
        self.assertEqual(refused.exception.status, 409)
        with self.assertRaises(APIError) as repeated:
            self.app.add_library('Again', str(self.media / 'TV'), 'tv')
        self.assertEqual((repeated.exception.status, repeated.exception.message), (409, 'That folder is already in your library.'))
        self.assertEqual(self.app.one('SELECT COUNT(*) AS n FROM libraries')['n'], 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)
