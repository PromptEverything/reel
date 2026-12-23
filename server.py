#!/usr/bin/env python3
"""Reel Media: an independent, local-first media server. Python 3.11+, FFmpeg/ffprobe.
No Plex/Jellyfin/Emby service, SDK, database, or account is used.
"""
from __future__ import annotations
import argparse, collections, contextlib, hashlib, hmac, http.cookies, ipaddress, itertools
import gzip, io, json, logging, math, mimetypes, os, pathlib, re, secrets, shutil, signal
import socket, sqlite3, ssl, subprocess, sys, threading, time, urllib.parse, webbrowser

if __name__ == '__main__':
    # The isolated Windows runtime omits the script directory.
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import dvd
from casting import Casting
from playback_connect import PlaybackConnect
from media_analysis import Analysis
from offline_media import OfflineMedia
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from xml.etree import ElementTree
from artwork import Artwork, ArtworkError, lookup_title, normalized, movie_display_title
from network_policy import (allowed_networks, read_network_config, validate_network_config,
                            runtime_snapshot, write_runtime, remove_runtime, assert_network_start_allowed)

VERSION = '2.8.2'
ROOT = pathlib.Path(__file__).resolve().parent
VIDEO_EXT = {'.mp4','.m4v','.mkv','.avi','.mov','.webm','.ts','.m2ts','.mpg','.mpeg','.wmv','.vob'}
AUDIO_EXT = {'.mp3','.m4a','.m4b','.aac','.flac','.ogg','.opus','.wav','.aiff','.aif','.wma'}
MEDIA_FORMATS = 'mov,matroska,webm,avi,mpeg,mpegts,asf,mp3,aac,flac,ogg,wav,aiff'
AUDIO_MIME = {'.mp3':'audio/mpeg','.m4a':'audio/mp4','.m4b':'audio/mp4','.aac':'audio/aac','.flac':'audio/flac','.ogg':'audio/ogg','.opus':'audio/ogg','.wav':'audio/wav','.aiff':'audio/aiff','.aif':'audio/aiff','.wma':'audio/x-ms-wma'}
LOG = logging.getLogger('reel')
SESSION_SECONDS = 7*86400  # Idle limit: a session renews while it is used.
# A conversion pauses once it is this many 4-second segments past the furthest one any
# player has fetched (a paused viewer), and continues when the player catches up.
HLS_SUSPEND_LEAD = 20
HLS_RESUME_LEAD = 12
HLS_START_BURST = 10  # Seconds converted at full speed before real-time pacing, for a faster start.
ITEM_KIND = "CASE WHEN l.kind='audiobooks' THEN 'audiobooks' WHEN i.series<>'' AND i.episode>0 THEN 'tv' ELSE l.kind END"

# Series labels are shared across libraries, like the existing series browser.
# If no label is set, the earliest library containing the series supplies its default.
SERIES_LIBRARY = "COALESCE((SELECT si.library_id FROM items si JOIN libraries sl ON sl.id=si.library_id WHERE si.series=i.series COLLATE NOCASE AND (sl.kind='tv' OR (sl.kind='movies' AND si.episode>0)) ORDER BY si.library_id,si.id LIMIT 1),i.library_id)"
SUBSECTION_DEFAULT = "COALESCE((SELECT ls.subsection FROM library_subsections ls WHERE ls.library_id=CASE WHEN ("+ITEM_KIND+")='tv' THEN "+SERIES_LIBRARY+" ELSE i.library_id END),'non-kids')"
SUBSECTION_OVERRIDE = "CASE WHEN ("+ITEM_KIND+")='tv' THEN (SELECT ss.subsection FROM series_subsections ss WHERE ss.series=i.series COLLATE NOCASE) ELSE (SELECT its.subsection FROM item_subsections its WHERE its.item_id=i.id) END"
ITEM_SUBSECTION = "CASE WHEN ("+ITEM_KIND+") IN ('movies','tv') THEN COALESCE("+SUBSECTION_OVERRIDE+","+SUBSECTION_DEFAULT+") ELSE NULL END"

def is_short_preview(path, duration):
    return bool(0 < (duration or 0) <= 180 and re.search(r'(?i)(?:^|[\\/\s._\-\[\]])(?:samples?\d*|trailers?)(?:$|[\\/\s._\-\[\]])', str(path)))

def movie_search_title(source,root):
    if not source:return ''
    try:
        identity=dvd.movie_collection(source,root)
        return identity['title']+' '+identity['year']
    except ValueError:return ''

class APIError(Exception):
    def __init__(self, status, message): self.status, self.message = status, message

def finite(value, default=0):
    try:
        result=float(value)
        return result if math.isfinite(result) else default
    except (TypeError,ValueError): return default

PRIVATE_NAME_SUFFIXES=('.nord','.local','.lan','.home','.internal','.home.arpa','.localhost')
def private_host(value):
    """Whether a Host header names this server by IP address, or by a name only a private
    network can resolve: a single label ("mediapc", "localhost") or a non-public suffix."""
    host=value.strip().lower()
    if host.startswith('['):host=host[1:].partition(']')[0]
    elif host.count(':')==1:host=host.partition(':')[0]
    try:ipaddress.ip_address(host);return True
    except ValueError:pass
    host=host.rstrip('.')
    return bool(re.fullmatch(r'[a-z0-9_-]+(?:\.[a-z0-9_-]+)*',host)) and ('.' not in host or host.endswith(PRIVATE_NAME_SUFFIXES))

def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def json_bytes(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False).encode()

def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600000).hex()
def valid_password(password):
    if not isinstance(password,str) or not 12 <= len(password) <= 256: raise APIError(400,'Use a password between 12 and 256 characters.')
def clean_title(text): return re.sub(r'\s+',' ',re.sub(r'[._]+',' ',text)).strip(' -')

def audiobook_info(path,library,probe):
    tags={str(k).lower():str(v) for k,v in probe.get('format',{}).get('tags',{}).items()}
    title=tags.get('title') or clean_title(path.stem)
    book=tags.get('album') or (clean_title(path.parent.name) if path.parent!=pathlib.Path(library['path']) else title)
    author=tags.get('album_artist') or tags.get('artist') or tags.get('composer') or ''
    track=re.search(r'\d+',tags.get('track','')) or re.search(r'(?i)(?:^|chapter[ ._-]*|part[ ._-]*)(\d+)',path.stem)
    disc=re.search(r'\d+',tags.get('disc',''))
    order=(int(disc[0]) if disc else 0)*10000+(int(track[1] if track.lastindex else track[0]) if track else 0)
    chapters=[]
    for index,chapter in enumerate(probe.get('chapters',[])):
        start=finite(chapter.get('start_time'));end=finite(chapter.get('end_time'))
        if end>start>=0:chapters.append({'title':str(chapter.get('tags',{}).get('title') or f'Chapter {index+1}')[:300],'start':start,'end':end})
    return dict(title=title[:300],series='',season=0,episode=0,year=tags.get('date','')[:4],overview=(tags.get('description') or tags.get('comment') or '')[:5000],book=book[:300],author=author[:300],book_key=digest(str(library['id'])+'|'+os.path.normcase(str(path.parent))+'|'+book.casefold()+'|'+author.casefold())[:32],track=order,chapters=json.dumps(chapters))

def music_info(path,library,probe):
    tags={str(k).lower():str(v) for k,v in probe.get('format',{}).get('tags',{}).items()}
    fallback=re.sub(r'^[a-f0-9]{16}-','',path.stem) if pathlib.Path(library['path']).name=='music-uploads' else path.stem
    title=tags.get('title') or clean_title(fallback)
    album=tags.get('album') or (clean_title(path.parent.name) if path.parent!=pathlib.Path(library['path']) else '')
    artist=tags.get('album_artist') or tags.get('artist') or ''
    track=re.search(r'\d+',tags.get('track',''))
    disc=re.search(r'\d+',tags.get('disc',''))
    order=(int(disc[0]) if disc else 0)*10000+(int(track[0]) if track else 0)
    return dict(title=title[:300],series='',season=0,episode=0,year=tags.get('date','')[:4],overview='',book=album[:300],author=artist[:300],book_key=digest(str(library['id'])+'|'+album.casefold()+'|'+artist.casefold())[:32],track=order,chapters='[]')

def episode_title(text):
    """An episode's own name, from what follows its code. lookup_title trims brackets at both
    ends, so half of a pair that belongs to the name is put back: "(It Won't Stop) Raining"."""
    plain=clean_title(text);title=lookup_title(plain);at=plain.find(title) if title else -1
    if at<0:return title
    depth=low=0
    for character in title:
        depth+=(character=='(')-(character==')');low=min(low,depth)
    return ('(' if low<0 and plain[:at].endswith('(') else '')+title+(')' if depth>low and plain[at+len(title):].startswith(')') else '')

def title_info(path, kind):
    stem=path.stem; title=clean_title(stem); series='';season=episode=0;year='';overview='';genres=[]
    folder=clean_title(path.parent.parent.name if re.match(r'(?i)season\s*\d+',path.parent.name) else path.parent.name) if kind=='tv' else ''
    match=re.search(r'(?i)(.*?)[ ._-]+s(\d{1,3})e(\d{1,4})(.*)',stem) or re.search(r'(?i)(.*?)[ ._-]+(\d{1,3})x(\d{1,4})(.*)',stem)
    # In a TV library the show's folder names the series, so a file may begin with its episode
    # code: "S01E02.mkv", "1x02 - Title.mkv". Movie libraries keep titles such as "12x09".
    if not match and kind=='tv':match=re.match(r'(?i)()s(\d{1,3})e(\d{1,4})(?!\d)(.*)',stem) or re.match(r'(?i)()(\d{1,2})x(\d{1,3})(?!\d)(.*)',stem)
    # The season and the episode may also be written apart: "Show_S01_E02 Title", "S1.E2 - Title".
    if not match and kind=='tv':match=re.search(r'(?i)(.*?)[ ._-]+s(\d{1,3})[ ._-]+e(\d{1,4})(?!\d)(.*)',stem) or re.match(r'(?i)()s(\d{1,3})[ ._-]+e(\d{1,4})(?!\d)(.*)',stem)
    if match:
        kind='tv'
        series=clean_title(match[1]) or folder;season=int(match[2]);episode=int(match[3]);title=episode_title(match[4]) or f'Episode {episode}'
    elif kind=='tv': series=folder
    years=[m for m in re.finditer(r'\b((?:19|20)\d{2})\b',title) if m.start()>0 and int(m[1])<=time.localtime().tm_year+2]
    y=years[-1] if years else None
    if y and kind=='movies':year=y[1];title=title[:y.start()].strip(' ()[]-') or title
    if kind=='movies':title=lookup_title(title)
    for nfo in [path.with_suffix('.nfo'),path.parent/('movie.nfo' if kind=='movies' else 'episode.nfo')]:
        try:
            if nfo.stat().st_size>1024*1024:continue
            xml=ElementTree.fromstring(nfo.read_bytes())
            title=xml.findtext('title') or title;year=xml.findtext('year') or year;overview=xml.findtext('plot') or ''
            genres=[node.text[:100] for node in xml.findall('genre') if node.text][:20]
            if kind=='tv':
                season=int(xml.findtext('season') or season);episode=int(xml.findtext('episode') or episode)
                series=xml.findtext('showtitle') or series
            break
        except (OSError,ValueError,ElementTree.ParseError):pass
    return dict(title=title[:300],series=series[:300],season=season,episode=episode,year=str(year)[:4],overview=overview[:5000],genres=json.dumps(genres))

def preferred_audio(audio):
    """Prefer tagged English; keep source order and absolute stream indices."""
    return next((s for s in audio if (s.get('tags',{}).get('language') or '').strip().lower().replace('_','-').split('-')[0] in ('eng','en')),audio[0] if audio else None)

def newest_segment(folder):
    """Number of the newest finished HLS segment (FFmpeg writes *.ts.tmp, then renames)."""
    newest=-1
    with contextlib.suppress(OSError):
        for entry in os.scandir(folder):
            name=entry.name
            if len(name)==9 and name.endswith('.ts') and name[:6].isdigit():newest=max(newest,int(name[:6]))
    return newest

_suspend_api=None
def suspend_process(process,suspended):
    """Pause or continue a running conversion without ending it. Returns True on success."""
    global _suspend_api
    if process.poll() is not None:return False
    if os.name!='nt':
        os.kill(process.pid,signal.SIGSTOP if suspended else signal.SIGCONT);return True
    import ctypes
    if _suspend_api is None:
        kernel,ntdll=ctypes.WinDLL('kernel32'),ctypes.WinDLL('ntdll')
        kernel.OpenProcess.restype=ctypes.c_void_p;kernel.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32]
        kernel.CloseHandle.argtypes=[ctypes.c_void_p]
        for name in ('NtSuspendProcess','NtResumeProcess'):getattr(ntdll,name).argtypes=[ctypes.c_void_p];getattr(ntdll,name).restype=ctypes.c_long
        _suspend_api=(kernel,ntdll)
    kernel,ntdll=_suspend_api
    handle=kernel.OpenProcess(0x0800,False,process.pid)  # PROCESS_SUSPEND_RESUME
    if not handle:return False
    try:return (ntdll.NtSuspendProcess if suspended else ntdll.NtResumeProcess)(handle)==0
    finally:kernel.CloseHandle(handle)

from video_encoder import VideoEncoder
from household_health import Health
from library_doctor import LibraryDoctor
from screen_pairing import ScreenPairing, phone_origin

