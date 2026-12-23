"""Exercise subsection migration, filtering, authorization, and real scan persistence.

Metadata probing is stubbed so this test needs no external media or FFmpeg.
Use --serve to review the same disposable fixture in a browser on the printed port.
"""
import json
import pathlib
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server import Reel, Server, digest, password_hash

PASSWORD = secrets.token_urlsafe(24)


def request(base, path, token='admin-token', data=None, csrf='admin-csrf'):
    headers = {'Cookie': 'reel_session=' + token}
    if data is not None:
        headers.update({'Content-Type': 'application/json', 'X-Reel-Request': '1', 'X-Reel-CSRF': csrf})
    req = urllib.request.Request(base + path, headers=headers, data=None if data is None else json.dumps(data).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


def scan(app):
    app.scan()
    deadline = time.monotonic() + 10
    while app.scan_state['running'] and time.monotonic() < deadline:
        time.sleep(.01)
    assert not app.scan_state['running'] and not app.scan_state['errors'], app.scan_state


def fixture(folder):
    data = folder / 'data'
    data.mkdir()
    # An existing database without any subsection tables must migrate in place.
    with sqlite3.connect(data / 'reel.db') as db:
        db.execute('CREATE TABLE users(id TEXT PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,password TEXT NOT NULL,admin INTEGER NOT NULL DEFAULT 0)')
        db.execute('INSERT INTO users VALUES (?,?,?,1)', ('admin', 'reel-test', password_hash(PASSWORD)))
        db.execute('INSERT INTO users VALUES (?,?,?,0)', ('viewer', 'viewer-test', password_hash(PASSWORD)))
    db.close()
    app = Reel(data)
    app.probe = lambda path: {'format': {'duration': '1200'}, 'streams': [{'codec_type': 'video', 'codec_name': 'h264', 'width': 1280, 'height': 720}]}
    app._artwork = lambda *args: None
    libraries = {}
    for kind, names in [('movies', ['Moonlight Adventure', 'Evening Detective'] + [f'Movie {i:02}' for i in range(52)]), ('tv', ['Forest Friends S01E01', 'Forest Friends S01E02', 'City Stories S01E01']), ('music', [])]:
        media = folder / kind
        media.mkdir()
        for name in names:
            (media / (name + '.mp4')).write_bytes(b'test media')
        libraries[kind] = app.add_library(kind.title(), str(media), kind)
    scan(app)
    for user in ('admin', 'viewer'):
        app.write('INSERT INTO sessions VALUES (?,?,?,?)', (digest(user + '-token'), user, user + '-csrf', time.time() + 3600))
    return app, libraries


def verify(app, libraries, base, folder):
    checks = 0

    def check(condition, name):
        nonlocal checks
        assert condition, name
        checks += 1
        print('PASS', name, flush=True)

    def get(path):
        status, result = request(base, path)
        assert status == 200, result
        return result

    def post(path, data):
        status, result = request(base, path, data=data)
        assert status == 200, result
        return result

    movie = get('/api/items?search=Moonlight')['items'][0]['id']
    episode = get('/api/items?series=Forest+Friends')['items'][0]['id']
    movie_url = '/api/admin/items/' + movie + '/subsection'
    series_url = '/api/admin/items/' + episode + '/subsection'
    library_url = '/api/admin/libraries/' + str(libraries['movies']) + '/subsection'
    check(get('/api/items?subsection=kids')['total'] == 0, 'Migration starts existing titles in Non-kids')
    check(get('/api/items?kind=movies&subsection=non-kids')['total'] == 54, 'All existing movies remain available')
    check(len(get('/api/subsections')) == 2, 'Subsections are discoverable')
    app.write('INSERT INTO progress(user_id,item_id,position,favorite) VALUES (?,?,?,?)', ('admin', movie, 90, 1))
    check(get('/api/items?kind=movies&minutesLeft=19&limit=1')['total']==1,'Only the resumed 20-minute movie fits in 19 minutes')
    check(get('/api/items?kind=movies&minutesLeft=18')['total']==0,'Remaining time is not rounded down')
    check(request(base,'/api/items?kind=movies&minutesLeft=19',token='viewer-token')[1]['total']==0,'Each evening uses the current viewer progress')
    post(movie_url, {'subsection': 'kids'})
    check(get('/api/items?kind=movies&subsection=kids&search=Moonlight')['total'] == 1, 'Kids search finds the labeled movie')
    check(get('/api/items?kind=movies&subsection=non-kids&search=Moonlight')['total'] == 0, 'Non-kids search excludes kids movies')
    check(get('/api/items/' + movie + '/next?continuous=1')['item'] is None, 'Autoplay stops when no other movie shares the subsection')
    first = get('/api/items?kind=movies&subsection=non-kids&limit=48')
    second = get('/api/items?kind=movies&subsection=non-kids&limit=48&offset=48')
    check(first['total'] == 53 and len(first['items']) == 48 and len(second['items']) == 5 and not ({x['id'] for x in first['items']} & {x['id'] for x in second['items']}), 'Filtered pagination has accurate totals and no duplicates')
    post(series_url, {'subsection': 'kids'})
    series = get('/api/series?subsection=kids')
    check(len(series) == 1 and series[0]['series'] == 'Forest Friends' and series[0]['count'] == 2, 'A series label covers every existing episode')
    check(get('/api/items?kind=tv&subsection=non-kids&search=Forest')['total'] == 0, 'TV search respects subsection')
    (folder / 'tv' / 'Forest Friends S01E03.mp4').write_bytes(b'new episode')
    # Force an existing file through metadata refresh as well as scan new content.
    (folder / 'movies' / 'Moonlight Adventure.mp4').write_bytes(b'changed test media')
    scan(app)
    check(get('/api/series?subsection=kids')[0]['count'] == 3, 'New episodes inherit the series label')
    detail = get('/api/items/' + movie)
    check(detail['subsection'] == 'kids' and detail['position'] == 90 and detail['favorite'] == 1, 'Rescans preserve labels, progress, and favorites')
    post(movie_url, {'subsection': 'non-kids'})
    post(library_url, {'subsection': 'kids'})
    check(get('/api/items?kind=movies&subsection=kids')['total'] == 53 and get('/api/items/' + movie)['subsection'] == 'non-kids', 'Library default applies while explicit labels are kept')
    post(movie_url, {'subsection': None})
    check(get('/api/items/' + movie)['subsection'] == 'kids' and get('/api/items/' + movie)['subsection_override'] is None, 'Resetting a label restores its library default')
    post(series_url, {'subsection': None})
    check(get('/api/series?subsection=kids') == [], 'Resetting a series label restores its default')
    extra = folder / 'extra'
    extra.mkdir()
    (extra / 'Forest Friends S02E01.mp4').write_bytes(b'another library')
    extra_id = app.add_library('Extra kids TV', str(extra), 'tv', 'kids')
    scan(app)
    check(get('/api/series?subsection=non-kids')[1]['count'] == 4 and not get('/api/series?subsection=kids'), 'A series split between libraries stays in a single subsection')
    post(series_url, {'subsection': 'kids'})
    check(get('/api/series?subsection=kids')[0]['count'] == 4, 'Explicit series labels apply across libraries')
    last = get('/api/items?series=Forest+Friends')['items'][-1]['id']
    following = get('/api/items/' + last + '/next?continuous=1')['item']
    check(following is None or get('/api/items/' + following['id'])['subsection'] == 'kids', 'TV autoplay cannot jump from Kids to a Non-kids series')
    check(get('/api/items/' + episode + '/next')['item']['series'] == 'Forest Friends', 'Next episode still follows the series')
    for path in (movie_url, series_url, library_url):
        check(request(base, path, token='viewer-token', csrf='viewer-csrf', data={'subsection': 'kids'})[0] == 403, 'Viewer cannot edit ' + path)
        check(request(base, path, csrf='wrong', data={'subsection': 'kids'})[0] == 403, 'CSRF protection for ' + path)
        check(request(base, path, data={'subsection': 'missing'})[0] == 400, 'Unknown subsection rejected for ' + path)
    check(request(base, '/api/items?subsection=invalid')[0] == 400 and request(base, '/api/series?subsection=invalid')[0] == 400, 'Invalid filters fail clearly')
    check(request(base, '/api/subsections', token='bad-token')[0] == 401, 'Browsing requires authentication')
    check(request(base, '/api/admin/libraries/' + str(libraries['music']) + '/subsection', data={'subsection': 'kids'})[0] == 400, 'Audio libraries remain outside video subsections')
    check(request(base, '/api/admin/items/missing/subsection', data={'subsection': 'kids'})[0] == 404, 'Missing titles fail clearly')
    check(get('/api/home')['counts']['movies'] == 54 and get('/api/home')['counts']['shows'] == 2, 'Home counts still include the whole collection')
    check(request(base, '/api/items?subsection=kids', token='viewer-token')[1]['total'] == 58, 'Household accounts see shared labels')
    # The same schema and endpoints can support additional subsections later.
    app.write('INSERT INTO subsections VALUES (?,?,?)', ('documentaries', 'Documentaries', 2))
    post(movie_url, {'subsection': 'documentaries'})
    check(get('/api/items?subsection=documentaries')['total'] == 1, 'Additional categories work without a schema change')
    post(movie_url, {'subsection': 'kids'})
    app.write('DELETE FROM subsections WHERE id=?', ('documentaries',))
    app.write('UPDATE items SET series=? WHERE series=?', ('Forest Friends Renamed', 'Forest Friends'))
    check(get('/api/series?subsection=kids')[0]['count'] == 4, 'Artwork or metadata series renames preserve its manual label')
    app.write('UPDATE items SET series=? WHERE series=?', ('Forest Friends', 'Forest Friends Renamed'))
    print(f'{checks} subsection integration checks passed', flush=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='subsections-') as name:
        folder = pathlib.Path(name).resolve()
        assert folder.parent == pathlib.Path(tempfile.gettempdir()).resolve()
        app, libraries = fixture(folder)
        httpd = Server(('127.0.0.1', 0), app)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        base = f'http://127.0.0.1:{httpd.server_port}'
        try:
            verify(app, libraries, base, folder)
            if '--serve' in sys.argv:
                # Leave a useful mixture in the UI fixture.
                app.set_library_subsection(libraries['movies'], 'non-kids')
                print(f'Review fixture {base}  Users reel-test and viewer-test  Password {PASSWORD}', flush=True)
                while worker.is_alive():
                    worker.join(.5)
        finally:
            httpd.shutdown()
            httpd.server_close()
            app.close()
        # Reopen the same database to confirm persistence and repeatable migration.
        app = Reel(folder / 'data')
        try:
            assert len(app.rows('SELECT * FROM subsections')) == 2
            assert app.series({'subsection': 'kids'})[0]['count'] == 4
            print('PASS Restart preserves labels and migration is idempotent', flush=True)
        finally:
            app.close()
