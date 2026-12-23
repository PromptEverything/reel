"""Status and maintenance requests shared by Reel and its fixed Windows maintenance tasks."""
import concurrent.futures
import contextlib
import datetime as dt
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import sqlite3
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from xml.etree import ElementTree
from tv_control import lan_address


def read_json(path):
    try:return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}


def publish(path,document):
    tmp=path.with_name(path.name+'.'+secrets.token_hex(5)+'.tmp')
    try:
        tmp.write_text(json.dumps(document),encoding='utf8')
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)


def management_root():
    return Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'Reel Household'


def device_moves(app,devices):
    with app.db_lock,app.db:
        for dev in devices:
            kind,old,new=dev.get('kind'),dev.get('original'),dev.get('address')
            if kind not in ('roku','lg','googletv') or not all(lan_address(a) for a in (old,new)):continue
            prev=app.db.execute('SELECT address FROM household_tv_seen WHERE kind=? AND original=?',(kind,old)).fetchone()
            previous=prev[0] if prev else old
            if new==previous:continue
            if app.db.execute('SELECT 1 FROM cast_receiver_hosts h JOIN cast_receivers r ON r.id=h.receiver_id WHERE h.address=? AND r.kind<>?',(new,kind)).fetchone():continue
            if app.db.execute('SELECT 1 FROM cast_tv_links WHERE platform=? AND address=?',(kind,previous)).fetchone():
                if app.db.execute('SELECT 1 FROM cast_tv_links WHERE platform=? AND address=?',(kind,new)).fetchone():continue
                app.db.execute('UPDATE cast_tv_links SET address=? WHERE platform=? AND address=?',(new,kind,previous))
            app.db.execute('UPDATE cast_receiver_hosts SET address=? WHERE address=? AND receiver_id IN (SELECT id FROM cast_receivers WHERE kind=?)',(new,previous,kind))
            app.db.execute('INSERT OR REPLACE INTO household_tv_seen VALUES(?,?,?)',(kind,old,new))


