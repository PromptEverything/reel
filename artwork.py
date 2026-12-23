"""Opt-in TMDB artwork, conservative matching and local, authenticated caching.

No video frames, web scraping, arbitrary URLs or media-file uploads. The only
outbound hosts are TMDB's HTTPS API and image CDN. Credentials stay on the server.
"""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
import pathlib
import re
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree


class ArtworkError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


IMAGE_PATH = re.compile(r'/[A-Za-z0-9_-]{1,200}\.(?:jpg|jpeg|png|webp)\Z')
EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp')
ART_FILE = re.compile(r'[a-f0-9]{64}\.(?:jpg|png|webp)\Z')
MIMES = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}
RELEASE_TAG = re.compile(r'(?i)\b(?:2160p|1080p|720p|480p|4k|bluray|blu[ -]?ray|web[ -]?(?:dl|rip)|brrip|hdrip|dvdrip|hdtv|remux|x26[45]|h[ .]?26[45]|hevc|aac(?:\d+)?|dts)\b')


def lookup_title(value):
    value = re.sub(r'[._]+', ' ', str(value))
    value = re.sub(r'^\s*(?:\[[^\]]+\]\s*)+', '', value)
    value = re.sub(r'(?i)\s+(?:CD|Disc)\s*\d+(?:\[.*)?$', '', value)
    value = RELEASE_TAG.split(value, maxsplit=1)[0]
    return re.sub(r'\s+', ' ', value).strip(' -_[]()')[:300]


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value).casefold() if c.isalnum())

def movie_display_title(title, path):
    disc = re.search(r'(?i)(?:^|[\s._-])(?:CD|Disc)\s*(\d+)', pathlib.Path(path).stem)
    return title + (f' — Disc {disc[1]}' if disc else '')


def series_title(value):
    value = re.sub(r'[._]+', ' ', value).strip()
    match = re.search(r'\s+[\[(]?((?:19|20)\d{2})[\])]?\s*$', value)
    return (lookup_title(value[:match.start()]), match[1]) if match else (lookup_title(value), '')


def image_extension(data):
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if len(data) >= 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    raise ArtworkError(422, 'The poster source did not return a supported image.')


def confident_match(title, year, results, total_pages=1):
    """A popular first result is not evidence of identity. Ambiguity stays visible."""
    if total_pages > 1:
        return None
    exact = {}
    for item in results:
        names = (item.get('title', ''), item.get('original_title', ''), item.get('name', ''), item.get('original_name', ''))
        date = item.get('release_date') or item.get('first_air_date') or ''
        if normalized(title) not in [normalized(n) for n in names if n]:
            continue
        if year and str(year) != date[:4]:
            continue
        if isinstance(item.get('id'), int) and IMAGE_PATH.fullmatch(item.get('poster_path') or ''):
            exact[item['id']] = item
    return next(iter(exact.values())) if len(exact) == 1 else None


