"""Check the subsections migration with a disposable synthetic catalogue."""
import pathlib
import contextlib
import sqlite3
import sys
import tempfile
import time

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import Reel
from catalogue_fixture import legacy_catalogue

with tempfile.TemporaryDirectory(prefix='subsections-migration-') as name:
    data=pathlib.Path(name).resolve()
    assert data.parent == pathlib.Path(tempfile.gettempdir()).resolve()
    legacy_catalogue(data, 'subsections')
    with contextlib.closing(sqlite3.connect(data / 'reel.db')) as copy:
        tables=('users','libraries','items','progress')
        before={table:copy.execute('SELECT * FROM '+table+' ORDER BY rowid').fetchall() for table in tables}
    app=Reel(data)
    try:
        for table in tables:
            assert [tuple(row) for row in app.db.execute('SELECT * FROM '+table+' ORDER BY rowid')]==before[table],table+' changed during migration'
        assert app.db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        user=app.one('SELECT id AS user_id FROM users LIMIT 1')
        started=time.perf_counter()
        movies=app.list_items(user,{'kind':'movies','subsection':'non-kids'})
        shows=app.series({'subsection':'non-kids'})
        assert not app.list_items(user,{'subsection':'kids'})['total']
        print('PASS Synthetic database migration preserves all accounts, libraries, items, and progress exactly.')
        print('PASS Database integrity check. Non-kids browse:',movies['total'],'movies,',len(shows),'series; query time:',round(time.perf_counter()-started,3),'seconds.')
    finally:
        app.close()
