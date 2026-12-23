"""Check the dvd migration with a disposable synthetic catalogue."""
import contextlib
import pathlib
import sqlite3
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel
from catalogue_fixture import legacy_catalogue

with tempfile.TemporaryDirectory(prefix='dvd-migration-') as name:
    data = pathlib.Path(name)
    legacy_catalogue(data, 'dvd')
    with contextlib.closing(sqlite3.connect(data / 'reel.db')) as copy:
        tables = ('users', 'sessions', 'libraries', 'items', 'progress', 'subsections', 'library_subsections', 'item_subsections', 'series_subsections')
        columns = {table: [row[1] for row in copy.execute('PRAGMA table_info(' + table + ')')] for table in tables}
        before = {table: copy.execute('SELECT * FROM ' + table + ' ORDER BY rowid').fetchall() for table in tables}
    app = Reel(data)
    try:
        for table in tables:
            actual = [tuple(row) for row in app.db.execute('SELECT ' + ','.join(columns[table]) + ' FROM ' + table + ' ORDER BY rowid')]
            assert actual == before[table], table + ' changed'
        assert app.one('PRAGMA integrity_check')['integrity_check'] == 'ok'
        assert app.one('SELECT COUNT(*) n FROM items WHERE dvd_title<>0')['n'] == 0
        print('PASS DVD migration preserves all existing accounts, sessions, libraries, media, progress and labels exactly.')
        print('PASS Database integrity and default values for existing media.')
    finally:
        app.close()