class Artwork:
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.network_lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.worker = None
        self.last_request = 0
        self.state = dict(running=False, done=0, total=0, updated=0, review=0, errors=0, message='Ready')
        self.search_cache = {}
        with app.db_lock:
            app.db.executescript('''
                CREATE TABLE IF NOT EXISTS artwork_settings(name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS artwork(
                    item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                    source TEXT NOT NULL DEFAULT 'none', poster TEXT NOT NULL DEFAULT '', backdrop TEXT NOT NULL DEFAULT '',
                    tmdb_id INTEGER, media_type TEXT, matched_title TEXT, matched_year TEXT,
                    locked INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'missing', updated REAL NOT NULL DEFAULT 0
                );
            ''')
            app.db.commit()

    def _valid(self, record, field='poster'):
        return bool(record and ART_FILE.fullmatch(record[field] or '') and (self.app.art / record[field]).is_file())

    def _series_record(self, item):
        if item['kind'] != 'tv':
            return None
        sql = '''SELECT a.* FROM artwork a JOIN items i ON i.id=a.item_id
            WHERE i.library_id=? AND i.series=? AND a.poster<>''
            ORDER BY a.locked DESC, CASE a.source WHEN 'tmdb' THEN 0 ELSE 1 END,
                     a.updated DESC, a.item_id'''
        params = (item['library_id'], item['series'])
        first = self.app.one(sql + ' LIMIT 1', params)
        if not first or self._valid(first):
            return first
        # Only look through the rest when a preferred file has gone missing.
        return next((row for row in self.app.rows(sql, params) if self._valid(row)), None)

    def _copy_record(self, item_id, record):
        self._record(item_id, **{k:v for k,v in record.items() if k not in ('item_id', 'updated')})

    def repair_series_posters(self):
        """Migrate existing libraries on startup, including when the NAS is offline."""
        with self.lock:
            groups = self.app.rows("SELECT MIN(i.id) AS id FROM items i JOIN libraries l ON l.id=i.library_id WHERE l.kind='tv' OR (i.series<>'' AND i.episode>0) GROUP BY i.library_id,i.series")
            for group in groups:
                item = self.app.item(group['id'])
                previous = self._series_record(item)
                if not previous or not (previous['locked'] or previous['source'] == 'tmdb'):
                    continue
                for sibling in self.app.rows('SELECT id FROM items WHERE library_id=? AND series=?', (item['library_id'], item['series'])):
                    existing = self.app.one('SELECT * FROM artwork WHERE item_id=?', (sibling['id'],))
                    if not existing or any(existing[k] != previous[k] for k in ('source','poster','backdrop','locked')):
                        self._copy_record(sibling['id'], previous)

    def start_upgrade(self):
        # Recheck old local-image overrides once, using only an already-enabled provider.
        if self.config()['enabled'] and not self.app.one("SELECT value FROM artwork_settings WHERE name='poster-priority-v2'"):
            self.refresh()

    def config(self):
        row = self.app.one("SELECT value FROM artwork_settings WHERE name='tmdb'")
        return json.loads(row['value']) if row else dict(enabled=False, token='')

    def status(self):
        config = self.config()
        counts = self.app.rows('SELECT a.status, COUNT(*) AS count FROM artwork a JOIN items i ON i.id=a.item_id'+(' WHERE reel_preview(i.path,i.duration)=0' if getattr(self.app,'hide_samples',False) else '')+' GROUP BY a.status')
        return dict(enabled=config['enabled'], configured=bool(config['token']), refresh=dict(self.state),
                    counts={r['status']: r['count'] for r in counts})

    def configure(self, data):
        if type(data.get('enabled')) is not bool:
            raise ArtworkError(400, 'Choose whether online posters are enabled.')
        old = self.config()
        token = data.get('token', '')
        if not isinstance(token, str) or len(token) > 4096 or any(c.isspace() for c in token.strip()):
            raise ArtworkError(400, 'Paste the TMDB API Read Access Token, without the word Bearer.')
        token = token.strip() or old['token']
        if data.get('forget') is True:
            token = ''
        if data['enabled'] and not token:
            raise ArtworkError(400, 'Add your TMDB API Read Access Token first.')
        if data['enabled'] and (token != old['token'] or not old['enabled']):
            self._json('/configuration', token=token)
        config = dict(enabled=data['enabled'], token=token)
        with self.lock:
            self.app.write("INSERT INTO artwork_settings VALUES ('tmdb',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (json.dumps(config),))
            self.search_cache.clear()
        return self.status()

    def _fetch(self, url, *, token='', maximum=10 * 1024 * 1024):
        headers = {'User-Agent': 'ReelMedia/2.1.1', 'Accept': 'application/json' if token else 'image/jpeg,image/png,image/webp'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        # The caller constructs both fixed HTTPS hosts; redirects cannot forward tokens.
        with self.network_lock:
            self.app.closed.wait(max(0, .26 - (time.monotonic() - self.last_request)))
            if self.app.closed.is_set():
                raise ArtworkError(503, 'Reel is shutting down.')
            self.last_request = time.monotonic()
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
                    if int(response.headers.get('Content-Length', '0')) > maximum:
                        raise ArtworkError(502, 'The poster provider returned an oversized response.')
                    data = response.read(maximum + 1)
                    if len(data) > maximum:
                        raise ArtworkError(502, 'The poster provider returned an oversized response.')
                    return data
            except urllib.error.HTTPError as error:
                if error.code in (401, 403):
                    raise ArtworkError(502, 'TMDB rejected the token. Check the API Read Access Token in Server settings.') from None
                if error.code == 429:
                    raise ArtworkError(503, 'TMDB is busy. Try refreshing posters again later.') from None
                raise ArtworkError(502, 'TMDB could not supply that artwork. Try again later.') from None
            except (OSError, ValueError):
                raise ArtworkError(502, 'Cannot reach TMDB. Check the Windows server’s internet connection.') from None

    def _json(self, endpoint, params=None, token=None):
        token = self.config()['token'] if token is None else token
        if not token:
            raise ArtworkError(400, 'Set up online posters in Server settings first.')
        url = 'https://api.themoviedb.org/3' + endpoint
        if params:
            url += '?' + urllib.parse.urlencode(params)
        try:
            value = json.loads(self._fetch(url, token=token, maximum=2 * 1024 * 1024))
        except (ValueError, UnicodeDecodeError):
            raise ArtworkError(502, 'TMDB returned an unreadable response.') from None
        if not isinstance(value, dict):
            raise ArtworkError(502, 'TMDB returned an unreadable response.')
        return value

    def image(self, path, size='w500'):
        if not isinstance(path, str) or not IMAGE_PATH.fullmatch(path) or size not in ('w185', 'w500', 'w780'):
            raise ArtworkError(400, 'Invalid TMDB image reference.')
        data = self._fetch('https://image.tmdb.org/t/p/' + size + path)
        extension = image_extension(data)
        return data, extension

    def _store(self, data):
        extension = image_extension(data)
        name = hashlib.sha256(data).hexdigest() + extension
        output = self.app.art / name
        if not output.exists():
            temp = output.with_suffix(extension + '.tmp')
            temp.write_bytes(data)
            os.replace(temp, output)
        return name

    def _record(self, item_id, **values):
        values = dict(item_id=item_id, updated=time.time(), **values)
        columns = ','.join(values)
        updates = ','.join(k + '=excluded.' + k for k in values if k != 'item_id')
        self.app.write(f'INSERT INTO artwork({columns}) VALUES ({",".join("?" for _ in values)}) ON CONFLICT(item_id) DO UPDATE SET {updates}', tuple(values.values()))

    def movie_art(self, parts, selected_id):
        """Resolve one collection together, preserving per-part status if no poster works."""
        ids = [part['id'] for part in parts]
        if not ids:
            return {}
        records = self.app.rows('SELECT * FROM artwork WHERE item_id IN ('+','.join('?' for _ in ids)+') ORDER BY locked DESC,updated DESC,item_id', ids)
        best = next((record for record in records if self._valid(record)), None)
        if best:
            return dict.fromkeys([*ids, selected_id], best)
        by_id = {record['item_id']: record for record in records}
        return {key: by_id.get(key) for key in ids}

    def _effective(self, item_id, movie_art=None, *, item=None, series_art=None):
        item = item or self.app.item(item_id)
        if item['kind'] == 'tv':
            # Share the preferred record within this page, never the episode URL.
            key = (item['library_id'], item['series'])
            if series_art is None:
                series_art = {}
            if key not in series_art:
                series_art[key] = self._series_record(item)
            if series_art[key]:
                return series_art[key]
        if movie_art is None and self.app.movie_identity(item):
            movie_art = self.movie_art(self.app.movie_parts(item), item_id)
        if movie_art is not None and item_id in movie_art:
            return movie_art[item_id]
        return self.app.one('SELECT * FROM artwork WHERE item_id=?', (item_id,))

    def public(self, item_id, movie_art=None, *, item=None, series_art=None):
        row = self._effective(item_id, movie_art, item=item, series_art=series_art)
        result = dict(image=None, backdrop=None, artworkSource='none', artworkStatus='missing')
        if row:
            result.update(artworkSource=row['source'], artworkStatus=row['status'])
            for field, key in [('poster', 'image'), ('backdrop', 'backdrop')]:
                if self._valid(row, field):
                    result[key] = '/api/art/' + item_id + ('/backdrop' if field == 'backdrop' else '') + '?v=' + row[field][:16]
        return result

    def file(self, item_id, backdrop=False):
        row = self._effective(item_id)
        name = row['backdrop' if backdrop else 'poster'] if row else ''
        if not ART_FILE.fullmatch(name):
            raise ArtworkError(404, 'Poster unavailable.')
        path = self.app.art / name
        return path, MIMES[path.suffix]

    def _local(self, item):
        path = pathlib.Path(item.get('dvd_source') or item['path'])
        root = pathlib.Path(item['root']).resolve()
        candidates = []
        if item['kind'] in ('audiobooks','music'):
            candidates.extend(path.parent/(path.stem+base+ext) for base in ('-cover','-poster','') for ext in EXTENSIONS)
            if path.parent.resolve()!=root:
                candidates.extend(path.parent/(base+ext) for base in ('cover','folder','poster') for ext in EXTENSIONS)
        elif item['kind'] == 'movies':
            # File-specific posters win. A shared Movies/poster.jpg must not
            # become the artwork for every unrelated movie in that folder.
            bases = (path.stem + '-poster', path.stem + '.poster') + (() if self.config()['enabled'] else (path.stem,))
            for base in bases:
                candidates.extend(path.parent / (base + ext) for ext in EXTENSIONS)
            if path.parent.resolve() != root:
                try:
                    media = [p for p in path.parent.iterdir() if p.suffix.lower() in self.app.video_extensions]
                except OSError:
                    media = []
                if len(media) == 1:
                    names = ('poster', 'cover') + (() if self.config()['enabled'] else ('folder',))
                    candidates.extend(path.parent / (base + ext) for base in names for ext in EXTENSIONS)
        else:
            folder = path.parent
            if re.fullmatch(r'(?i)(season[ ._-]*\d+|specials)', folder.name):
                folder = folder.parent
            if folder.resolve() != root:
                candidates.extend(folder / (base + ext) for base in ('poster', 'cover') for ext in EXTENSIONS)
        for candidate in candidates:
            try:
                if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > 10 * 1024 * 1024:
                    continue
                candidate.resolve(strict=True).relative_to(root)
                return self._store(candidate.read_bytes())
            except (OSError, ValueError, ArtworkError):
                continue
        return ''

    def identity(self, item):
        if item['kind'] == 'movies':
            identity = self.app.movie_identity(item)
            if identity:return identity['title'], identity['year'], 'movie'
            return lookup_title(item.get('dvd_disc') or item['title']), item['year'] or '', 'movie'
        series, year = series_title(item['series'])
        # Episode air dates are not series premiere dates.
        path = pathlib.Path(item.get('dvd_source') or item['path']).parent
        if re.fullmatch(r'(?i)(season[ ._-]*\d+|specials)', path.name):
            path = path.parent
        folder_title, folder_year = series_title(path.name)
        if not year and normalized(folder_title) == normalized(series):
            year = folder_year
        nfo = path / 'tvshow.nfo'
        try:
            nfo.resolve(strict=True).relative_to(pathlib.Path(item['root']).resolve(strict=True))
            if not nfo.is_symlink() and nfo.stat().st_size < 1024 * 1024:
                xml = ElementTree.fromstring(nfo.read_bytes())
                series, title_year = series_title(xml.findtext('title') or series)
                year = (xml.findtext('year') or title_year or year)[:4]
        except (OSError, ValueError, ElementTree.ParseError):
            pass
        return series, year if re.fullmatch(r'\d{4}', year) else '', 'tv'

    def search(self, item, query=None, year=None, media_type=None):
        if item['kind'] in ('audiobooks','music'):raise ArtworkError(400,'Audio uses embedded covers or cover.jpg beside the files.')
        title, found_year, kind = self.identity(item)
        if media_type in ('movie', 'tv'):kind = media_type
        query = lookup_title(query if query is not None else title)
        year = str(year if year is not None else found_year)
        if not query or len(query) > 300 or year and not re.fullmatch(r'(19|20)\d{2}', year):
            raise ArtworkError(400, 'Enter a title and an optional four-digit release year.')
        if not self.config()['enabled']:
            raise ArtworkError(400, 'Enable online posters in Server settings first.')
        key = (kind, query, year)
        cached = self.search_cache.get(key)
        if cached and time.time() - cached[0] < 300:
            return cached[1]
        params = dict(query=query, include_adult='false', language='en-US', page=1)
        if year:
            params['primary_release_year' if kind == 'movie' else 'first_air_date_year'] = year
        result = self._json('/search/' + kind, params)
        if len(self.search_cache) >= 200:
            self.search_cache.clear()
        self.search_cache[key] = (time.time(), result)
        return result

    def candidates(self, item, query, year):
        result = self.search(item, query, year)
        candidates = []
        results = [(self.identity(item)[2], entry) for entry in result.get('results', [])[:20]]
        if self.app.movie_identity(item):
            television = self.search(item, query, year, 'tv')
            results += [('tv', entry) for entry in television.get('results', [])[:20]]
        for media_type, entry in results:
            poster = entry.get('poster_path') or ''
            if not isinstance(entry.get('id'), int) or not IMAGE_PATH.fullmatch(poster):
                continue
            candidates.append(dict(id=entry['id'], mediaType=media_type, title=entry.get('title') or entry.get('name') or '',
                                   year=(entry.get('release_date') or entry.get('first_air_date') or '')[:4],
                                   image='/api/admin/artwork/preview?path=' + urllib.parse.quote(poster, safe=''),
                                   overview=(entry.get('overview') or '')[:350]))
        return dict(results=candidates, more=result.get('total_pages', 1) > 1)

    def _apply(self, item, entry, kind, locked=False):
        data, _ = self.image(entry.get('poster_path'))
        poster = self._store(data)
        backdrop = ''
        if IMAGE_PATH.fullmatch(entry.get('backdrop_path') or ''):
            with contextlib.suppress(ArtworkError):
                backdrop = self._store(self.image(entry['backdrop_path'], 'w780')[0])
        values = dict(source='tmdb', poster=poster, backdrop=backdrop, tmdb_id=entry['id'], media_type=kind,
                      matched_title=entry.get('title') or entry.get('name') or '',
                      matched_year=(entry.get('release_date') or entry.get('first_air_date') or '')[:4], locked=int(locked), status='ready')
        self._record(item['id'], **values)
        if kind == 'movie' and not item.get('dvd_title'):
            title = movie_display_title(values['matched_title'],item['path'])
            self.app.write('UPDATE items SET title=?,year=? WHERE id=?', (title, values['matched_year'], item['id']))
        if kind == 'tv' and item['kind'] == 'tv':
            # A manual show match applies to that series, without changing episode data.
            for sibling in self.app.rows('SELECT id FROM items WHERE library_id=? AND series=? AND id<>?', (item['library_id'], item['series'], item['id'])):
                prior = self.app.one('SELECT locked FROM artwork WHERE item_id=?', (sibling['id'],))
                if locked or not prior or not prior['locked']:
                    self._record(sibling['id'], **values)
            if values['matched_title']:
                # Also records the old name, so episodes added later join the renamed show.
                self.app.rename_series(item['library_id'], item['series'], values['matched_title'])

    def choose(self, item, tmdb_id, media_type=None):
        if item['kind'] in ('audiobooks','music'):raise ArtworkError(400,'Audio uses embedded covers or cover.jpg beside the files.')
        if type(tmdb_id) is not int or not 0 < tmdb_id < 1000000000:
            raise ArtworkError(400, 'Choose a title from the search results.')
        if not self.config()['enabled']:
            raise ArtworkError(400, 'Enable online posters in Server settings first.')
        kind = 'movie' if item['kind'] == 'movies' else 'tv'
        if media_type is not None:
            if media_type not in ('movie','tv') or media_type!=kind and not self.app.movie_identity(item):
                raise ArtworkError(400, 'Choose a supported poster type.')
            kind = media_type
        # Never trust poster URLs or metadata submitted by the browser.
        with self.lock:
            entry = self._json('/' + kind + '/' + str(tmdb_id), {'language': 'en-US'})
            if entry.get('id') != tmdb_id:
                raise ArtworkError(502, 'TMDB returned a different title. Please search again.')
            self._apply(item, entry, kind, locked=True)
        return self.public(item['id'])

    def refresh_item(self, item, force=False):
        with self.lock:
            previous = self.app.one('SELECT * FROM artwork WHERE item_id=?', (item['id'],))
            if item['kind'] in ('audiobooks','music'):
                if self._valid(previous) and not force:return 'ready'
                local=self._local(item)
                cover_stream=next((s for s in json.loads(item['streams']) if s.get('codec_type')=='video' and s.get('disposition',{}).get('attached_pic')),None)
                if not local and cover_stream and self.app.ffmpeg:
                    try:
                        source=self.app.media_path(item)
                        result=subprocess.run([self.app.ffmpeg,'-v','error','-nostdin','-protocol_whitelist','file,pipe','-i',str(source),'-map','0:'+str(cover_stream['index']),'-frames:v','1','-vf','scale=600:-2','-f','image2pipe','-c:v','mjpeg','pipe:1'],capture_output=True,timeout=20,creationflags=0x08000000 if os.name=='nt' else 0)
                        if result.returncode==0 and len(result.stdout)<=10*1024*1024:local=self._store(result.stdout)
                    except (OSError,subprocess.SubprocessError,ArtworkError):pass
                if not local and self._valid(previous):return 'ready'
                self._record(item['id'],source='local' if local else 'none',poster=local,backdrop='',tmdb_id=None,media_type='audiobook' if item['kind']=='audiobooks' else 'music',matched_title=None,matched_year=None,locked=0,status='ready' if local else 'missing')
                return 'ready' if local else 'missing'
            # A series owns its poster. New episodes inherit an existing choice.
            shared = self._series_record(item)
            if shared and (shared['locked'] or shared['source'] == 'tmdb'):
                if not previous or previous['poster'] != shared['poster'] or previous['source'] != shared['source']:
                    self._copy_record(item['id'], shared)
                    previous = self.app.one('SELECT * FROM artwork WHERE item_id=?', (item['id'],))
            if self._valid(previous) and previous['locked']:
                return 'ready'
            if self._valid(previous) and previous['source'] == 'tmdb' and not force:
                return 'ready'
            if self._valid(previous) and not pathlib.Path(item['path']).is_file():
                return 'ready'
            enabled = self.config()['enabled']
            # Downloaded posters win over folder art, including on later scans.
            if not enabled and self._valid(previous) and previous['source'] == 'tmdb':
                return 'ready'
            if enabled and previous and previous['status'] in ('review', 'missing') and not force and time.time() - previous['updated'] < 86400:
                return previous['status']
            if enabled:
                title, year, kind = self.identity(item)
                result = self.search(item)
                match = confident_match(title, year, result.get('results', []), result.get('total_pages', 1))
                if match:
                    self._apply(item, match, kind)
                    return 'ready'
            if self._valid(previous) and previous['source'] == 'tmdb':
                return 'review'
            local = self._local(item)
            if local:
                self._record(item['id'], source='local', poster=local, backdrop='', tmdb_id=None,
                             media_type=None, matched_title=None, matched_year=None, locked=0, status='ready')
                return 'ready'
            status = 'review' if enabled else 'missing'
            self._record(item['id'], source='none', poster='', backdrop='', tmdb_id=None,
                         media_type=None, matched_title=None, matched_year=None, locked=0, status=status)
            return status

    def refresh(self):
        if not self.refresh_lock.acquire(blocking=False):
            return False
        self.state = dict(running=True, done=0, total=0, updated=0, review=0, errors=0, message='Refreshing posters…')
        def run():
            try:
                items = self.app.rows("SELECT i.*,CASE WHEN i.series<>'' AND i.episode>0 THEN 'tv' ELSE l.kind END AS kind,l.path AS root FROM items i JOIN libraries l ON l.id=i.library_id"+(' WHERE reel_preview(i.path,i.duration)=0' if getattr(self.app,'hide_samples',False) else ''))
                self.state['total'] = len(items)
                failures = 0
                series_done = set()
                for item in items:
                    if self.app.closed.is_set():
                        break
                    try:
                        series_key = (item['library_id'], item['series']) if item['kind'] == 'tv' else None
                        if series_key in series_done:
                            self.state['done'] += 1
                            self.state['updated'] += 1
                            continue
                        outcome = self.refresh_item(item, force=True)
                        if outcome == 'ready' and series_key:
                            record = self.app.one('SELECT source FROM artwork WHERE item_id=?', (item['id'],))
                            if record and record['source'] == 'tmdb':series_done.add(series_key)
                        self.state['updated' if outcome == 'ready' else 'review'] += 1
                        failures = 0
                    except ArtworkError as error:
                        self.state['errors'] += 1
                        self.state['message'] = error.message
                        failures += 1
                        if failures >= 3:
                            self.state['message'] += ' Refresh stopped; existing posters are safe.'
                            break
                    self.state['done'] += 1
                if not self.state['errors']:
                    self.state['message'] = f"Posters refreshed. {self.state['updated']} ready; {self.state['review']} need a poster or a manual match."
                    if not self.app.closed.is_set():
                        self.app.write("INSERT OR REPLACE INTO artwork_settings VALUES ('poster-priority-v2','done')")
            except Exception:
                self.state['errors'] += 1
                self.state['message'] = 'Poster refresh stopped. Try again after checking the server.'
            finally:
                self.state['running'] = False
                self.refresh_lock.release()
        self.worker = threading.Thread(target=run, name='reel-posters', daemon=True)
        self.worker.start()
        return True