class Reel:
    def __init__(self, data, ffmpeg=None, ffprobe=None):
        self.data=pathlib.Path(data).resolve();self.data.mkdir(parents=True,exist_ok=True)
        self.cache=self.data/'cache';self.cache.mkdir(exist_ok=True)
        self.art=self.data/'art';self.art.mkdir(exist_ok=True)
        self.ffmpeg=ffmpeg or shutil.which('ffmpeg');self.ffprobe=ffprobe or shutil.which('ffprobe')
        self.db_lock=threading.RLock();self.auth_lock=threading.RLock();self.job_lock=threading.RLock();self.scan_lock=threading.Lock()
        self.db=sqlite3.connect(self.data/'reel.db',check_same_thread=False)
        self.db.row_factory=sqlite3.Row
        self.catalogue_pages=collections.OrderedDict()
        self.db.create_function('reel_preview',2,is_short_preview,deterministic=True)
        self.db.create_function('reel_movie_title',2,movie_search_title,deterministic=True)
        try:self.hide_samples=bool(json.loads((self.data/'catalogue-settings.json').read_text()).get('hide_samples',False))
        except (OSError,ValueError,AttributeError):self.hide_samples=False
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL');self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,password TEXT NOT NULL,admin INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT REFERENCES users(id) ON DELETE CASCADE,csrf TEXT NOT NULL,expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS libraries(id INTEGER PRIMARY KEY,name TEXT NOT NULL,path TEXT UNIQUE NOT NULL,kind TEXT NOT NULL,last_scan REAL DEFAULT 0,error TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,library_id INTEGER REFERENCES libraries(id) ON DELETE CASCADE,path TEXT UNIQUE NOT NULL,title TEXT,series TEXT,season INTEGER,episode INTEGER,year TEXT,overview TEXT,duration REAL,video TEXT,audio TEXT,container TEXT,width INTEGER,height INTEGER,streams TEXT,mtime REAL,size INTEGER,added REAL,unavailable INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS item_library ON items(library_id);
        CREATE INDEX IF NOT EXISTS item_title ON items(title COLLATE NOCASE);
        CREATE INDEX IF NOT EXISTS item_sequence ON items(library_id,series,season,episode,id);
        CREATE TABLE IF NOT EXISTS progress(user_id TEXT REFERENCES users(id) ON DELETE CASCADE,item_id TEXT REFERENCES items(id) ON DELETE CASCADE,position REAL DEFAULT 0,updated REAL DEFAULT 0,watched INTEGER DEFAULT 0,favorite INTEGER DEFAULT 0,PRIMARY KEY(user_id,item_id));
        CREATE TABLE IF NOT EXISTS subsections(id TEXT PRIMARY KEY,name TEXT NOT NULL,sort_order INTEGER NOT NULL DEFAULT 0);
        INSERT OR IGNORE INTO subsections VALUES ('kids','Kids',0),('non-kids','Non-kids',1);
        CREATE TABLE IF NOT EXISTS library_subsections(library_id INTEGER PRIMARY KEY REFERENCES libraries(id) ON DELETE CASCADE,subsection TEXT NOT NULL REFERENCES subsections(id));
        CREATE TABLE IF NOT EXISTS item_subsections(item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,subsection TEXT NOT NULL REFERENCES subsections(id));
        CREATE TABLE IF NOT EXISTS series_subsections(series TEXT PRIMARY KEY COLLATE NOCASE,subsection TEXT NOT NULL REFERENCES subsections(id));
        CREATE INDEX IF NOT EXISTS item_series_subsection ON items(series COLLATE NOCASE,library_id,id);
        CREATE TABLE IF NOT EXISTS dvd_scans(source TEXT PRIMARY KEY,mtime REAL,size INTEGER,warning TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS series_aliases(library_id INTEGER NOT NULL REFERENCES libraries(id) ON DELETE CASCADE,alias TEXT NOT NULL,series TEXT NOT NULL,PRIMARY KEY(library_id,alias));
        CREATE TRIGGER IF NOT EXISTS preserve_series_subsection AFTER UPDATE OF series ON items
        WHEN OLD.series<>NEW.series AND NEW.series<>'' BEGIN
            INSERT OR IGNORE INTO series_subsections(series,subsection)
            SELECT NEW.series,subsection FROM series_subsections WHERE series=OLD.series COLLATE NOCASE;
        END;
        ''');self.db.commit()
        columns={row[1] for row in self.db.execute('PRAGMA table_info(items)')}
        for name,definition in [('book',"TEXT DEFAULT ''"),('author',"TEXT DEFAULT ''"),('book_key',"TEXT DEFAULT ''"),('track','INTEGER DEFAULT 0'),('chapters',"TEXT DEFAULT '[]'"),('genres',"TEXT DEFAULT '[]'"),('dvd_source',"TEXT DEFAULT ''"),('dvd_title','INTEGER DEFAULT 0'),('dvd_disc',"TEXT DEFAULT ''")]:
            if name not in columns:self.db.execute('ALTER TABLE items ADD COLUMN '+name+' '+definition)
        self.db.commit()
        self.encoder=VideoEncoder(self.ffmpeg)
        self.casting=Casting(self,APIError)
        self.setup_key_path=self.data/'setup-key.txt'
        if not self.setup_key_path.exists():
            self.setup_key_path.write_text(secrets.token_urlsafe(32));
            with contextlib.suppress(OSError):self.setup_key_path.chmod(0o600)
        self.setup_key=self.setup_key_path.read_text().strip()
        self.scan_state={'running':False,'count':0,'message':'Ready','errors':[]};self.jobs={};self.attempts={}
        self.closed=threading.Event();self.scan_again=threading.Event();self.httpd=None
        self.activity_lock=threading.RLock();self.activity={}
        self.video_extensions=VIDEO_EXT | {'.iso'}
        self._dvd_tools_ready=None
        self.artwork=Artwork(self)
        self._track_catalogue_changes()
        self.doctor=LibraryDoctor(self,APIError)
        self.pairing=ScreenPairing(self,APIError)
        self.artwork.repair_series_posters()
        # Only application-owned temporary transcodes are removed at startup.
        for p in self.cache.glob('job-*'):
            if p.is_dir():shutil.rmtree(p,ignore_errors=True)
        self.reaper=threading.Thread(target=self._reap,daemon=True);self.reaper.start()
        self.connect=PlaybackConnect(APIError)
        self.analysis=Analysis(self)
        self.downloads=OfflineMedia(self,APIError,preferred_audio)
        self.health=Health(self,APIError)
        self.artwork.start_upgrade()
    def rows(self, sql, params=()):
        with self.db_lock:return [dict(r) for r in self.db.execute(sql,params).fetchall()]
    def one(self,sql,params=()):
        rows=self.rows(sql,params);return rows[0] if rows else None
    def write(self,sql,params=()):
        with self.db_lock:
            cursor=self.db.execute(sql,params);self.db.commit();return cursor.lastrowid
    def setup_required(self):return not self.one('SELECT id FROM users LIMIT 1')
    def change_password(self,user_id,password,*,current='',viewer_reset=False):
        with self.auth_lock:
            account=self.one('SELECT admin,password FROM users WHERE id=?',(user_id,))
            if not account:raise APIError(404,'Account not found.')
            if viewer_reset:
                if account['admin']:raise APIError(400,'Choose a viewer account to reset.')
            elif not hmac.compare_digest(account['password'],password_hash(current,account['password'].split(':')[0])):
                raise APIError(401,'The current password is incorrect.')
            valid_password(password)
            encoded=password_hash(password)
            with self.db_lock,self.db:
                if self.db.execute('UPDATE users SET password=? WHERE id=?',(encoded,user_id)).rowcount!=1:
                    raise APIError(404,'Account not found.')
                self.db.execute('DELETE FROM sessions WHERE user_id=?',(user_id,))
            with self.job_lock:
                for key,job in list(self.jobs.items()):
                    if job['user']==user_id:self.stop_job(key)
    def session(self,token):
        if not token:return None
        now=time.time()
        user=self.one('SELECT s.*,u.name,u.admin FROM sessions s JOIN users u ON u.id=s.user_id WHERE token=? AND expires>?',(digest(token),now))
        # Sliding expiry keeps devices in regular use (TVs especially) signed in.
        # Renew at most once a day so streaming requests do not each write.
        if user and user['expires']<now+SESSION_SECONDS-86400:
            user['expires']=now+SESSION_SECONDS;user['renewed']=True
            self.write('UPDATE sessions SET expires=? WHERE token=? AND expires>?',(user['expires'],user['token'],now))
        return user
    def report_activity(self,user,data,agent):
        client=data.get('clientId');sequence=data.get('sequence');state=data.get('state')
        if not isinstance(client,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',client):raise APIError(400,'Invalid device identifier.')
        if type(sequence) is not int or sequence<0 or sequence>9007199254740991:raise APIError(400,'Invalid activity sequence.')
        if state not in ('playing','paused','stopped'):raise APIError(400,'Invalid playback state.')
        key=(user['token'],client);now=time.time()
        item_id=data.get('itemId')
        if state!='stopped':
            if not isinstance(item_id,str):raise APIError(400,'Choose a media item.')
            self.item(item_id)
        kind=data.get('device')
        if kind not in ('roku','lg','web') and not (kind=='android' and 'Android' in agent):kind='web'
        if kind=='roku':device='Roku TV'
        elif kind=='lg':device='LG TV'
        elif kind=='android':device='Android phone or tablet'
        else:
            system='Windows' if 'Windows' in agent else 'Mac' if 'Macintosh' in agent else 'iPhone' if 'iPhone' in agent else 'iPad' if 'iPad' in agent else 'Android' if 'Android' in agent else 'Linux' if 'Linux' in agent else 'device'
            browser='Edge' if 'Edg/' in agent else 'Chrome' if 'Chrome/' in agent else 'Firefox' if 'Firefox/' in agent else 'Safari' if 'Safari/' in agent else 'Browser'
            device=browser+' on '+system
        with self.activity_lock:
            for activity_key,row in list(self.activity.items()):
                if now-row['updated']>45:self.activity.pop(activity_key,None)
            old=self.activity.get(key)
            if old and sequence<=old['sequence']:return {'ok':True}
            if not old and sum(activity_key[0]==user['token'] for activity_key in self.activity)>=32:
                raise APIError(429,'Too many active device reports.')
            self.activity[key]=dict(userId=user['user_id'],itemId=item_id,device=device,state=state,updated=now,sequence=sequence)
        return {'ok':True}
    def current_activity(self,user):
        now=time.time();result=[]
        with self.activity_lock:
            for key,row in list(self.activity.items()):
                if now-row['updated']>45:
                    self.activity.pop(key,None);continue
                if row['state']=='stopped':continue
                if not user['admin'] and row['userId']!=user['user_id']:continue
                media=self.one('SELECT i.title,i.series,l.kind,u.name AS username FROM items i JOIN libraries l ON l.id=i.library_id JOIN users u ON u.id=? WHERE i.id=?',(row['userId'],row['itemId']))
                if not media or not self.one('SELECT token FROM sessions WHERE token=? AND expires>?',(key[0],now)):
                    self.activity.pop(key,None);continue
                result.append(dict(device=row['device'],user=media['username'],title=media['title'],series=media['series'],kind=media['kind'],state=row['state'],updated=row['updated']))
        return sorted(result,key=lambda row:row['updated'],reverse=True)
    def login(self,name,password,address):
        # Serialize credential verification and session creation with password changes.
        with self.auth_lock:
            now=time.time();recent=[entry for entry in self.attempts.get(address,[]) if entry[0]>now-60]
            if len(recent)>=8:raise APIError(429,'Too many sign-in attempts. Wait a minute and try again.')
            name=name if isinstance(name,str) and len(name)<=60 else ''
            password=password if isinstance(password,str) and len(password)<=256 else ''
            user=self.one('SELECT * FROM users WHERE name=?',(name,))
            # Each attempt is counted before it is checked, with the account it was aimed at.
            recent.append((now,user['id'] if user else ''));self.attempts[address]=recent
            if len(self.attempts)>2048:
                self.attempts=dict(sorted(self.attempts.items(),key=lambda pair:pair[1][-1][0],reverse=True)[:2048])
            salt=user['password'].split(':')[0] if user else '0'*32
            check=password_hash(password,salt)
            if not user or not hmac.compare_digest(check,user['password']):raise APIError(401,'The username or password is incorrect.')
            result=self.new_session(user)
            # A sign-in forgives that account's own attempts only. Guesses at other accounts
            # from this address still count, so signing in cannot be used to keep guessing.
            remaining=[entry for entry in recent if entry[1]!=user['id']]
            if remaining:self.attempts[address]=remaining
            else:self.attempts.pop(address,None)
            return result
    def new_session(self,user):
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24);now=time.time()
        with self.auth_lock,self.db_lock,self.db:
            self.db.execute('DELETE FROM sessions WHERE expires<?',(now,))
            self.db.execute('DELETE FROM sessions WHERE token IN (SELECT token FROM sessions WHERE user_id=? ORDER BY expires DESC LIMIT -1 OFFSET 9)',(user['id'],))
            self.db.execute('INSERT INTO sessions VALUES (?,?,?,?)',(digest(token),user['id'],csrf,now+SESSION_SECONDS))
        return token,dict(id=user['id'],name=user['name'],admin=bool(user['admin']),csrf=csrf)
    def add_library(self,name,path,kind,subsection=None):
        if kind not in ('movies','tv','audiobooks','music') or not isinstance(name,str) or not name.strip():raise APIError(400,'Choose a name and a Movies, TV shows, Audiobooks, or Music library type.')
        self.validate_subsection(subsection,allow_default=True)
        root=pathlib.Path(str(path)).expanduser()
        if not root.is_absolute():raise APIError(400,'Use an absolute folder path or a Windows NAS UNC path.')
        try:
            root=root.resolve(strict=True)
            if not root.is_dir():raise OSError()
            with os.scandir(root) as entries:next(entries,None)
        except OSError:raise APIError(400,'That folder is not readable. Open the NAS share in Windows File Explorer first.')
        try:
            with self.db_lock,self.db:
                # A title is identified by its file path, so it can belong to one library only: a
                # folder inside another library of the same media would index nothing and stay empty.
                family=('movies','tv') if kind in ('movies','tv') else ('audiobooks','music')
                for other in self.db.execute('SELECT name,path,kind FROM libraries').fetchall():
                    existing=pathlib.Path(other['path'])
                    if other['kind'] in family and existing!=root and (existing in root.parents or root in existing.parents):
                        raise APIError(409,'That folder overlaps your “'+other['name']+'” library, so its titles could appear in only one of them. Choose a folder outside it.')
                library_id=self.db.execute('INSERT INTO libraries(name,path,kind) VALUES (?,?,?)',(name.strip()[:100],str(root),kind)).lastrowid
                if subsection and kind in ('movies','tv'):self.db.execute('INSERT INTO library_subsections VALUES (?,?)',(library_id,subsection))
            return library_id
        except sqlite3.IntegrityError:raise APIError(409,'That folder is already in your library.')
    def subsections(self):
        return self.rows('SELECT id,name FROM subsections ORDER BY sort_order,id')
    def validate_subsection(self,value,allow_default=False):
        if value is None and allow_default:return
        if not isinstance(value,str) or not self.one('SELECT id FROM subsections WHERE id=?',(value,)):
            raise APIError(400,'Choose a valid subsection.')
    def set_library_subsection(self,library_id,subsection):
        self.validate_subsection(subsection)
        with self.db_lock,self.db:
            library=self.one('SELECT * FROM libraries WHERE id=?',(library_id,))
            if not library:raise APIError(404,'Library not found.')
            if library['kind'] not in ('movies','tv'):raise APIError(400,'Subsections are available for Movies and TV shows.')
            self.db.execute('INSERT INTO library_subsections VALUES (?,?) ON CONFLICT(library_id) DO UPDATE SET subsection=excluded.subsection',(library_id,subsection))
        return {'ok':True,'subsection':subsection}
    def set_item_subsection(self,item_id,subsection):
        self.validate_subsection(subsection,allow_default=True)
        with self.db_lock,self.db:
            item=self.item(item_id)
            if item['kind'] not in ('movies','tv'):raise APIError(400,'Subsections are available for Movies and TV shows.')
            table,key,value=('series_subsections','series',item['series']) if item['kind']=='tv' else ('item_subsections','item_id',item_id)
            values=[row['id'] for row in self.movie_parts(item)] if self.movie_identity(item) else [value]
            for value in values:
                if subsection is None:self.db.execute(f'DELETE FROM {table} WHERE {key}=?',(value,))
                else:self.db.execute(f'INSERT INTO {table} VALUES (?,?) ON CONFLICT({key}) DO UPDATE SET subsection=excluded.subsection',(value,subsection))
        return {'ok':True}
    def subsection_filter(self,query,where,params):
        if query.get('subsection'):
            self.validate_subsection(query['subsection'])
            where.append('('+ITEM_SUBSECTION+')=?');params.append(query['subsection'])
    def series(self,query):
        where=["("+ITEM_KIND+")='tv'",self.catalogue_filter()];params=[]
        self.subsection_filter(query,where,params)
        rows=self.rows('SELECT MIN(i.id) AS id,i.series,COUNT(*) AS count,MAX(i.year) AS year,'+ITEM_SUBSECTION+' AS subsection FROM items i JOIN libraries l ON l.id=i.library_id WHERE '+' AND '.join(where)+' GROUP BY i.series COLLATE NOCASE ORDER BY i.series COLLATE NOCASE',params)
        for row in rows:row.update(self.artwork.public(row['id']))
        return rows
    def probe(self,path):
        if not self.ffprobe:raise APIError(503,'FFprobe is missing. Set --ffprobe or add it to PATH.')
        result=subprocess.run([self.ffprobe,'-v','error','-format_whitelist',MEDIA_FORMATS,'-protocol_whitelist','file,pipe','-show_entries','format=duration:format_tags:chapter=start_time,end_time:chapter_tags=title:stream=index,codec_name,codec_type,width,height,pix_fmt,color_transfer,color_primaries,color_space:stream_tags=language:stream_disposition=attached_pic','-of','json',str(path)],capture_output=True,timeout=30,creationflags=0x08000000 if os.name=='nt' else 0)
        if result.returncode:raise ValueError('Cannot read media format')
        return json.loads(result.stdout)
    def dvd_tools_ready(self):
        if self._dvd_tools_ready is None:
            self._dvd_tools_ready=False
            try:
                for tool in (self.ffmpeg,self.ffprobe):
                    if not tool:return False
                    result=subprocess.run([tool,'-hide_banner','-demuxers'],capture_output=True,timeout=10,creationflags=0x08000000 if os.name=='nt' else 0)
                    if result.returncode or not re.search(rb'\bD\s+dvdvideo\s',result.stdout):return False
                self._dvd_tools_ready=True
            except (OSError,subprocess.SubprocessError):pass
        return self._dvd_tools_ready
    def probe_dvd(self,path,title):
        if not self.dvd_tools_ready():raise dvd.DVDError('DVD playback needs FFmpeg and FFprobe built with dvdvideo support')
        result=subprocess.run([self.ffprobe,'-v','error','-format_whitelist','dvdvideo,mpeg','-protocol_whitelist','file,pipe',*dvd.input_args(path,title),'-show_entries','format=duration:stream=index,codec_name,codec_type,width,height,pix_fmt,field_order,sample_aspect_ratio,display_aspect_ratio:stream_tags=language:stream_disposition=attached_pic','-of','json'],capture_output=True,timeout=30,creationflags=0x08000000 if os.name=='nt' else 0)
        if result.returncode:raise dvd.DVDError('DVD title could not be read; damaged or encrypted discs are unsupported')
        return json.loads(result.stdout)
    def scan_dvd(self,path,library,seen,warnings):
        source=str(path);existing=self.rows('SELECT * FROM items WHERE library_id=? AND dvd_source=?',(library['id'],source))
        # A failed read must not discard previously indexed titles or progress.
        seen.update(row['id'] for row in existing if not row['unavailable'])
        stamp,size=dvd.fingerprint(path,library['path'])
        cached=self.one('SELECT * FROM dvd_scans WHERE source=?',(source,))
        if cached and cached['mtime']==stamp and cached['size']==size and existing:
            current=[row for row in existing if row['mtime']==stamp and row['size']==size]
            seen.difference_update(row['id'] for row in existing)
            seen.update(row['id'] for row in current)
            self.write('UPDATE items SET unavailable=0 WHERE library_id=? AND dvd_source=? AND mtime=? AND size=?',(library['id'],source,stamp,size))
            if cached['warning']:warnings.append(cached['warning'])
            return
        if not self.dvd_tools_ready():raise dvd.DVDError('DVD playback needs FFmpeg and FFprobe built with dvdvideo support')
        candidates=dvd.titles(path,library['path'])
        # Disc menus/logos/trailers and non-sequential navigation are not episodes.
        candidates=[title for title in candidates if title['duration']>=180 and title['sequential']]
        if not candidates:raise dvd.DVDError('No supported sequential DVD titles of at least three minutes were found')
        disc,series=dvd.names(path,library)
        if series:series=self.canonical_series(library['id'],series)
        old_by_id={row['id']:row for row in existing};prepared=[];failed=[]
        for title in candidates:
            if self.closed.is_set():return
            number=title['number'];virtual=source+f'#reel-dvd-title={number}'
            item_id=digest(os.path.normcase(virtual))[:32];old=old_by_id.get(item_id)
            self.scan_state['message']=f'Reading {disc}, DVD title {number}'
            try:
                probe=self.probe_dvd(path,number);streams=probe.get('streams',[])
                video=next((s for s in streams if s.get('codec_type')=='video'),None)
                if not video:raise dvd.DVDError('No video track')
                audio=next((s for s in streams if s.get('codec_type')=='audio'),{})
                duration=finite(probe.get('format',{}).get('duration'))
                if duration<=0:raise dvd.DVDError('DVD title has no duration')
                prepared.append(dict(id=item_id,library_id=library['id'],path=virtual,title=f'{disc} — DVD title {number:02}'[:300],series=old['series'] if old else series,season=0,episode=0,year=old['year'] if old else '',overview='DVD title from '+disc+'. Menus and bitmap DVD subtitles are not available.',duration=duration,video=video.get('codec_name',''),audio=audio.get('codec_name',''),container='.dvd',width=video.get('width',0),height=video.get('height',0),streams=json.dumps(streams),mtime=stamp,size=size,added=old['added'] if old else time.time(),unavailable=0,dvd_source=source,dvd_title=number,dvd_disc=disc))
            except (ValueError,subprocess.SubprocessError) as exc:
                failed.append(number);LOG.warning('Could not read DVD title %s: %s',number,type(exc).__name__)
        if not prepared:raise dvd.DVDError('DVD titles could not be read; damaged or encrypted discs are unsupported')
        warning=(disc+': DVD titles '+', '.join(map(str,failed))+' could not be read') if failed else ''
        # Commit a complete disc together. Existing IDs keep progress and labels.
        with self.db_lock,self.db:
            for values in prepared:
                columns=','.join(values);updates=','.join(k+'=excluded.'+k for k in values if k!='id')
                self.db.execute(f'INSERT INTO items({columns}) VALUES ({",".join("?" for _ in values)}) ON CONFLICT(id) DO UPDATE SET {updates}',tuple(values.values()))
            if not failed:
                seen.difference_update(old_by_id)
                self.db.execute('INSERT INTO dvd_scans VALUES (?,?,?,?) ON CONFLICT(source) DO UPDATE SET mtime=excluded.mtime,size=excluded.size,warning=excluded.warning',(source,stamp,size,warning))
        if warning:warnings.append(warning)
        for values in prepared:
            seen.add(values['id']);self.scan_state['count']+=1
            self._artwork(path,values['id'],values['duration'])
    def scan(self,library_id=None):
        if library_id is not None and (type(library_id) is not int or not 0<library_id<2**63):
            raise APIError(400,'Choose a valid library to rescan.')
        if not self.scan_lock.acquire(blocking=False):
            if library_id is not None:raise APIError(409,'A library scan is already running. Wait for it to finish, then rescan this library.')
            self.scan_again.set();return False
        try:
            libraries=self.rows('SELECT * FROM libraries'+(' WHERE id=?' if library_id is not None else ''),(library_id,) if library_id is not None else ())
            if library_id is not None and not libraries:raise APIError(404,'Library not found. Refresh the server page.')
        except Exception:
            self.scan_lock.release();raise
        self.scan_again.clear()
        label=libraries[0]['name'] if library_id is not None else 'All libraries'
        self.scan_state={'running':True,'count':0,'removed':0,'message':'Scanning '+label+'…','errors':[],'libraryId':library_id}
        def run():
            learned=set()
            try:
                for library in libraries:
                    root=pathlib.Path(library['path']);seen=set();warnings=[];enumeration_errors=[];folder_types={}
                    if not root.is_dir():
                        self.write('UPDATE libraries SET error=? WHERE id=?',('Folder offline or inaccessible',library['id']))
                        self.scan_state['errors'].append(library['name']+': offline');continue
                    def walk_error(error):
                        enumeration_errors.append(error);warnings.append('A folder could not be read')
                    for folder,dirs,files in os.walk(root,followlinks=False,onerror=walk_error):
                        dirs[:]=[d for d in dirs if not d.startswith(('.','@')) and not pathlib.Path(folder,d).is_symlink() and not (hasattr(pathlib.Path(folder,d),'is_junction') and pathlib.Path(folder,d).is_junction())]
                        video_library=library['kind'] in ('tv','movies')
                        dvd_ifo=next((name for name in files if name.upper()=='VIDEO_TS.IFO'),None) if video_library else None
                        if dvd_ifo:
                            try:self.scan_dvd(pathlib.Path(folder,dvd_ifo),library,seen,warnings)
                            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                                if isinstance(exc,OSError):enumeration_errors.append(exc)
                                warnings.append(pathlib.Path(folder).parent.name+': '+str(exc))
                        for name in sorted(files):
                            if self.closed.is_set():return
                            path=pathlib.Path(folder,name)
                            relative=path.relative_to(root)
                            if video_library and len(relative.parts)>1:
                                folder_types.setdefault(relative.parts[0],set()).add(path.suffix.lower())
                            if video_library and path.suffix.lower()=='.iso':
                                try:self.scan_dvd(path,library,seen,warnings)
                                except (OSError,ValueError,subprocess.SubprocessError) as exc:
                                    if isinstance(exc,OSError):enumeration_errors.append(exc)
                                    warnings.append(name+': '+str(exc))
                                continue
                            if dvd_ifo and path.suffix.lower()=='.vob':continue
                            if path.suffix.lower() not in (AUDIO_EXT if library['kind'] in ('audiobooks','music') else VIDEO_EXT) or path.is_symlink():continue
                            item_id=digest(os.path.normcase(str(path)))[:32];seen.add(item_id)
                            self.scan_state['message']='Reading '+name
                            try:
                                stat=path.stat();old=self.one('SELECT * FROM items WHERE id=?',(item_id,))
                                if old and old['mtime']==stat.st_mtime and old['size']==stat.st_size:
                                    self.write('UPDATE items SET unavailable=0 WHERE id=?',(item_id,))
                                    # Upgrade sidecar metadata without re-probing unchanged media.
                                    if library['kind'] not in ('audiobooks','music'):
                                        info=title_info(path,library['kind'])
                                        self.write('UPDATE items SET genres=? WHERE id=?',(info['genres'],item_id))
                                        # Episodes indexed before a leading "S01E02" was understood have no number: give them one.
                                        if library['kind']=='tv' and not old['season'] and not old['episode'] and info['episode']>0:
                                            self.write('UPDATE items SET season=?,episode=?,title=? WHERE id=?',(info['season'],info['episode'],info['title'],item_id))
                                        if old['series'] and info['series']:self.learn_series_alias(library['id'],info['series'],old['series'],learned)
                                    self._artwork(path,item_id,old['duration']);continue
                                probe=self.probe(path);streams=probe.get('streams',[])
                                if self.closed.is_set():return
                                video=next((s for s in streams if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic')),None)
                                audio=next((s for s in streams if s.get('codec_type')=='audio'),{})
                                if library['kind'] in ('audiobooks','music'):
                                    if not audio:continue
                                    video={};info=audiobook_info(path,library,probe) if library['kind']=='audiobooks' else music_info(path,library,probe)
                                else:
                                    if not video:continue
                                    info=title_info(path,library['kind'])
                                duration=finite(probe.get('format',{}).get('duration'))
                                if info['series']:info['series']=self.canonical_series(library['id'],info['series'])
                                elif old and library['kind'] not in ('audiobooks','music'):
                                    matched=self.one("SELECT matched_title,matched_year FROM artwork WHERE item_id=? AND media_type='movie' AND status='ready'",(item_id,))
                                    if matched and matched['matched_title']:
                                        info['title']=movie_display_title(matched['matched_title'],path)
                                        info['year']=matched['matched_year'] or info['year']
                                values=dict(id=item_id,library_id=library['id'],path=str(path),**info,duration=duration,video=video.get('codec_name',''),audio=audio.get('codec_name',''),container=path.suffix.lower(),width=video.get('width',0),height=video.get('height',0),streams=json.dumps(streams),mtime=stat.st_mtime,size=stat.st_size,added=old['added'] if old else time.time(),unavailable=0)
                                columns=','.join(values);updates=','.join(k+'=excluded.'+k for k in values if k!='id')
                                self.write(f'INSERT INTO items({columns}) VALUES ({",".join("?" for _ in values)}) ON CONFLICT(id) DO UPDATE SET {updates}',tuple(values.values()))
                                self.scan_state['count']+=1
                                self._artwork(path,item_id,duration)
                            except (OSError,ValueError,subprocess.SubprocessError,APIError) as exc:
                                if isinstance(exc,OSError):enumeration_errors.append(exc)
                                warnings.append(name+': unreadable media');LOG.warning('Skipping media file during scan: %s',type(exc).__name__)
                    if self.closed.is_set():return
                    if not enumeration_errors:
                        try:
                            # Recheck the root in case the NAS disconnected during the walk.
                            with os.scandir(root) as entries:next(entries,None)
                        except OSError as exc:walk_error(exc)
                    if not enumeration_errors:
                        # Only a complete, readable directory walk can confirm removed files.
                        # Keep their metadata so returning files recover their posters and progress.
                        with self.db_lock:
                            available={r['id'] for r in self.db.execute('SELECT id FROM items WHERE library_id=? AND unavailable=0',(library['id'],))}
                            self.scan_state['removed']+=len(available-seen)
                            self.db.execute('UPDATE items SET unavailable=1 WHERE library_id=?',(library['id'],))
                            self.db.executemany('UPDATE items SET unavailable=0 WHERE id=?',[(x,) for x in seen]);self.db.commit()
                    for name,extensions in folder_types.items():
                        if not extensions & (VIDEO_EXT | {'.iso','.ifo'}) and extensions & {'.nfo','.torrent'}:
                            warnings.append(name+(': torrent reference only; add the actual video files' if '.torrent' in extensions else ': metadata only; no video files found'))
                    self.write('UPDATE libraries SET last_scan=?,error=? WHERE id=?',(time.time(),'; '.join(warnings[:4]),library['id']))
                    self.scan_state['errors'].extend(warnings[:4])
                self.scan_state['message']=label+(': scan finished with warnings. See the library details.' if self.scan_state['errors'] else ': scan complete')
                if self.scan_state['removed']:self.scan_state['message']+=' · '+str(self.scan_state['removed'])+' removed from library'
            except Exception:
                LOG.exception('Library scan failed');self.scan_state['message']='Scan stopped. Check server logs.'
            finally:
                self.scan_state['running']=False;self.scan_lock.release()
                if self.scan_again.is_set() and not self.closed.is_set():self.scan()
        threading.Thread(target=run,daemon=True).start();return True
    def _index_series(self):
        # Keep the index connection-local. Existing databases and external
        # writers need no migration or custom SQLite function.
        version,known=self.db.execute('''SELECT data_version,(SELECT version FROM scan_version)
            FROM pragma_data_version''').fetchone()
        if version==known:return
        # Changes made through other connections bypass our temporary triggers.
        # A savepoint also works inside an existing scanner transaction.
        self.db.execute('SAVEPOINT rebuild_names')
        try:
            self.db.execute('DELETE FROM scan_names')
            self.db.execute('''INSERT INTO scan_names
                SELECT library_id,series_key(series),series FROM
                (SELECT DISTINCT library_id,series FROM items WHERE series<>'' AND library_id IS NOT NULL)''')
            self.db.execute('DELETE FROM scan_version')
            self.db.execute('INSERT INTO scan_version VALUES(?)',(version,))
        except Exception:
            self.db.execute('ROLLBACK TO rebuild_names')
            raise
        finally:
            self.db.execute('RELEASE rebuild_names')

    def canonical_series(self,library_id,title):
        key=normalized(title)
        # A poster match may have renamed this show; new episodes still carry the file/folder name.
        alias=self.one('SELECT series FROM series_aliases WHERE library_id=? AND alias=?',(library_id,key)) if key else None
        if alias:return alias['series']
        with self.db_lock:
            self._index_series()
            # Check live membership through item_sequence so a deleted or
            # renamed series cannot be resurrected by a remembered spelling.
            matches=self.db.execute('''SELECT n.series FROM scan_names n
                WHERE n.library_id=? AND n.key=? AND EXISTS (
                    SELECT 1 FROM items WHERE library_id=n.library_id AND series=n.series
                ) LIMIT 2''',(library_id,key)).fetchall()
            if not matches:return title
            if len(matches)==1:return matches[0][0]
        # Preserve the existing tie-break for distinct spellings of the same key.
        for row in self.rows("SELECT DISTINCT series FROM items WHERE library_id=? AND series<>'' ORDER BY id",(library_id,)):
            if normalized(row['series'])==key:return row['series']
        return title
    def rename_series(self,library_id,old,new):
        """Rename a show and remember its old name so episodes added later join it."""
        old_key,new_key=normalized(old),normalized(new)
        with self.db_lock,self.db:
            self.db.execute('UPDATE items SET series=? WHERE library_id=? AND series=?',(new,library_id,old))
            self.db.execute('UPDATE series_aliases SET series=? WHERE library_id=? AND series=?',(new,library_id,old))
            self.db.execute('DELETE FROM series_aliases WHERE library_id=? AND alias=?',(library_id,new_key))
            if old_key and old_key!=new_key:
                self.db.execute('INSERT INTO series_aliases VALUES (?,?,?) ON CONFLICT(library_id,alias) DO UPDATE SET series=excluded.series',(library_id,old_key,new))
    def learn_series_alias(self,library_id,name,series,learned):
        """Recover a rename made before aliases were recorded: an unchanged episode
        whose file name differs from its stored show teaches the mapping, and episodes
        already filed under the file name rejoin that show."""
        key=normalized(name)
        if not key or key==normalized(series) or (library_id,key) in learned:return
        learned.add((library_id,key))
        with self.db_lock,self.db:
            self.db.execute('INSERT OR IGNORE INTO series_aliases VALUES (?,?,?)',(library_id,key,series))
            target=self.db.execute('SELECT series FROM series_aliases WHERE library_id=? AND alias=?',(library_id,key)).fetchone()['series']
            for row in self.db.execute("SELECT DISTINCT series FROM items WHERE library_id=? AND series<>''",(library_id,)).fetchall():
                if row['series']!=target and normalized(row['series'])==key:
                    self.db.execute('UPDATE items SET series=? WHERE library_id=? AND series=?',(target,library_id,row['series']))
    def _artwork(self,path,item_id,duration):
        # Poster failures must never make playable media disappear from a scan.
        if self.hide_samples and is_short_preview(path,duration):return
        try:self.artwork.refresh_item(self.item(item_id))
        except (ArtworkError,OSError):LOG.info('Poster lookup unavailable; media scan continues.')
    def upload_music(self,name,source,length):
        filename=pathlib.PurePath(name.replace('\\','/')).name
        filename=re.sub(r'[\x00-\x1f<>:"/\\|?*]','_',filename).strip(' .')
        if not filename or filename in ('.','..') or pathlib.Path(filename).suffix.lower() not in AUDIO_EXT:
            raise APIError(400,'Choose an MP3, M4A, FLAC, OGG, WAV, or other supported audio file.')
        if not 0<length<=512*1024*1024:raise APIError(413,'Music files must be 512 MB or smaller.')
        folder=self.data/'music-uploads';folder.mkdir(exist_ok=True)
        token=secrets.token_hex(8);suffix=pathlib.Path(filename).suffix.lower();target=folder/(token+'-'+pathlib.Path(filename).stem[:160]+suffix);temporary=folder/(token+'.part')
        try:
            with temporary.open('xb') as output:
                remaining=length
                while remaining:
                    block=source.read(min(1024*1024,remaining))
                    if not block:raise APIError(400,'The upload ended early. Try again.')
                    output.write(block);remaining-=len(block)
            try:probe=self.probe(temporary)
            except ValueError:raise APIError(422,'That file is not a supported audio recording.') from None
            if not any(s.get('codec_type')=='audio' for s in probe.get('streams',[])):
                raise APIError(422,'That file contains no playable audio.')
            temporary.replace(target)
        finally:
            with contextlib.suppress(OSError):temporary.unlink()
        library=self.one('SELECT id FROM libraries WHERE path=? AND kind=?',(str(folder),'music'))
        if not library:
            try:library={'id':self.write('INSERT INTO libraries(name,path,kind) VALUES (?,?,?)',('Uploaded music',str(folder),'music'))}
            except sqlite3.IntegrityError:library=self.one('SELECT id FROM libraries WHERE path=? AND kind=?',(str(folder),'music'))
        try:self.scan(library['id'])
        except APIError as error:
            if error.status!=409:raise
            self.scan()
        return {'ok':True,'name':filename}
    def item(self,item_id):
        item=self.one('SELECT i.*,'+ITEM_KIND+' AS kind,l.path AS root,'+ITEM_SUBSECTION+' AS subsection,'+SUBSECTION_OVERRIDE+' AS subsection_override,'+SUBSECTION_DEFAULT+' AS subsection_default FROM items i JOIN libraries l ON l.id=i.library_id WHERE i.id=?',(item_id,))
        if not item:raise APIError(404,'Title not found.')
        return item
    def media_path(self,item):
        path=pathlib.Path(item.get('dvd_source') or item['path'])
        try:
            resolved=path.resolve(strict=True);resolved.relative_to(pathlib.Path(item['root']).resolve(strict=True))
            if not resolved.is_file():raise OSError()
            if item.get('dvd_title'):
                dvd.safe_file(path,item['root'])
                if path.name.upper()=='VIDEO_TS.IFO':dvd.fingerprint(path,item['root'])
            return resolved
        except (OSError,ValueError):raise APIError(503,'This media file is offline or unavailable. Check the NAS connection.')
    def public_item(self,row,movie_art=None,*,series_art=None):
        item={k:row.get(k) for k in ('id','title','series','season','episode','year','overview','duration','video','audio','width','height','kind','position','watched','favorite','unavailable','library_id','book','author','book_key','track')}
        if row.get('kind') in ('movies','tv'):
            for key in ('subsection','subsection_override','subsection_default'):item[key]=row.get(key)
        item.update(self.artwork.public(row['id'], movie_art, item=row, series_art=series_art))
        item['direct']=row['container'] in ('.mp4','.m4v','.mov') and row['video']=='h264' and row['audio'] in ('aac','mp3','') or row['container']=='.webm' and row['video'] in ('vp8','vp9','av1') and row['audio'] in ('opus','vorbis','')
        if item['direct'] and item['kind'] in ('tv','movies') and any(self.encoder.hdr(s) for s in json.loads(row.get('streams') or '[]') if s.get('codec_type')=='video'):
            item['direct']=False
        if row.get('dvd_title'):
            item.update(dvdTitle=row['dvd_title'],dvdDisc=row['dvd_disc'],direct=False)
            identity=self.movie_identity(row)
            if identity:item.update(movieCollection=identity['key'],movieTitle=identity['title'],movieYear=identity['year'])
        if row.get('kind') in ('audiobooks','music'):
            item['mime']=AUDIO_MIME.get(row['container'],'application/octet-stream')
            item['direct']=row['container'] in ('.mp3','.m4a','.m4b','.aac','.flac','.ogg','.opus','.wav')
            item['chapters']=json.loads(row.get('chapters') or '[]')
            if row.get('kind')=='music':item['album']=item['book'];item['artist']=item['author']
        return item
    def movie_identity(self,item):
        if item.get('kind')!='movies' or not item.get('dvd_title'):return None
        root=item.get('root')
        if not root:root=self.one('SELECT path FROM libraries WHERE id=?',(item['library_id'],))['path']
        try:return dvd.movie_collection(item['dvd_source'],root)
        except ValueError:return None
    def _library_dvds(self,library_id,user=None):
        return self.rows('SELECT i.*,l.path AS root,'+ITEM_KIND+' AS kind,'+ITEM_SUBSECTION+' AS subsection,COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,COALESCE(p.favorite,0) AS favorite FROM items i JOIN libraries l ON l.id=i.library_id LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=? WHERE i.library_id=? AND i.dvd_title>0 AND '+self.catalogue_filter(),(user['user_id'] if user else '',library_id))
    def _ordered_movie_parts(self,rows,identity):
        return sorted((row for row in rows if self.movie_identity(row)==identity),key=dvd.movie_order)
    def movie_parts(self,item,user=None):
        identity=self.movie_identity(item)
        if not identity:return []
        return self._ordered_movie_parts(self._library_dvds(item['library_id'],user),identity)
    def _page_movie_groups(self,page,user=None):
        # A search, favorite or resume filter can omit siblings. Scan each
        # library on the page once and retain only the visible collections.
        groups={}
        for group in page:
            row,identity=group[0]
            if identity:groups[(row['library_id'],identity['key'])]=[]
        for library_id in {library for library,_ in groups}:
            parts=self._library_dvds(library_id,user) if user else self._library_dvds(library_id)
            for part in parts:
                identity=self.movie_identity(part)
                if not identity:continue
                key=(library_id,identity['key'])
                if key in groups:groups[key].append(part)
        return groups
    def movie_card(self,rows,resume=False,*,catalogue_group):
        row=rows[0] if resume else min(rows,key=dvd.movie_order)
        identity=self.movie_identity(row)
        parts=self._ordered_movie_parts(catalogue_group,identity)
        item=self.public_item(row,self.artwork.movie_art(parts,row['id']))
        item.update(title=identity['title'],year=identity['year'] or item['year'],moviePartCount=len(parts),dvdTitle=None)
        # A continue-watching card still describes the selected part's progress.
        if not resume:item.update(duration=sum(r['duration'] or 0 for r in parts),position=0,watched=all(r.get('watched') for r in rows),favorite=any(r.get('favorite') for r in rows))
        return item
    def set_favorite(self,user,item,favorite):
        ids=[row['id'] for row in self.movie_parts(item)] if self.movie_identity(item) else [item['id']]
        with self.db_lock,self.db:
            for item_id in ids:
                self.db.execute('INSERT INTO progress(user_id,item_id,favorite) VALUES (?,?,?) ON CONFLICT(user_id,item_id) DO UPDATE SET favorite=excluded.favorite',(user['user_id'],item_id,int(bool(favorite))))
    def catalogue_filter(self):
        return 'i.unavailable=0'+(' AND reel_preview(i.path,i.duration)=0' if self.hide_samples else '')
    def _track_catalogue_changes(self):
        # Connection-local and transactional. Session renewal, TV heartbeats and
        # dialogue indexing write to other tables and should not evict every page.
        tables=('items','libraries','artwork','subsections',
                'library_subsections','item_subsections','series_subsections')
        with self.db:
            self.db.create_function('series_key',1,normalized,deterministic=True)
            self.db.execute('''CREATE TEMP TABLE scan_names(
                library_id INTEGER, key TEXT, series TEXT, PRIMARY KEY(library_id,key,series)
            ) WITHOUT ROWID''')
            for action in ('INSERT','UPDATE OF series,library_id'):
                self.db.execute(f'''CREATE TEMP TRIGGER remember_series_{action.split()[0]}
                    AFTER {action} ON main.items WHEN NEW.series<>'' AND NEW.library_id IS NOT NULL BEGIN
                    INSERT INTO scan_names VALUES(NEW.library_id,series_key(NEW.series),NEW.series)
                    ON CONFLICT DO NOTHING;
                    END''')
            self.db.execute('CREATE TEMP TABLE scan_version(version INTEGER)')
            self.db.execute('CREATE TEMP TABLE catalogue_changes(viewer TEXT PRIMARY KEY,revision INTEGER)')
            self.db.execute("INSERT INTO catalogue_changes VALUES ('',0)")
            for table in tables:
                for action in ('INSERT','UPDATE','DELETE'):
                    self.db.execute(f'''CREATE TEMP TRIGGER changed_{table}_{action}
                        AFTER {action} ON main.{table} BEGIN
                        UPDATE catalogue_changes SET revision=revision+1 WHERE viewer='';
                        END''')
            # A playing screen saves progress every ten seconds. Only its own
            # account's shelves change. Invalidate both owners on reassignment.
            for action,owner in [('INSERT','NEW'),('UPDATE','NEW'),('DELETE','OLD')]:
                self.db.execute(f'''CREATE TEMP TRIGGER progress_{action}
                    AFTER {action} ON main.progress BEGIN
                    INSERT INTO catalogue_changes VALUES ({owner}.user_id,1)
                    ON CONFLICT(viewer) DO UPDATE SET revision=revision+1;
                    END''')
            self.db.execute('''CREATE TEMP TRIGGER progress_owner AFTER UPDATE OF user_id ON main.progress
                WHEN OLD.user_id<>NEW.user_id BEGIN
                UPDATE catalogue_changes SET revision=revision+1 WHERE viewer='';
                END''')

    def _catalogue_revision(self,viewer):
        # SQLite's data_version detects commits from other connections only.
        local=self.db.execute("SELECT SUM(revision) FROM catalogue_changes WHERE viewer IN ('',?)",(viewer,)).fetchone()[0]
        return local,self.db.execute('PRAGMA data_version').fetchone()[0],self.hide_samples

    def catalogue_json(self,user,path,query):
        """Reuse only immutable response bodies. Every request still authenticates."""
        viewer=user['user_id']
        key=(viewer,path,tuple(sorted(query.items())))
        with self.db_lock:
            revision=self._catalogue_revision(viewer)
            hit=self.catalogue_pages.get(key)
            if hit and hit[0]==revision and hit[1]>time.monotonic():
                self.catalogue_pages.move_to_end(key)
                return hit[2]

        # Rendering can touch the filesystem. Don't hold up progress or other users.
        if path=='/api/home':value=self.home(user)
        elif path=='/api/items':value=self.list_items(user,query)
        elif path=='/api/series':value=self.series(query)
        elif path=='/api/books':value=self.books(user)
        else:raise ValueError('Unknown catalogue page')
        body=json_bytes(value)
        # Bound memory and the lifetime of references to externally removed artwork.
        if len(body)<=256*1024:
            with self.db_lock:
                if revision==self._catalogue_revision(viewer):
                    self.catalogue_pages[key]=(revision,time.monotonic()+30,body)
                    self.catalogue_pages.move_to_end(key)
                    if len(self.catalogue_pages)>32:self.catalogue_pages.popitem(last=False)
        return body

    def next_item(self,user,item,query):
        # Use the same authenticated catalogue and per-account progress as browse.
        # No server paths, other profiles' progress, or artwork credentials leave here.
        params=[user['user_id'],item['kind'],item['id']];subsection_where=''
        if item['kind'] in ('movies','tv'):
            subsection_where=' AND ('+ITEM_SUBSECTION+')=?';params.append(item['subsection'])
        candidates='SELECT i.*,l.path AS root,'+ITEM_KIND+' AS kind,COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,COALESCE(p.favorite,0) AS favorite FROM items i JOIN libraries l ON l.id=i.library_id LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=? WHERE '+self.catalogue_filter()+' AND '+ITEM_KIND+'=? AND i.id<>?'+subsection_where
        continuous=query.get('continuous')=='1'
        recent=[value for value in query.get('exclude','')[:8192].split(',') if re.fullmatch('[a-zA-Z0-9_-]{1,64}',value)][:128]
        if item['kind']=='tv':
            # Seek straight to the next episode. Only recommendations at the end
            # of a series need candidates from the rest of the library.
            sequence=' AND i.library_id=? AND i.series=? AND (i.season,i.episode)>(?,?)'
            if recent:sequence+=' AND i.id NOT IN ('+','.join('?' for _ in recent)+')'
            following=self.one(candidates+sequence+' ORDER BY i.season,i.episode,i.id LIMIT 1',
                [*params,item['library_id'],item['series'],item['season'],item['episode'],*recent])
            if following:return {'item':self.public_item(following),'reason':'sequence'}
            if not continuous:return {'item':None,'reason':'empty'}
        rows=self.rows(candidates,params)
        eligible=[row for row in rows if row['id'] not in recent]
        ordered=[]
        if item['kind']=='audiobooks':
            ordered=sorted((row for row in rows if row['library_id']==item['library_id'] and row['book_key']==item['book_key'] and (row['track'],row['title'].casefold(),row['id'])>(item['track'],item['title'].casefold(),item['id'])),key=lambda row:(row['track'],row['title'].casefold(),row['id']))
        elif self.movie_identity(item):
            own=self.movie_identity(item)
            ordered=sorted((row for row in rows if self.movie_identity(row)==own and dvd.movie_order(row)>dvd.movie_order(item)),key=dvd.movie_order)
        following=next((row for row in ordered if row['id'] not in recent),None)
        reason='sequence'
        if not following and continuous:
            if self.movie_identity(item):
                rows=[row for row in rows if self.movie_identity(row)!=self.movie_identity(item)]
                eligible=[row for row in rows if row['id'] not in recent]
            # Enter a different show/book at its first available episode/part.
            if item['kind'] in ('tv','audiobooks'):
                groups={}
                for row in rows:
                    key=(row['library_id'],row['series']) if item['kind']=='tv' else row['book_key']
                    own=(item['library_id'],item['series']) if item['kind']=='tv' else item['book_key']
                    if key==own:continue
                    order=(row['season'],row['episode'],row['id']) if item['kind']=='tv' else (row['track'],row['title'].casefold(),row['id'])
                    if key not in groups or order<groups[key][0]:groups[key]=(order,row)
                rows=[value[1] for value in groups.values()]
                eligible=[row for row in rows if row['id'] not in recent]
            # Prefer unseen recent candidates; when the pool is small, rotate the
            # least recently played candidate. The current item is never returned.
            pool=eligible or rows
            stop={'the','and','with','from','that','this','their','they','into','when','after','about','have','your','who','for','his','her','its','are','was','but','has','one'}
            def words(row):
                text=(row.get('title') or '')+' '+(row.get('overview') or '')
                return set(re.findall(r'[^\W\d_]{3,}',text.casefold()))-stop
            original=words(item)
            tags={tag.casefold() for tag in json.loads(item.get('genres') or '[]')}
            def score(row):
                candidate=words(row)
                shared=original & candidate;total=len(original | candidate)
                value=12*len(shared)/max(1,total)
                other={tag.casefold() for tag in json.loads(row.get('genres') or '[]')}
                value+=8*len(tags & other)/max(1,len(tags | other))
                if item.get('author') and row.get('author','').casefold()==item['author'].casefold():value+=6
                if item.get('book') and row.get('book','').casefold()==item['book'].casefold():value+=8
                if item.get('duration') and row.get('duration'):value+=2*min(item['duration'],row['duration'])/max(item['duration'],row['duration'])
                if str(item.get('year','')).isdigit() and str(row.get('year','')).isdigit():value+=1/(1+abs(int(item['year'])-int(row['year']))/10)
                return value
            following=max(pool,key=lambda row:((-recent.index(row['id']) if row['id'] in recent else 1),score(row),not row['watched'],row['id'])) if pool else None
            reason='similar'
        return {'item':self.public_item(following) if following else None,'reason':reason if following else 'empty'}
    def _load_card_details(self,rows,*,subsections=False):
        """Fetch streams, chapters and descriptions only for the visible groups."""
        by_id={row['id']:row for row in rows}
        ids=list(by_id)
        fields='i.*'
        if subsections:fields+=','+ITEM_SUBSECTION+' AS subsection'
        for start in range(0,len(ids),500):
            batch=ids[start:start+500]
            sql='SELECT '+fields+' FROM items i JOIN libraries l ON l.id=i.library_id WHERE i.id IN ('+','.join('?' for _ in batch)+')'
            details=self.rows(sql,batch)
            if len(details)!=len(batch):
                raise APIError(409,'The library changed. Please refresh this page.')
            for detail in details:by_id[detail['id']].update(detail)

    @staticmethod
    def movie_fits(parts,seconds):
        # Rewatching a completed title starts from the beginning. Partly
        # watched sets only need the remaining time on their unfinished discs.
        if not parts or any(not row['duration'] or row['duration']<=0 for row in parts):return False
        left=sum(max(0,row['duration']-row['position']) for row in parts if not row['watched'])
        return (left or sum(row['duration'] for row in parts))<=seconds

    def list_items(self,user,query):
        series_art={}
        where=[self.catalogue_filter()];params=[user['user_id']]
        for key,column in [('library','i.library_id'),('series','i.series'),('book','i.book_key'),('kind',ITEM_KIND)]:
            if query.get(key):where.append(column+'=?');params.append(query[key])
        self.subsection_filter(query,where,params)
        if query.get('search'):
            term=query['search'][:200].replace('!','!!').replace('%','!%').replace('_','!_')
            where.append("(i.title LIKE ? ESCAPE '!' OR i.series LIKE ? ESCAPE '!' OR i.book LIKE ? ESCAPE '!' OR i.author LIKE ? ESCAPE '!' OR (l.kind='movies' AND i.dvd_title>0 AND reel_movie_title(i.dvd_source,l.path) LIKE ? ESCAPE '!'))");params += ['%'+term+'%']*5
        if query.get('view')=='continue':where.append('p.position>5 AND p.watched=0 AND i.unavailable=0')
        if query.get('view')=='favorites':where.append('p.favorite=1')
        join='FROM items i JOIN libraries l ON l.id=i.library_id LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=? WHERE '+' AND '.join(where)
        limit=min(100,max(1,int(finite(query.get('limit'),48))));offset=min(10**9,max(0,int(finite(query.get('offset'),0))))
        order='p.updated DESC' if query.get('view')=='continue' else ('i.added DESC,i.title' if query.get('sort')=='recent' else 'i.series COLLATE NOCASE,i.season,i.episode,i.title COLLATE NOCASE')
        if query.get('book'):order='i.track,i.title COLLATE NOCASE,i.id'
        seconds=60*finite(query.get('minutesLeft')) if query.get('kind')=='movies' else 0
        # Group before pagination so a multi-disc movie cannot straddle pages.
        # Keep the existing SQL paging path for all non-movie catalogs.
        if query.get('kind','movies')=='movies' and self.one("SELECT i.id FROM items i JOIN libraries l ON l.id=i.library_id WHERE l.kind='movies' AND i.dvd_title>0 LIMIT 1"):
            rows=self.rows('''SELECT i.id,i.library_id,i.title,i.series,i.season,i.episode,
                i.dvd_title,i.dvd_source,i.duration,l.path AS root,'''+ITEM_KIND+''' AS kind,
                COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,
                COALESCE(p.favorite,0) AS favorite '''+join+' ORDER BY '+order,params)
            groups={}
            for row in rows:
                identity=self.movie_identity(row)
                key=('movie',row['library_id'],identity['key']) if identity else ('item',row['id'])
                groups.setdefault(key,[]).append((row,identity))
            resume=query.get('view')=='continue'
            ordered=list(groups.values())
            complete=query.keys() <= {'kind','library','limit','offset','sort','minutesLeft'}
            if seconds>0:
                siblings={} if complete else self._page_movie_groups(ordered,user)
                def fits(group):
                    row,identity=group[0]
                    parts=siblings.get((row['library_id'],identity['key'])) if identity else None
                    return self.movie_fits(parts or [part for part,_ in group],seconds)
                ordered=[group for group in ordered if fits(group)]
            if query.get('sort')!='recent' and not resume:
                # Sort on the fields each card would show, so only the requested page is built.
                def card_key(group):
                    row,identity=min(group,key=lambda entry:dvd.movie_order(entry[0])) if group[0][1] else group[0]
                    return ((row['series'] or '').casefold(),row['season'] or 0,row['episode'] or 0,(identity['title'] if identity else row['title']).casefold(),row['id'])
                ordered.sort(key=card_key)
            page=ordered[offset:offset+limit]
            self._load_card_details((row for group in page for row,_ in group),subsections=True)
            if seconds<=0:siblings={} if complete else self._page_movie_groups(page)
            cards=[]
            for group in page:
                row,identity=group[0]
                if not identity:
                    cards.append(self.public_item(row,series_art=series_art))
                    continue
                matches=[part for part,_ in group]
                catalogue_group=matches if complete else siblings[(row['library_id'],identity['key'])]
                cards.append(self.movie_card(matches,resume,catalogue_group=catalogue_group))
            return dict(items=cards,total=len(ordered),offset=offset)
        if seconds>0:
            join+=' AND i.duration>0 AND i.duration-CASE WHEN p.watched=0 AND p.position<i.duration THEN p.position ELSE 0 END <= ?'
            params.append(seconds)
        extra={}
        if query.get('kind')=='tv' and query.get('series') and query.get('seasonIndex')=='1':
            # Same visibility and ordering as the paged episode list. Keep gaps
            # as ranges so even a mistaken episode number stays cheap.
            seasons=[]
            offset_in_show=0
            for part in self.rows('SELECT COALESCE(i.season,0) AS season,i.episode,COUNT(*) AS n '+join+
                                  ' GROUP BY COALESCE(i.season,0),i.episode ORDER BY COALESCE(i.season,0),i.episode',params):
                if not seasons or seasons[-1]['season']!=part['season']:
                    seasons.append(dict(season=part['season'],offset=offset_in_show,gaps=[]))
                    previous=0
                number=part['episode'] or 0
                if (part['season'] or 0)>0 and number>previous+1:
                    seasons[-1]['gaps'].append([previous+1,number-1])
                previous=max(previous,number)
                offset_in_show+=part['n']
            extra['seasons']=seasons
            if re.fullmatch(r'[0-9]{1,6}',query.get('season','')):
                join+=' AND COALESCE(i.season,0)=?'
                params.append(int(query['season']))
        total=self.one('SELECT COUNT(*) AS n '+join,params)['n']
        rows=self.rows('SELECT i.*,'+ITEM_KIND+' AS kind,'+ITEM_SUBSECTION+' AS subsection,COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,COALESCE(p.favorite,0) AS favorite '+join+' ORDER BY '+order+' LIMIT ? OFFSET ?',[*params,limit,offset])
        return dict(items=[self.public_item(x,series_art=series_art) for x in rows],total=total,offset=offset,**extra)
    def home(self,user):
        rows=self.rows('''SELECT i.id,i.library_id,i.series,i.book_key,i.dvd_title,i.dvd_source,
            CASE WHEN i.dvd_title>0 THEN l.path END AS root,'''+ITEM_KIND+''' AS kind,
            COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,
            COALESCE(p.favorite,0) AS favorite,COALESCE(p.updated,0) AS progress_updated
            FROM items i JOIN libraries l ON l.id=i.library_id
            LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=? WHERE '''+
            self.catalogue_filter()+' ORDER BY i.added DESC,i.id',(user['user_id'],))
        identities={}
        def identity(row):
            if row['id'] not in identities:identities[row['id']]=self.movie_identity(row)
            return identities[row['id']]
        def key(item):
            found=identity(item)
            return ('movie',item['library_id'],found['key']) if found else ('tv',item['series'].casefold()) if item['kind']=='tv' else ('audiobooks',item['book_key']) if item['kind']=='audiobooks' else (item['kind'],item['id'])
        groups={}
        for row in rows:groups.setdefault(key(row),[]).append(row)
        counts={'movies':0,'shows':0,'audiobooks':0,'music':0,'favorites':0}
        for group in groups.values():
            counts[{'movies':'movies','tv':'shows','audiobooks':'audiobooks','music':'music'}[group[0]['kind']]]+=1
            counts['favorites']+=any(r['favorite'] for r in group) if identity(group[0]) else sum(bool(r['favorite']) for r in group)
        recent_groups=list(itertools.islice(groups.values(),18))
        in_progress=(row for row in rows if row['position']>5 and not row['watched'])
        continuing={}
        for row in sorted(in_progress,key=lambda x:x['progress_updated'],reverse=True):
            continuing.setdefault(key(row),row)
            if len(continuing)==18:break

        # A DVD card needs all parts for runtime and ordering, while a series
        # or book only needs its representative episode or track.
        visible=[part for group in recent_groups for part in (group if identity(group[0]) else group[:1])]
        for group_key,row in continuing.items():
            visible.extend(groups[group_key] if identity(row) else [row])
        self._load_card_details(visible)
        series_art={}
        recent=[]
        for group in recent_groups:
            row=group[0]
            item=self.movie_card(group,catalogue_group=group) if identity(row) else self.public_item(row,series_art=series_art)
            item['count']=len(group)
            if row['kind']=='tv':item['shelf_type']='series';item['title']=row['series']
            elif row['kind']=='audiobooks':item['shelf_type']='book';item['title']=row['book']
            recent.append(item)
        resume=[self.movie_card([row],True,catalogue_group=groups[group_key]) if identity(row)
                else self.public_item(row,series_art=series_art) for group_key,row in continuing.items()]
        return dict(recent=recent,resume=resume,counts=counts,total=len(groups))
    def books(self,user):
        rows=self.rows("SELECT i.*,'audiobooks' AS kind,COALESCE(p.position,0) AS position,COALESCE(p.watched,0) AS watched,COALESCE(p.favorite,0) AS favorite FROM items i JOIN libraries l ON l.id=i.library_id LEFT JOIN progress p ON p.item_id=i.id AND p.user_id=? WHERE l.kind='audiobooks' AND "+self.catalogue_filter()+' ORDER BY i.book COLLATE NOCASE,i.track,i.title COLLATE NOCASE',(user['user_id'],))
        groups={}
        for row in rows:groups.setdefault(row['book_key'],[]).append(row)
        result=[]
        for group in groups.values():
            item=self.public_item(group[0]);item.update(title=group[0]['book'],count=len(group),duration=sum(r['duration'] or 0 for r in group),shelf_type='book');result.append(item)
        return result
    def subtitles(self,item,generated=True):
        if item['kind'] in ('audiobooks','music'):return []
        path=self.media_path(item);tracks=[]
        for file in sorted(path.parent.iterdir()):
            if file.suffix.lower() in ('.srt','.vtt') and (file.stem==path.stem or file.stem.startswith(path.stem+'.')) and not file.is_symlink():
                tracks.append({'id':'sidecar-'+str(len(tracks)),'label':file.stem[len(path.stem):].strip('.') or 'Subtitles','path':str(file)})
        for stream in json.loads(item['streams']):
            if stream.get('codec_type')=='subtitle' and stream.get('codec_name') in ('subrip','ass','ssa','webvtt','mov_text','text'):
                tracks.append({'id':'embedded-'+str(stream['index']),'label':stream.get('tags',{}).get('language','Embedded')+' · '+stream.get('codec_name','text'),'index':stream['index']})
        if generated:
            info=self.analysis.info(item)
            if info:tracks.extend(json.loads(info['tracks']))
        return tracks
    def subtitle_data(self,item,track_id):
        track=next((s for s in self.subtitles(item) if s['id']==track_id),None)
        if not track:raise APIError(404,'Subtitle not found.')
        if track_id.startswith('ocr-') or track_id=='speech':
            info=self.analysis.info(item)
            if not info:raise APIError(404,'This track is no longer available.')
            return self.analysis.root/info['folder']/(track_id+'.vtt')
        stamp=str(item['mtime'])
        if 'path' in track:
            stat=pathlib.Path(track['path']).stat();stamp+=':vtt2:'+str(stat.st_mtime_ns)+':'+str(stat.st_size)
        cache=self.cache/(item['id']+'-'+digest(track_id+stamp)[:12]+'.vtt')
        if cache.exists():return cache
        if 'path' in track:
            file=pathlib.Path(track['path'])
            if file.stat().st_size>4*1024*1024:raise APIError(413,'Subtitle file is too large.')
            raw=file.read_bytes()
            try:text=raw.decode('utf-8-sig')
            except UnicodeDecodeError:text=raw.decode('cp1252',errors='replace')
            if file.suffix.lower()=='.srt':text='WEBVTT\n\n'+re.sub(r'(\d{2}:\d{2}:\d{2}),(\d{3})',r'\1.\2',text)
            # Preserve CRLF from Windows sidecars. Translating LF a second time
            # would insert a blank line between each timestamp and its dialogue.
            cache.write_text(text,encoding='utf-8',newline='');return cache
        if not self.ffmpeg:raise APIError(503,'FFmpeg is unavailable.')
        try:
            subprocess.run([self.ffmpeg,'-v','error','-nostdin','-format_whitelist','mov,matroska,webm,avi,mpeg,mpegts,asf','-protocol_whitelist','file,pipe','-i',str(self.media_path(item)),'-map','0:'+str(track['index']),'-f','webvtt','-y',str(cache)],capture_output=True,timeout=45,check=True,creationflags=0x08000000 if os.name=='nt' else 0)
        except subprocess.SubprocessError:raise APIError(422,'This subtitle track could not be converted.')
        return cache
    def sparse_keyframes(self,item,source):
        # HLS remux can only cut at existing keyframes. If even a seek to
        # 16 seconds lands before the first segment boundary, encode instead.
        if not self.ffprobe or item['duration']<=16:return False
        try:
            result=subprocess.run([self.ffprobe,'-v','error','-format_whitelist',MEDIA_FORMATS,'-protocol_whitelist','file,pipe',
                '-read_intervals','16%+#1','-select_streams','v:0','-show_entries','packet=pts_time',
                '-of','csv=p=0',str(source)],capture_output=True,timeout=3,check=True,
                creationflags=0x08000000 if os.name=='nt' else 0)
            return float(result.stdout.splitlines()[0])<4
        except (OSError,ValueError,IndexError,subprocess.SubprocessError):
            return False

    def start_job(self,item,user,position,quality,audio_index,client=''):
        if not isinstance(client,str) or (client and not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',client)):
            raise APIError(400,'Invalid playback screen.')
        if not self.ffmpeg:raise APIError(503,'FFmpeg is missing. Set --ffmpeg or add it to PATH.')
        if quality not in ('auto','1080','720','480'):raise APIError(400,'Unknown playback quality.')
        source=self.media_path(item);streams=json.loads(item['streams']);audio=[x for x in streams if x.get('codec_type')=='audio']
        selected=next((x for x in audio if x['index']==audio_index),preferred_audio(audio))
        position=min(max(0,finite(position)),max(0,item['duration']-1))
        video=next((x for x in streams if x.get('codec_type')=='video' and not x.get('disposition',{}).get('attached_pic')),None)
        is_audio=item['kind'] in ('audiobooks','music')
        if not video and not is_audio:raise APIError(422,'This file has no playable video.')
        copy=not is_audio and quality=='auto' and item['video']=='h264' and item['height']<=1080 and video.get('pix_fmt')=='yuv420p' and not self.encoder.hdr(video) and position==0
        is_dvd=bool(item.get('dvd_title'))
        if copy and self.sparse_keyframes(item,source):copy=False
        with self.job_lock:
            if not self.one('SELECT token FROM sessions WHERE token=? AND expires>?',(user['token'],time.time())):raise APIError(401,'Please sign in.')
            # Tabs may share a login. Each screen replaces its own stream when seeking.
            for key,job in list(self.jobs.items()):
                if job['session']==user['token'] and job.get('client','')==client:self.stop_job(key)
            if sum(job['session']==user['token'] for job in self.jobs.values())>=8:raise APIError(429,'Too many streams on this sign-in.')
            key=secrets.token_hex(16);folder=self.cache/('job-'+key);folder.mkdir()
            height=int(quality) if quality!='auto' else 1080
            if is_dvd and not self.dvd_tools_ready():raise APIError(503,'DVD playback tools are unavailable.')
            # Real-time pacing after a short full-speed start. The catch-up rate equals the
            # pace, so a conversion resumed after a pause does not race to make up the gap.
            rate='3' if is_audio else '1'
            pacing=['-readrate',rate,'-readrate_initial_burst',str(HLS_START_BURST),'-readrate_catchup',rate]
            command=[self.ffmpeg,'-hide_banner','-loglevel','warning','-nostdin','-y','-ss',str(position),*pacing,'-format_whitelist','dvdvideo,mpeg' if is_dvd else MEDIA_FORMATS,'-protocol_whitelist','file,pipe']
            command+=dvd.input_args(source,item['dvd_title']) if is_dvd else ['-i',str(source)]
            if video and not is_audio:command+=['-map','0:'+str(video['index'])]
            if selected:command+=['-map','0:'+str(selected['index'])]
            command+=['-sn','-dn']
            hardware=False
            fallback=None
            if is_audio:command+=['-vn']
            elif copy:command+=['-c:v','copy']
            else:
                rate={'1080':'8000k','720':'4000k','480':'1800k','auto':'8000k'}[quality]
                hardware=self.encoder.supported()
                def encode(use_gpu):
                    options=self.encoder.options(video,height,rate,use_gpu,dvd=is_dvd)
                    # Quick Sync's ordinary I-frames need not start independent
                    # segments. HLS must be able to cut on each forced keyframe.
                    if use_gpu:options+=['-forced_idr','1']
                    return options+['-force_key_frames','expr:gte(t,n_forced*4)']
                if hardware:fallback=command+encode(False)
                command+=encode(hardware)
            tail=len(command)
            if selected:command+=['-c:a','aac','-b:a','192k','-ac','2']
            command+=['-avoid_negative_ts','make_zero','-f','hls','-hls_time','4','-hls_list_size','90','-hls_delete_threshold','10','-hls_flags','delete_segments+independent_segments+temp_file','-hls_segment_filename',str(folder/'%06d.ts'),str(folder/'index.m3u8')]
            if fallback is not None:fallback+=command[tail:]
            log=(folder/'ffmpeg.log').open('wb')
            try:process=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=log,creationflags=0x08000000 if os.name=='nt' else 0)
            except OSError:log.close();shutil.rmtree(folder,ignore_errors=True);raise APIError(503,'FFmpeg could not start.')
            self.jobs[key]=dict(process=process,fallback=fallback,log=log,folder=folder,user=user['user_id'],session=user['token'],client=client,last=time.time(),offset=position,item=item['id'],requested=-1,suspended=False)
        return dict(id=key,url='/api/hls/'+key+'/index.m3u8',offset=position,mode='Compatible · AAC audio' if is_audio else 'Remux · original video' if copy else 'Intel Quick Sync · H.264 / AAC' if hardware else 'Compatible · H.264 / AAC')
    def retry_encoder(self,key,job):
        with self.job_lock:
            if self.jobs.get(key) is not job:return False
            if job['process'].poll() is None:return True
            command=job.pop('fallback',None)
            if not command or (job['folder']/'index.m3u8').exists():return False
            self.encoder.fallback()
            job['process']=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=job['log'],creationflags=0x08000000 if os.name=='nt' else 0)
            return True
    def stop_job(self,key):
        with self.job_lock:
            job=self.jobs.pop(key,None)
            if not job:return
            process=job['process']
            if process.poll() is None:
                if job.get('suspended'):suspend_process(process,False)  # A stopped POSIX process ignores SIGTERM.
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
            job['log'].close();shutil.rmtree(job['folder'],ignore_errors=True)
    def _reap(self):
        while not self.closed.wait(10):
            with self.job_lock:
                for key,job in list(self.jobs.items()):
                    if time.time()-job['last']>120:self.stop_job(key)
            self.throttle_jobs()
    def throttle_jobs(self):
        """Pause conversions far ahead of every player. Players keep polling the playlist
        while paused, so without this FFmpeg would encode to the end of the file."""
        with self.job_lock:
            for job in self.jobs.values():
                if not job['suspended'] and newest_segment(job['folder'])-job['requested']>=HLS_SUSPEND_LEAD:
                    job['suspended']=suspend_process(job['process'],True)
    def segment_requested(self,job,number):
        """A player fetched or is waiting for a segment; continue its conversion when it is needed."""
        with self.job_lock:
            job['requested']=max(job['requested'],number)
            if job['suspended'] and newest_segment(job['folder'])-job['requested']<=HLS_RESUME_LEAD:
                if suspend_process(job['process'],False) or job['process'].poll() is not None:job['suspended']=False
    def close(self):
        self.closed.set()
        self.health.close()
        self.analysis.wake.set()
        self.analysis.worker.join()
        self.downloads.thread.join()
        with self.job_lock:
            for key in list(self.jobs):self.stop_job(key)
        with self.scan_lock:pass
        if self.artwork.worker:self.artwork.worker.join()
        with self.artwork.lock:pass
        with self.db_lock:
            self.db.execute('PRAGMA wal_checkpoint(TRUNCATE)');self.db.close()

def launch_assets(root):
    """Build one content-versioned set of scripts, styles and artwork per server start."""
    assets={}
    types={'.css':'text/css','.js':'application/javascript','.svg':'image/svg+xml'}
    def register(url,body,mime,compressed=None):
        version=hashlib.sha256(body).hexdigest()[:24]
        assets[url]=(version,mime,body,compressed or gzip.compress(body,compresslevel=4,mtime=0))

    def versioned(url):
        if url not in assets:
            path=(root/url[1:]).resolve()
            path.relative_to(root)
            # The large, immutable player ships in its wire format. Keep the
            # original bytes for the content hash, byte ranges and older clients.
            packed=path.with_suffix('.js.gz').read_bytes() if url=='/vendor/hls.min.js' else None
            body=gzip.decompress(packed) if packed else path.read_bytes()
            if path.suffix=='.css':
                # A new illustration also changes the hash of every style that uses it.
                body=re.sub(rb'url\((/[\w./-]+\.svg)\)',lambda m:b'url('+versioned(m[1].decode()).encode()+b')',body)
            register(url,body,types[path.suffix],packed)
        return url+'?v='+assets[url][0]

    html=(root/'index.html').read_text(encoding='utf-8')
    if (root/'vendor/tmdb-logo.svg').is_file():
        html=html.replace('<html ', '<html data-tmdb-logo="1" ', 1)
    html=re.sub(r'((?:src|href)=")(/[\w./-]+\.(?:js|css|svg))"',lambda m:m[1]+versioned(m[2])+'"',html)
    register('/index.html',html.encode(),'text/html; charset=utf-8')
    return assets


def accepts_gzip(header):
    for entry in header.lower().split(','):
        encoding,_,params=entry.strip().partition(';')
        if encoding.strip()=='gzip':
            return not params or finite(params.strip().removeprefix('q='))>0
    return False


class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    server_version='Reel/2'
    def setup(self):
        super().setup();self.connection.settimeout(20)
        # The TLS handshake runs here, on this connection's own thread and under its timeout,
        # so a client that never finishes it cannot stall the accept loop for everyone.
        if isinstance(self.connection,ssl.SSLSocket):self.connection.do_handshake()
    def log_message(self,format,*args):pass  # URLs and credentials are never written to the log.
    @property
    def app(self):return self.server.app
    def headers_for(self,status,length,ctype='application/json',extra=None):
        extra=dict(extra or {})
        self.send_response(status)
        if status!=304:self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(length))
        self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY')
        self.send_header('Permissions-Policy','camera=(), microphone=(), geolocation=()')
        # Everything is private and uncached unless a caller opts in (posters, web files).
        self.send_header('Cache-Control',extra.pop('Cache-Control','no-store'));self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
        # A renewed session re-sends its cookie so the browser's copy outlives the old Max-Age.
        if getattr(self,'renewed_cookie',None) and 'Set-Cookie' not in extra:extra['Set-Cookie']=self.renewed_cookie
        for k,v in extra.items():self.send_header(k,v)
        self.end_headers()
    def output(self,value,status=200,extra=None):
        self.output_json(json_bytes(value),status,extra)
    def output_json(self,data,status=200,extra=None):
        self.headers_for(status,len(data),extra=extra)
        if self.command!='HEAD':self.wfile.write(data)
    def cookie(self,token):return 'reel_session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age='+(str(SESSION_SECONDS) if token else '0')+('; Secure' if isinstance(self.connection,ssl.SSLSocket) else '')
    def auth(self,admin=False):
        try:
            cookie=http.cookies.SimpleCookie();cookie.load(self.headers.get('Cookie',''));token=cookie['reel_session'].value if 'reel_session' in cookie else ''
        except http.cookies.CookieError:token=''
        user=self.app.session(token)
        if not user:raise APIError(401,'Please sign in.')
        if user.get('renewed'):self.renewed_cookie=self.cookie(token)
        if admin and not user['admin']:raise APIError(403,'An administrator account is required.')
        return user
    def request_protection(self,user=None):
        if self.headers.get('X-Reel-Request')!='1':raise APIError(403,'Missing request protection header.')
        # Over plain HTTP nothing ties a name to this server, so a page on another site could
        # point its own name here (DNS rebinding) and reach sign-in. A certificate prevents that.
        host=self.headers.get('Host','')
        if host and not isinstance(self.connection,ssl.SSLSocket) and not private_host(host):raise APIError(403,'Open Reel using your server’s IP address instead of this name.')
        origin=self.headers.get('Origin')
        if origin and origin not in ('http://'+self.headers.get('Host',''),'https://'+self.headers.get('Host','')):raise APIError(403,'Cross-site request rejected.')
        if user and not hmac.compare_digest(self.headers.get('X-Reel-CSRF',''),user['csrf']):raise APIError(403,'Request expired. Refresh and try again.')
    def tv_peer(self):
        # TVs reach Reel through the TV companion on this computer, which names the TV it relays.
        # Only a loopback peer can name another address; casting accepts private LAN addresses only.
        try:loopback=ipaddress.ip_address(self.client_address[0]).is_loopback
        except ValueError:return None
        return self.headers.get('X-Reel-TV-Peer') if loopback else self.client_address[0]
    def body(self,user=None):
        self.request_protection(user)
        if self.headers.get('Content-Type','').split(';')[0]!='application/json':raise APIError(415,'Use JSON request data.')
        if self.headers.get('Transfer-Encoding'):raise APIError(400,'Chunked request bodies are not supported.')
        try:length=int(self.headers.get('Content-Length','0'))
        except ValueError:raise APIError(400,'Invalid request length.')
        if not 0<=length<=65536:raise APIError(413,'Request too large.')
        try:value=json.loads(self.rfile.read(length) or b'{}')
        except (ValueError,UnicodeDecodeError):raise APIError(400,'Invalid JSON.')
        if not isinstance(value,dict):raise APIError(400,'Expected a JSON object.')
        return value
    def file(self,path,ctype=None,retry=0,cache=None,revalidate=False):
        # FFmpeg replaces live playlists while clients read them. Windows can
        # briefly deny an open during that replacement; retry only HLS reads.
        deadline=time.monotonic()+retry
        while True:
            try:stream=open(path,'rb');break
            except OSError:
                if time.monotonic()>=deadline:raise APIError(404,'File unavailable.') from None
                time.sleep(.02)
        with stream:
            info=os.fstat(stream.fileno())
            extra={}
            if cache:extra['Cache-Control']=cache
            if revalidate:
                extra.update({'ETag':'"%x-%x"'%(info.st_mtime_ns,info.st_size),'Cache-Control':'private, no-cache'})
            mime=ctype or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
            self.send_stream(stream,info.st_size,mime,extra)

    def launch_file(self,asset,immutable):
        version,mime,body,compressed=asset
        cache='private, max-age=31536000, immutable' if immutable else 'private, no-cache'
        extra={'Cache-Control':cache,'Vary':'Accept-Encoding'}
        if not self.headers.get('Range') and accepts_gzip(self.headers.get('Accept-Encoding','')):
            extra['Content-Encoding']='gzip'
            version+='-gzip'
            body=compressed
        extra['ETag']='"'+version+'"'
        self.send_stream(io.BytesIO(body),len(body),mime,extra)

    def send_stream(self,stream,size,ctype,extra):
        extra['Accept-Ranges']='bytes'
        if 'ETag' in extra and extra['ETag'] in [value.strip() for value in self.headers.get('If-None-Match','').split(',')]:
            self.headers_for(304,0,extra=extra)
            return
        start=0
        end=size-1
        status=200
        if self.headers.get('Range'):
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',self.headers['Range'])
            if not match or not any(match.groups()):raise APIError(416,'Invalid byte range.')
            a,b=match.groups()
            if a:start=int(a);end=min(end,int(b)) if b else end
            else:start=max(0,size-int(b))
            if start>=size or end<start:
                self.headers_for(416,0,extra={'Content-Range':f'bytes */{size}'});return
            status=206
        if status==206:extra['Content-Range']=f'bytes {start}-{end}/{size}'
        length=max(0,end-start+1);self.headers_for(status,length,ctype,extra)
        if self.command=='HEAD':return
        stream.seek(start)
        while length:
            data=stream.read(min(256*1024,length))
            if not data:break
            self.wfile.write(data);length-=len(data)
    def route(self):
        parsed=urllib.parse.urlsplit(self.path);path=urllib.parse.unquote(parsed.path);q=dict(urllib.parse.parse_qsl(parsed.query))
        get=self.command in ('GET','HEAD');parts=path.strip('/').split('/')
        if get and path=='/api/status':return self.output(dict(app='ReelMedia',version=VERSION,apiVersion=1,features=dict(posterArtwork=2,continuousPlayback=1,preferredAudio=1,casting=2,playbackActivity=1,reelConnect=1,mediaAnalysis=1,offlineDownloads=1,dialogueSearch=1,screenPairing=1,householdQuality=1),setupRequired=self.app.setup_required()))
        if path=='/api/maintenance/window' and self.command=='POST':
            if not ipaddress.ip_address(self.client_address[0]).is_loopback or not secrets.compare_digest(self.headers.get('X-Reel-Maintenance',''),self.app.health.key):
                raise APIError(403,'Local maintenance only.')
            info=self.body();h=self.app.health
            with h.lock:
                busy=h.busy()
                if info.get('action')=='hold' and not busy:h.hold_until=time.monotonic()+90
                if info.get('action')=='release':h.hold_until=0
                return self.output({'busy':busy,'held':h.hold_until>time.monotonic()})
        if path.startswith('/api/') and self.app.health.switching_until>time.time():
            if not (self.app.health.folder/'switching.json').exists():self.app.health.switching_until=0
            else:raise APIError(503,'Reel is verifying its update. Please retry shortly.')
        if self.command=='POST' and path in ('/api/pair/start','/api/pair/poll'):
            data=self.body()
            if path.endswith('/start'):
                return self.output(self.app.pairing.begin(self.client_address[0],phone_origin(self),data.get('device')),201)
            result=self.app.pairing.poll(str(data.get('code','')),data.get('secret'))
            if result is None:return self.output({'pending':True})
            token,account=result
            return self.output(account,extra={'Set-Cookie':self.cookie(token)})
        if get and re.fullmatch(r'/api/pair/image/[A-F0-9]{8}\.png',path):
            png=self.app.pairing.image(parts[-1][:-4]);self.headers_for(200,len(png),'image/png')
            if self.command!='HEAD':self.wfile.write(png)
            return
        if self.command=='POST' and path=='/api/setup':
            data=self.body()
            if not ipaddress.ip_address(self.client_address[0]).is_loopback:raise APIError(403,'Create the first account on the server computer.')
            with self.app.auth_lock:
                if not self.app.setup_required():raise APIError(409,'Setup is already complete.')
                if not hmac.compare_digest(str(data.get('key','')),self.app.setup_key):raise APIError(403,'Open the setup link from the server launch window.')
                password=data.get('password');valid_password(password);name=str(data.get('name','')).strip()
                if not 1<=len(name)<=60:raise APIError(400,'Enter a username between 1 and 60 characters.')
                self.app.write('INSERT INTO users VALUES (?,?,?,1)',(secrets.token_hex(16),name,password_hash(password)))
            token,user=self.app.login(name,password,self.client_address[0]);return self.output(user,201,{'Set-Cookie':self.cookie(token)})
        if self.command=='POST' and path=='/api/login':
            data=self.body();token,user=self.app.login(data.get('name',''),data.get('password',''),self.client_address[0]);return self.output(user,extra={'Set-Cookie':self.cookie(token)})
        if self.command=='POST' and path=='/api/admin/music/upload':
            user=self.auth(admin=True);self.request_protection(user)
            if self.headers.get('Transfer-Encoding'):raise APIError(400,'Chunked uploads are not supported.')
            try:length=int(self.headers.get('Content-Length','0'))
            except ValueError:raise APIError(400,'Invalid upload length.')
            return self.output(self.app.upload_music(q.get('name',''),self.rfile,length),201)
        if path.startswith('/api/'):
            user=self.auth();data={} if get else self.body(user)
            if path=='/api/me' and get:
                account=dict(id=user['user_id'],name=user['name'],admin=bool(user['admin']),csrf=user['csrf'],serverTime=time.time())
                if q.get('home')=='1':
                    # Only reuse shelf data. Session fields are always fresh.
                    account['subsections']=self.app.subsections()
                    account['home']=json.loads(self.app.catalogue_json(user,'/api/home',{}))
                return self.output(account)
            if path in ('/api/pair/review','/api/pair/approve') and self.command=='POST':
                code=str(data.get('code','')).replace('-','').strip().upper()
                if path.endswith('/review'):return self.output(self.app.pairing.review(user,code))
                return self.output(self.app.pairing.approve(user,code,data.get('account')))
            if path=='/api/connect/screens' and get:return self.output(self.app.connect.list(user))
            if path=='/api/connect/poll' and self.command=='POST':return self.output(self.app.connect.poll(user,data))
            if path=='/api/connect/control' and self.command=='POST':return self.output(self.app.connect.control(user,data))
            if path=='/api/dialogue' and get:return self.output(self.app.analysis.search(q.get('q','')))
            if path=='/api/activity' and get:return self.output(self.app.current_activity(user))
            if path=='/api/activity' and self.command=='POST':return self.output(self.app.report_activity(user,data,self.headers.get('User-Agent','')))
            if path=='/api/cast/devices' and get:return self.output(self.app.casting.devices(user))
            if path=='/api/cast/play' and self.command=='POST':return self.output(self.app.casting.play(user,data))
            if path=='/api/cast/receiver/register' and self.command=='POST':return self.output(self.app.casting.register(user,data,self.tv_peer()),201)
            if path=='/api/cast/receiver/poll' and self.command=='POST':return self.output(self.app.casting.poll(user,data))
            if len(parts)==4 and parts[:3]==['api','cast','devices'] and self.command=='DELETE':return self.output(self.app.casting.forget(user,parts[3]))
            if len(parts)==4 and parts[:3]==['api','cast','launch'] and get:return self.output(self.app.casting.launch_status(user,parts[3]))
            if len(parts)==5 and parts[:3]==['api','cast','launch'] and parts[4]=='code' and self.command=='POST':return self.output(self.app.casting.launch_code(user,parts[3],data))
            if path=='/api/logout' and self.command=='POST':
                self.app.write('DELETE FROM sessions WHERE token=?',(user['token'],))
                with self.app.job_lock:
                    for key,job in list(self.app.jobs.items()):
                        if job['session']==user['token']:self.app.stop_job(key)
                return self.output({'ok':True},extra={'Set-Cookie':self.cookie('')})
            if path=='/api/password' and self.command=='POST':
                self.app.change_password(user['user_id'],data.get('password'),current=str(data.get('current',''))[:256])
                return self.output({'ok':True},extra={'Set-Cookie':self.cookie('')})
            if path=='/api/libraries' and get:
                rows=self.app.rows("SELECT l.*,COALESCE((SELECT subsection FROM library_subsections WHERE library_id=l.id),'non-kids') AS subsection,COUNT(i.id) AS count FROM libraries l LEFT JOIN items i ON i.library_id=l.id AND "+self.app.catalogue_filter()+' GROUP BY l.id')
                if not user['admin']:
                    for row in rows:row.pop('path',None);row['error']='Library needs attention' if row['error'] else ''
                return self.output(rows)
            if get and path in ('/api/home','/api/books','/api/items','/api/series'):
                return self.output_json(self.app.catalogue_json(user,path,q))
            if path=='/api/subsections' and get:return self.output(self.app.subsections())
            if len(parts) in (3,4) and parts[1]=='art' and get:
                if not re.fullmatch('[a-f0-9]{32}',parts[2]):raise APIError(404,'Image not found.')
                if len(parts)==4 and parts[3]!='backdrop':raise APIError(404,'Image not found.')
                self.app.item(parts[2])
                image,mime=self.app.artwork.file(parts[2],len(parts)==4)
                # Poster URLs name their content (?v= is the start of the file's hash), so the
                # browser may keep a matching one for good. A changed poster gets a new URL.
                current=bool(q.get('v')) and image.name.startswith(q['v']) and len(q['v'])>=16
                return self.file(image,mime,cache='private, max-age=31536000, immutable' if current else None)
            if len(parts)>=3 and parts[1]=='items':
                item=self.app.item(parts[2])
                if len(parts)==3 and get:
                    movie_parts=self.app.movie_parts(item,user) if self.app.movie_identity(item) else None
                    movie_art=self.app.artwork.movie_art(movie_parts,item['id']) if movie_parts is not None else None
                    result=self.app.public_item(item,movie_art)
                    progress=self.app.one('SELECT position,watched,favorite,updated FROM progress WHERE user_id=? AND item_id=?',(user['user_id'],item['id'])) or dict(position=0,watched=0,favorite=0,updated=0)
                    if item['kind']=='audiobooks' and item['book_key']:
                        later=self.app.rows("SELECT i.id,i.track,i.title,i.duration FROM items i JOIN libraries l ON l.id=i.library_id WHERE l.kind='audiobooks' AND i.library_id=? AND i.book_key=? AND "+self.app.catalogue_filter(),(item['library_id'],item['book_key']))
                        def sequence(row):return row['track'],row['title'].casefold(),row['id']
                        result['laterSeconds']=sum(row['duration'] or 0 for row in later if sequence(row)>sequence(item))
                    result['progressUpdated']=progress.pop('updated')
                    result.update(progress)
                    if movie_parts is not None:
                        result['movieParts']=[self.app.public_item(row,movie_art) for row in movie_parts]
                        result['favorite']=any(row['favorite'] for row in result['movieParts'])
                    analysis=self.app.analysis.info(item)
                    result['markers']=json.loads(analysis['markers']) if analysis else {}
                    result['subtitles']=[{k:v for k,v in x.items() if k in ('id','label')} for x in self.app.subtitles(item)]
                    audio=[s for s in json.loads(item['streams']) if s.get('codec_type')=='audio']
                    result['audioTracks']=[dict(index=s['index'],language=s.get('tags',{}).get('language',''),label=s.get('tags',{}).get('language','Audio')+' · '+s.get('codec_name','')) for s in audio]
                    preferred=preferred_audio(audio)
                    result['defaultAudioIndex']=preferred['index'] if preferred else None
                    return self.output(result)
                if len(parts)==5 and parts[3]=='preview' and get and re.fullmatch(r'sheet|[0-9]{1,3}',parts[4]):
                    info=self.app.analysis.info(item)
                    if parts[4]=='sheet' and info:return self.file(self.app.analysis.root/info['folder']/'sheet.jpg','image/jpeg',revalidate=True)
                    if not info or parts[4]=='sheet' or int(parts[4])>=json.loads(info['markers'])['frames']:raise APIError(404,'Preview unavailable.')
                    return self.file(self.app.analysis.root/info['folder']/('frame-%03d.jpg'%int(parts[4])),'image/jpeg')
                if len(parts)==4 and parts[3]=='season' and get:
                    ids=[{'id':item['id'],'title':item['title']}]
                    if item['kind']=='tv' and item['series']:
                        ids=self.app.rows("SELECT id,title,episode FROM items WHERE library_id=? AND series=? COLLATE NOCASE AND season=? AND unavailable=0 ORDER BY episode,title,id",
                                          (item['library_id'],item['series'],item['season']))
                    return self.output(ids)
                if len(parts)==5 and parts[3]=='download':
                    if self.command=='POST':return self.output(self.app.downloads.prepare(item,parts[4],retry=data.get('retry') is True))
                    if get:
                        key,file=self.app.downloads.paths(item,parts[4])
                        if q.get('revision') and q['revision']!=key.split('-')[0]:raise APIError(409,'The source changed. Prepare the download again.')
                        with self.app.health.transfer():return self.file(file,'video/mp4')
                if len(parts)==4 and parts[3]=='next' and get:
                    return self.output(self.app.next_item(user,item,q))
                if len(parts)==4 and parts[3]=='stream' and get:
                    if item.get('dvd_title'):raise APIError(409,'DVD titles use compatible playback. Choose Play to start a stream.')
                    with self.app.health.transfer():return self.file(self.app.media_path(item),AUDIO_MIME.get(item['container'],'application/octet-stream') if item['kind'] in ('audiobooks','music') else 'video/webm' if item['container']=='.webm' else 'video/mp4' if item['container'] in ('.mp4','.m4v','.mov') else 'video/x-matroska')
                if len(parts)==4 and parts[3]=='play' and self.command=='POST':
                    with self.app.health.transfer():return self.output(self.app.start_job(item,user,data.get('position'),data.get('quality','auto'),data.get('audio'),data.get('client','')),201)
                if len(parts)==5 and parts[3]=='subtitles' and get:return self.file(self.app.subtitle_data(item,parts[4]),'text/vtt; charset=utf-8')
                if len(parts)==4 and parts[3]=='progress' and self.command=='POST':
                    position=min(max(0,finite(data.get('position'))),item['duration']);end_margin=min(30,item['duration']*.05) if item['kind']=='audiobooks' else item['duration']*.05;watched=int(bool(data.get('watched')) or item['duration']>0 and position>=item['duration']-end_margin)
                    updated=time.time()
                    if 'offlineUpdated' in data:
                        updated=min(updated,max(0,finite(data['offlineUpdated'])))
                    reply={'ok':True}
                    with self.app.db_lock,self.app.db:
                        saved=self.app.db.execute('INSERT INTO progress(user_id,item_id,position,updated,watched) VALUES (?,?,?,?,?) ON CONFLICT(user_id,item_id) DO UPDATE SET position=excluded.position,updated=excluded.updated,watched=excluded.watched WHERE progress.updated<=excluded.updated',(user['user_id'],item['id'],position,updated,watched))
                        if 'offlineUpdated' in data and not saved.rowcount:
                            reply.update(self.app.one('SELECT position,watched FROM progress WHERE user_id=? AND item_id=?',(user['user_id'],item['id'])))
                            reply['superseded']=True
                    return self.output(reply)
                if len(parts)==4 and parts[3]=='favorite' and self.command=='POST':
                    self.app.set_favorite(user,item,data.get('favorite'));return self.output({'ok':True})
            if len(parts)>=3 and parts[1]=='hls':
                key=parts[2]
                with self.app.job_lock:
                    job=self.app.jobs.get(key)
                    if not job or job['user']!=user['user_id']:raise APIError(404,'Stream expired. Press play to reconnect.')
                    job['last']=time.time()
                if len(parts)==3 and self.command=='DELETE':self.app.stop_job(key);return self.output({'ok':True})
                if len(parts)==4 and get and re.fullmatch(r'(index\.m3u8|\d{6}\.ts)',parts[3]):
                    if parts[3].endswith('.ts'):self.app.segment_requested(job,int(parts[3][:6]))
                    file=job['folder']/parts[3];deadline=time.monotonic()+18
                    while not file.exists() and time.monotonic()<deadline:
                        if job['process'].poll() is not None and not self.app.retry_encoder(key,job):raise APIError(422,'Video conversion failed. Try original playback or a different file.')
                        time.sleep(.1)
                    if not file.exists():raise APIError(503,'Conversion is still starting. Try again in a moment.')
                    return self.file(file,'application/vnd.apple.mpegurl' if file.suffix=='.m3u8' else 'video/mp2t',retry=.5)
            if path.startswith('/api/admin/'):
                if not user['admin']:raise APIError(403,'An administrator account is required.')
                if path=='/api/admin/health' and get:return self.output(self.app.health.status())
                if path=='/api/admin/health/fix' and self.command=='POST':return self.output(self.app.health.fix(data.get('action')))
                if path=='/api/admin/health/pin' and self.command=='POST':return self.output(self.app.health.pin_tv(data))
                if path=='/api/admin/health/phone' and self.command=='POST':return self.output(self.app.health.decide(data))
                if path=='/api/admin/doctor' and get:return self.output(self.app.doctor.issues(q.get('after','')))
                if path=='/api/admin/doctor/suggest' and get:return self.output(self.app.doctor.candidates(q.get('id',''),q.get('season')))
                if path=='/api/admin/doctor/apply' and self.command=='POST':return self.output(self.app.doctor.apply(data.get('changes')))
                if path=='/api/admin/artwork' and get:return self.output(self.app.artwork.status())
                if path=='/api/admin/artwork' and self.command=='POST':return self.output(self.app.artwork.configure(data))
                if path=='/api/admin/artwork/refresh' and self.command=='POST':return self.output({'started':self.app.artwork.refresh()})
                if path=='/api/admin/artwork/search' and get:
                    item=self.app.item(q.get('item',''))
                    return self.output(self.app.artwork.candidates(item,q.get('query',''),q.get('year','')))
                if path=='/api/admin/artwork/match' and self.command=='POST':
                    return self.output(self.app.artwork.choose(self.app.item(data.get('item','')),data.get('tmdbId'),data.get('mediaType')))
                if path=='/api/admin/artwork/preview' and get:
                    if not self.app.artwork.config()['enabled']:raise APIError(400,'Online posters are disabled.')
                    image,extension=self.app.artwork.image(q.get('path',''),'w185')
                    self.headers_for(200,len(image),{'.jpg':'image/jpeg','.png':'image/png','.webp':'image/webp'}[extension])
                    if self.command!='HEAD':self.wfile.write(image)
                    return
                if path=='/api/admin/analysis':
                    analysis=self.app.analysis
                    if self.command=='POST' and not analysis.running:analysis.wake.set()
                    return self.output(dict(message=analysis.message,running=analysis.running,whisper=(analysis.root/'ggml-base.bin').is_file(),indexed=self.app.one('SELECT COUNT(*) AS n FROM analysis')['n']))
                if path=='/api/admin/status' and get:return self.output(dict(scan=self.app.scan_state,ffmpeg=bool(self.app.ffmpeg),ffprobe=bool(self.app.ffprobe),version=VERSION,activeStreams=len(self.app.jobs)))
                if path=='/api/admin/libraries' and self.command=='POST':
                    library_id=self.app.add_library(data.get('name'),data.get('path'),data.get('kind'),data.get('subsection'));self.app.scan();return self.output({'id':library_id},201)
                if len(parts)==5 and parts[2]=='libraries' and parts[4]=='subsection' and self.command=='POST':
                    return self.output(self.app.set_library_subsection(parts[3],data.get('subsection')))
                if len(parts)==5 and parts[2]=='items' and parts[4]=='subsection' and self.command=='POST':
                    return self.output(self.app.set_item_subsection(parts[3],data.get('subsection')))
                if len(parts)==4 and parts[2]=='libraries' and self.command=='DELETE':
                    if not self.app.scan_lock.acquire(blocking=False):raise APIError(409,'Wait for the current scan to finish, then remove this library.')
                    try:self.app.write('DELETE FROM libraries WHERE id=?',(parts[3],))
                    finally:self.app.scan_lock.release()
                    return self.output({'ok':True})
                if path=='/api/admin/scan' and self.command=='POST':return self.output({'started':self.app.scan(data.get('libraryId'))})
                if path=='/api/admin/users' and get:return self.output(self.app.rows('SELECT id,name,admin FROM users ORDER BY name'))
                if path=='/api/admin/users' and self.command=='POST':
                    password=data.get('password');valid_password(password);name=str(data.get('name','')).strip()
                    if not 1<=len(name)<=60:raise APIError(400,'Enter a username between 1 and 60 characters.')
                    try:self.app.write('INSERT INTO users VALUES (?,?,?,0)',(secrets.token_hex(16),name,password_hash(password)))
                    except sqlite3.IntegrityError:raise APIError(409,'That username already exists.')
                    return self.output({'ok':True},201)
                if len(parts)==5 and parts[2]=='users' and parts[4]=='password' and self.command=='POST':
                    self.app.change_password(parts[3],data.get('password'),viewer_reset=True)
                    return self.output({'ok':True})
                if len(parts)==4 and parts[2]=='users' and self.command=='DELETE':
                    target=self.app.one('SELECT * FROM users WHERE id=?',(parts[3],))
                    if not target:raise APIError(404,'User not found.')
                    if target['admin']:raise APIError(400,'The administrator account cannot be removed.')
                    self.app.write('DELETE FROM users WHERE id=?',(target['id'],))
                    with self.app.job_lock:
                        for key,job in list(self.app.jobs.items()):
                            if job['user']==target['id']:self.app.stop_job(key)
                    return self.output({'ok':True})
                if path=='/api/admin/shutdown' and self.command=='POST':
                    self.output({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            raise APIError(404,'Endpoint not found.')
        if not get:raise APIError(405,'Method not supported.')
        relative=path.lstrip('/') or 'index.html'
        if relative=='vendor/hls.min.js.gz':raise APIError(404,'Page not found.')
        asset=self.server.assets.get('/'+relative)
        if asset:
            immutable=relative!='index.html' and q.get('v')==asset[0]
            if immutable or relative in ('index.html','vendor/hls.min.js') or relative.endswith('.svg'):
                return self.launch_file(asset,immutable)
        try:file=(ROOT/'web'/relative).resolve();file.relative_to((ROOT/'web').resolve())
        except ValueError:raise APIError(404,'Page not found.')
        if not file.is_file():raise APIError(404,'Page not found.')
        return self.file(file,revalidate=True)
    def handle_request(self):
        self.renewed_cookie=None  # Keep-alive connections reuse this handler; never carry a cookie over.
        try:self.route()
        except (APIError,ArtworkError) as error:
            self.close_connection=True;self.output({'error':error.message},error.status)
        except (BrokenPipeError,ConnectionResetError,TimeoutError):self.close_connection=True
        except Exception:
            LOG.exception('Request failed');self.close_connection=True
            with contextlib.suppress(OSError):self.output({'error':'The server could not complete this request. Check the server log.'},500)
    do_GET=do_HEAD=do_POST=do_DELETE=handle_request

class Server(ThreadingHTTPServer):
    daemon_threads=True
    # Address reuse on Windows would let a second server share the port without an error.
    allow_reuse_address=os.name!='nt'
    def server_bind(self):
        if os.name=='nt':self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()
    def __init__(self,address,app,allow_peers=(),allow_lan=False):
        # Each player holds a few keep-alive connections, so this leaves room for many devices.
        self.app=app;self.slots=threading.BoundedSemaphore(256)
        self.allowed=allowed_networks(allow_peers,allow_lan)
        self.assets=launch_assets((ROOT/'web').resolve())
        super().__init__(address,Handler)
    def verify_request(self,request,address):
        # Enforced independently of the host firewall. Forwarded headers are never trusted.
        try:peer=ipaddress.ip_address(address[0])
        except ValueError:return False
        return any(peer in network for network in self.allowed)
    def process_request(self,request,address):
        if not self.slots.acquire(False):
            with contextlib.suppress(OSError):request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
            self.shutdown_request(request);return
        try:super().process_request(request,address)
        except Exception:self.slots.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:self.slots.release()
    def handle_error(self,request,address):
        # Failed or abandoned TLS handshakes are routine on a network port; anything else is logged.
        if not isinstance(sys.exc_info()[1],(ssl.SSLError,TimeoutError,ConnectionError)):LOG.exception('Connection failed')

def argument_parser():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host');parser.add_argument('--port',type=int)
    parser.add_argument('--data',default=str(ROOT/'data'));parser.add_argument('--ffmpeg');parser.add_argument('--ffprobe')
    parser.add_argument('--open',action='store_true');parser.add_argument('--tls-cert');parser.add_argument('--tls-key')
    parser.add_argument('--network-config',help='Saved Reel network configuration; cannot be combined with network CLI overrides.')
    parser.add_argument('--check-config',action='store_true',help='Validate and print the network policy without starting Reel.')
    parser.add_argument('--allow-peer',action='append',default=[],help='Exact canonical mesh VPN IPv4 host; repeat for more hosts. CIDRs are not accepted.')
    parser.add_argument('--allow-lan',action='store_true',help='Explicitly allow the three RFC1918 LAN ranges in addition to saved mesh VPN hosts.')
    return parser

def network_from_args(args):
    if args.network_config:
        if args.host is not None or args.port is not None or args.allow_peer or args.allow_lan:
            raise ValueError('--network-config cannot be combined with --host, --port, --allow-peer, or --allow-lan')
        return read_network_config(args.network_config)
    return validate_network_config(dict(Port=args.port if args.port is not None else 8097,
        BindAddress=args.host if args.host is not None else '127.0.0.1',
        PeerMeshIps=args.allow_peer,AllowLan=args.allow_lan))

def main():
    parser=argument_parser();args=parser.parse_args()
    if bool(args.tls_cert)!=bool(args.tls_key):parser.error('Provide both --tls-cert and --tls-key.')
    try:network=network_from_args(args)
    except (OSError,ValueError) as exc:parser.error(str(exc))
    if args.check_config:
        print(json.dumps(network));return
    try:
        assert_network_start_allowed(ROOT/'reel-config.json')
        if args.network_config:assert_network_start_allowed(args.network_config)
    except (OSError,ValueError) as exc:parser.error(str(exc))
    pathlib.Path(args.data).mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s',handlers=[logging.FileHandler(pathlib.Path(args.data)/'reel.log',encoding='utf-8'),logging.StreamHandler()])
    app=Reel(args.data,args.ffmpeg,args.ffprobe)
    try:httpd=Server((network['BindAddress'],network['Port']),app,network['PeerMeshIps'],network['AllowLan'])
    except OSError:app.close();raise SystemExit('The port is already in use. Stop the other server or choose --port.')
    app.httpd=httpd
    runtime=pathlib.Path(args.data)/'network-runtime.json';snapshot=None
    try:
        if args.tls_cert:
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.minimum_version=ssl.TLSVersion.TLSv1_2;context.load_cert_chain(args.tls_cert,args.tls_key);httpd.socket=context.wrap_socket(httpd.socket,server_side=True,do_handshake_on_connect=False)
        snapshot=runtime_snapshot(network,'Standalone');write_runtime(runtime,snapshot)
        url=f'{"https" if args.tls_cert else "http"}://127.0.0.1:{network["Port"]}/'+('?setup='+app.setup_key if app.setup_required() else '')
        print('Reel Media '+VERSION+'\nOpen on this computer: '+url,flush=True)
        if args.open:threading.Timer(.8,lambda:webbrowser.open(url)).start()
        def shutdown(signum,frame):threading.Thread(target=httpd.shutdown,daemon=True).start()
        signal.signal(signal.SIGINT,shutdown);signal.signal(signal.SIGTERM,shutdown)
        httpd.serve_forever(poll_interval=.25)
    finally:
        # Remove our status while the listening socket is still owned by us, so
        # a replacement cannot bind and publish a newer file during cleanup.
        if snapshot is not None:remove_runtime(runtime,snapshot)
        httpd.server_close();app.close()
        print('Reel stopped cleanly.',flush=True)

if __name__=='__main__':main()