class Health:
    def __init__(self,app,error):
        self.app,self.error=app,error
        self.folder=app.data/'household'
        self.folder.mkdir(exist_ok=True)
        key_file=self.folder/'maintenance-key'
        if not key_file.exists():key_file.write_text(secrets.token_urlsafe(40))
        self.key=key_file.read_text().strip()
        if not self.key:raise ValueError('Empty local maintenance key')
        self.switching_until=read_json(self.folder/'switching.json').get('until',0)
        self.lock=threading.RLock()
        self.root=management_root()
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=5,thread_name_prefix='reel-health')
        self.config=read_json(self.root/'settings.json') if os.name=='nt' else {}
        self.installed=bool(self.config.get('install') and (Path(self.config['install'])/'data').resolve()==app.data)
        self.enroll=None
        self.message=''
        self.backup_lock=threading.Lock()
        self.active_transfers=0
        self.hold_until=0.
        self.last_media=0.
        with app.db_lock,app.db:
            app.db.executescript("""
                CREATE TABLE IF NOT EXISTS household_tv_seen(kind TEXT,original TEXT,address TEXT,PRIMARY KEY(kind,original));
                CREATE TABLE IF NOT EXISTS household_requests(id TEXT PRIMARY KEY,ip TEXT NOT NULL,name TEXT NOT NULL,
                  code TEXT NOT NULL,created REAL NOT NULL,state TEXT NOT NULL);
            """)
        self.thread=threading.Thread(target=self.maintain,daemon=True,name='reel-household')
        self.thread.start()

    def maintain(self):
        if not self.installed:return
        while (self.folder/'switching.json').exists() and time.time()<self.switching_until:
            if self.app.closed.wait(.3):return
        retry=0
        while not self.app.closed.is_set():
            if not self.enroll and time.monotonic()>=retry:
                try:
                    self.enroll=Enrollment((self.config['home']['ip'],self.config.get('enrollPort',8101)),self)
                    threading.Thread(target=self.enroll.serve_forever,daemon=True).start()
                    self.message=''
                except OSError:
                    self.message='Phone enrollment listener unavailable';retry=time.monotonic()+60
            try:
                state=read_json(self.root/'network-status.json')
                device_moves(self.app,state.get('devices',[]))
                self.sync_phones(state)
            except (OSError,ValueError,sqlite3.Error):
                self.message='Could not refresh household state'
            if self.app.closed.wait(15):break
        if self.enroll:self.enroll.shutdown();self.enroll.server_close()

    def close(self):
        self.thread.join(timeout=4)
        self.pool.shutdown(wait=False,cancel_futures=True)

    def request_phone(self,address,name):
        if not lan_address(address):raise self.error(400,'Join the home Wi-Fi first.')
        if not isinstance(name,str) or not 1<=len(name.strip())<=50:raise self.error(400,'Enter a short phone name.')
        with self.lock,self.app.db_lock,self.app.db:
            now=time.time()
            self.app.db.execute('DELETE FROM household_requests WHERE created<?',(now-86400,))
            existing=self.app.one("SELECT id,code FROM household_requests WHERE ip=? AND state='waiting' AND created>? ORDER BY created DESC LIMIT 1",(address,now-900))
            if existing:return existing
            if self.app.one('SELECT COUNT(*) AS n FROM household_requests WHERE created>?',(now-900,))['n']>=128:raise self.error(429,'Try again later.')
            req=secrets.token_hex(16);code=f'{secrets.randbelow(1000000):06}'
            self.app.db.execute("INSERT INTO household_requests VALUES(?,?,?,?,?,'waiting')",(req,address,name.strip(),code,now))
            return {'id':req,'code':code}

    def sync_phones(self,state):
        with self.lock:
            for ip in state.get('phones',[]):
                self.app.write("UPDATE household_requests SET state='allowed' WHERE ip=? AND state='approved'",(ip,))
            rows=self.app.rows("SELECT DISTINCT ip FROM household_requests WHERE state='approved' AND created>?",(time.time()-86400,))
            desired=[r['ip'] for r in rows if lan_address(r['ip'])]
            path=self.folder/'approved.json'
            if read_json(path).get('phones')!=desired:publish(path,{'phones':desired})

    def decide(self,data):
        with self.lock,self.app.db_lock:
            row=self.app.one("SELECT * FROM household_requests WHERE id=? AND state='waiting' AND created>?",(str(data.get('id','')),time.time()-900))
            if not row:raise self.error(404,'The phone request expired.')
            allow=data.get('allow') is True
            if allow and not secrets.compare_digest(str(data.get('code','')),row['code']):raise self.error(400,'Enter the code shown on the new phone.')
            self.app.write('UPDATE household_requests SET state=? WHERE id=?',('approved' if allow else 'denied',row['id']))
            self.sync_phones(read_json(self.root/'network-status.json') if self.installed else {})
            return {'ok':True}

    @contextlib.contextmanager
    def transfer(self):
        with self.lock:
            if time.monotonic()<self.hold_until:raise self.error(503,'Reel is switching versions. Please retry in a moment.')
            self.active_transfers+=1
            self.last_media=time.monotonic()
        try:yield
        finally:
            with self.lock:self.active_transfers-=1;self.last_media=time.monotonic()

    def busy(self):
        a=self.app
        with self.lock,a.activity_lock,a.job_lock:
            now=time.time()
            return bool(self.active_transfers or self.last_media>time.monotonic()-90 or a.jobs or a.scan_state['running'] or a.analysis.running
                or any(r['state'] in ('paused','playing') and now-r['updated']<50 for r in a.activity.values())
                or any(v[0] in ('queued','converting') for v in a.downloads.states.copy().values()))

    def backup(self):
        if not self.backup_lock.acquire(False):raise self.error(409,'A backup is running.')
        try:
            folder=self.app.data.parent/'backups';folder.mkdir(exist_ok=True)
            dest=folder/('catalogue-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(2)+'.sqlite')
            temp=dest.with_suffix('.pending')
            try:
                with contextlib.closing(sqlite3.connect(self.app.data/'reel.db')) as source,contextlib.closing(sqlite3.connect(temp)) as target:
                    source.backup(target)
                    if target.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise self.error(500,'Backup integrity check failed.')
                os.replace(temp,dest)
            finally:temp.unlink(missing_ok=True)
            return {'message':'Catalogue backup saved','file':dest.name}
        finally:self.backup_lock.release()

    def companion(self):
        port=self.config.get('companionPort',8098)
        if type(port) is not int or not 1<=port<=65535:return False
        conn=http.client.HTTPConnection('127.0.0.1',port,timeout=2)
        try:
            conn.request('GET','/tv/');r=conn.getresponse()
            return r.status==200 and b'Reel' in r.read(16384)
        except (OSError,http.client.HTTPException):return False
        finally:conn.close()

    def tv_state(self,row):
        kind,address=row['kind'],row['address']
        if not lan_address(address) or kind not in ('lg','roku','googletv'):return row
        paired=self.app.casting._link(kind,address)
        row['paired']=bool(paired) if kind!='roku' else None
        try:row['state']=self.app.casting._probe(kind,address,bool(paired))
        except Exception:row['state']='unreachable'
        if kind=='roku':
            conn=http.client.HTTPConnection(address,8060,timeout=1.5)
            try:
                conn.request('GET','/query/device-info');r=conn.getresponse()
                if r.status==200:row['control']=ElementTree.fromstring(r.read(65536)).findtext('ecp-setting-mode') or 'unknown'
            except (OSError,http.client.HTTPException,ElementTree.ParseError):pass
            finally:conn.close()
        return row

    def status(self):
        net=read_json(self.root/'network-status.json') if self.installed else {}
        updates=read_json(self.folder/'update-status.json')
        backups=self.app.data.parent/'backups'
        try:
            catalogue_files=[*backups.glob('*.sqlite'),*backups.glob('*/reel.db'),*backups.glob('*/data/reel.db')]
            last=max((p.stat().st_mtime for p in catalogue_files if p.is_file() and p.stat().st_size>0),default=0)
        except OSError:last=0
        disks=shutil.disk_usage(self.app.cache)
        tvs=self.app.rows('SELECT DISTINCT r.name,r.kind,h.address FROM cast_receivers r JOIN cast_receiver_hosts h ON h.receiver_id=r.id')
        for dev in net.get('devices',[]):
            matches=[row for row in tvs if row['kind']==dev['kind'] and row['address'] in (dev['address'],dev['original'])]
            if not matches:
                matches=[dict(name=dev['kind'].upper(),kind=dev['kind'])];tvs+=matches
            for row in matches:row.update(dev)
        futures=[self.pool.submit(self.tv_state,row) for row in tvs[:20]]
        libs=self.app.rows('SELECT id,name,path,error FROM libraries')
        for lib in libs:
            test=self.pool.submit(os.path.isdir,lib.pop('path'))
            try:lib['reachable']=test.result(timeout=2)
            except concurrent.futures.TimeoutError:lib['reachable']=None
        cfg=self.app.artwork.config()
        return dict(companion=self.companion(),libraries=libs,cacheFree=disks.free,cacheTotal=disks.total,lastBackup=last,
                    tmdb=bool(cfg.get('enabled') and cfg.get('token')),encoder=self.app.encoder.reason,maintenance=self.installed,
                    network=' · '.join(filter(None,[net.get('message',''),self.message])),networkUpdated=net.get('updated',''),updates=updates,
                    tvs=[f.result() for f in futures],phones=net.get('phones',[]),
                    requests=self.app.rows("SELECT id,ip,name,state FROM household_requests WHERE (state='waiting' AND created>?) OR (state IN ('allowed','approved') AND created>?) ORDER BY created DESC",(time.time()-900,time.time()-86400)))

    def pin_tv(self,data):
        kind,address,mac=data.get('kind'),data.get('address'),str(data.get('mac','')).lower()
        mac=re.sub('[:-]','',mac)
        if kind not in ('lg','roku','googletv') or not lan_address(address) or not re.fullmatch('[0-9a-f]{12}',mac) or int(mac[:2],16)%2 or int(mac,16)==0:
            raise self.error(400,'Enter the hardware address from the TV’s network settings.')
        known=self.app.one('SELECT 1 FROM cast_receivers r JOIN cast_receiver_hosts h ON r.id=h.receiver_id WHERE r.kind=? AND h.address=?',(kind,address))
        known=known or any(r.get('kind')==kind and r.get('address')==address for r in read_json(self.root/'network-status.json').get('devices',[]))
        if not known:raise self.error(404,'TV is no longer registered at that address.')
        with self.lock:
            pins=read_json(self.folder/'pins.json');pins[kind]={'address':address,'mac':mac};publish(self.folder/'pins.json',pins)
        return {'message':'Hardware address queued for verification on your home network.'}

    def fix(self,action):
        if action=='backup':return self.backup()
        if action=='rescan':return {'message':'Library scan requested','started':self.app.scan()}
        if action=='encoder':self.app.encoder.supported(force=True);return {'message':self.app.encoder.reason}
        if action=='tmdb':self.app.artwork._json('/configuration');return {'message':'TMDB accepted the configured key'}
        if action=='companion':
            if not self.installed:raise self.error(409,'Install the Windows household tasks first.')
            publish(self.folder/'recover-companion.json',{'requested':time.time()})
            return {'message':'Companion restart queued for a quiet window'}
        if action=='rediscover':
            if not self.installed:raise self.error(409,'Install the Windows household maintenance tasks first.')
            publish(self.folder/'discover.json',{'requested':time.time()})
            return {'message':'Rediscovery queued for the next maintenance tick'}
        if action=='cache':
            count=0
            for p in (self.app.cache/'downloads').glob('*.mp4'):
                try:
                    if p.stat().st_mtime<time.time()-48*3600:p.unlink();count+=1
                except OSError:pass
            return {'message':f'Removed {count} expired download copies'}
        raise self.error(400,'Unknown health action.')


class Enrollment(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,health):
        self.health=health
        super().__init__(address,EnrollmentPage)
    def verify_request(self,request,address):
        state=read_json(self.health.root/'network-status.json')
        return bool(lan_address(address[0]) and ipaddress.ip_address(address[0]) in ipaddress.ip_network(self.health.config['home']['subnet'])
                    and state.get('homeVerified') is True and 0<=time.time()-state.get('checkedAt',0)<180)


class EnrollmentPage(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def page(self,text,code=200):
        body=('<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Reel phone access</title>'
              '<h1>Reel phone access</h1>'+text).encode()
        self.send_response(code);self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store');self.send_header('Content-Security-Policy',"default-src 'none'; form-action 'self'; frame-ancestors 'none'")
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def do_GET(self):
        if self.path!='/':return self.page('Page unavailable',404)
        self.page('<form method="post"><label>Phone name <input name="name" maxlength="50" required></label><button>Request access</button></form>')
    def do_POST(self):
        try:
            self.connection.settimeout(5)
            if self.path!='/' or self.headers.get('Origin')!='http://'+self.headers.get('Host','') or self.headers.get('Transfer-Encoding'):
                return self.page('Open this page on your home Wi-Fi.',403)
            size=int(self.headers.get('Content-Length','0'))
            if not 1<=size<=512:return self.page('Invalid form.',400)
            fields=urllib.parse.parse_qs(self.rfile.read(size).decode())
            row=self.server.health.request_phone(self.client_address[0],fields.get('name',[''])[0])
            self.page('<p>Show the Reel administrator this approval code.</p><h2>'+row['code']+'</h2><p>After approval, open Reel and sign in.</p>')
        except (ValueError,UnicodeError):self.page('Invalid form.',400)
        except self.server.health.error as e:self.page(e.message,e.status)
