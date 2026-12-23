"""Build or apply Reel release bundles. The Windows scheduled worker runs as the installation owner."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import zipfile

CORE={'server.py','artwork.py','network_policy.py','dvd.py','casting.py','tv_control.py','media_analysis.py',
      'offline_media.py','playback_connect.py','video_encoder.py','library_doctor.py','screen_pairing.py',
      'household_health.py','qrcodegen.py','LICENSE','THIRD-PARTY-NOTICES.md','windows/ReelSubtitleOcr.exe'}
TV={'gateway.py','LICENSE','THIRD-PARTY-NOTICES.md'}
# Some standalone companion distributions include a separate address resolver.
TV_EXTRA={'cast_address.py'}
VERSION=re.compile(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}')
# A local preview, diagnostic page or sign-in fixture must never enter an update.
PLAYER = {
    'web/vendor/Apache-2.0.LICENSE', 'web/vendor/hls.LICENSE',
    'web/vendor/hls.dependencies.LICENSE', 'web/vendor/hls.min.js.gz',
}
WEB = PLAYER | {'web/' + name for name in """
app.js artwork-ui.js book-player.js cast.css cast.js connect-client.js continuous.js
experience.css experience.js home.css home.js horizon.svg household.js icon.svg index.html
library-tools.css library-tools.js media-markers.js player-fullscreen.css
player-fullscreen.js style.css subsections.css subsections.js update-client.js
""".split()}
TV_WEB = PLAYER | {'web/' + name for name in """
app.js cast-receiver.js connect-client.js icon.svg index.html logic.js
media-markers.js style.css update-client.js
""".split()}
REQUIRED = ({'server/' + name for name in CORE | WEB}
            | {'companion/' + name for name in TV | TV_WEB}
            | {'companion/web/release.json'})
OPTIONAL = {'companion/' + name for name in TV_EXTRA}
FLAGS=0x08000000 if os.name=='nt' else 0


def allowed(name):
    return name in REQUIRED or name in OPTIONAL


def digest(source):
    return hashlib.sha256(source).hexdigest()


def pack(core,tv,target,version):
    if not VERSION.fullmatch(version):raise ValueError('Invalid release version')
    files={}
    for side,root,fixed in [('server',core,CORE | WEB),('companion',tv,TV | TV_WEB)]:
        src=sorted(fixed)
        if side=='companion':
            src.extend(name for name in TV_EXTRA if (root/name).is_file())
        for rel in src:
            name=side+'/'+rel
            if not allowed(name):raise ValueError('Unexpected release member '+name)
            source=root/rel
            if source.resolve(strict=True) != root.resolve()/rel:raise ValueError('Linked release member '+name)
            data=source.read_bytes()
            if rel=='web/update-client.js':
                data=re.sub(rb"const bundled='[0-9.]+?';",f"const bundled='{version}';".encode(),data,count=1)
            files[name]=data
    files['companion/web/release.json']=json.dumps({'version':version}).encode()
    if not REQUIRED<=files.keys():raise ValueError('Release is incomplete')
    with zipfile.ZipFile(target,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('release.json',json.dumps({'version':version,'files':{k:digest(v) for k,v in files.items()}}))
        for key,data in sorted(files.items()):z.writestr(key,data)


def unpack(bundle,stage):
    with zipfile.ZipFile(bundle) as z:
        info=z.infolist()
        if len(info)>3000 or sum(r.file_size for r in info)>300*1024**2 or z.getinfo('release.json').file_size>1024**2:
            raise ValueError('Oversized release')
        names=[r.filename for r in info]
        if len(set(n.casefold() for n in names))!=len(names):raise ValueError('Duplicate member')
        m=json.loads(z.read('release.json'));files=m['files'];version=m['version']
        if not VERSION.fullmatch(version) or set(names)!=set(files)|{'release.json'} or not REQUIRED<=files.keys():raise ValueError('Incomplete manifest')
        for name,checksum in files.items():
            if not allowed(name):raise ValueError('Unexpected release path')
            data=z.read(name)
            if digest(data)!=checksum:raise ValueError('Release digest mismatch: '+name)
            path=stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
        return m


def document(path,default=None):
    try:return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:return default


def record(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',delete=False,dir=path.parent) as stream:
        json.dump(value,stream);stream.flush();os.fsync(stream.fileno())
    os.replace(stream.name,path)


def dbcopy(source,target):
    with contextlib.closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=8)) as db,contextlib.closing(sqlite3.connect(target)) as out:
        db.backup(out)
        if out.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Catalogue integrity check failed')


def get(url):
    with urllib.request.urlopen(url,timeout=3) as r:return json.load(r)


def wait_for(check,seconds=45):
    last=''
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        try:
            if check():return
        except (OSError,ValueError) as error:last=str(error)
        time.sleep(.25)
    raise RuntimeError('Timed out waiting for Reel. '+last)


def unused_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));return sock.getsockname()[1]


@contextlib.contextmanager
def child(cmd,where):
    proc=subprocess.Popen(cmd,cwd=where,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=FLAGS)
    try:yield proc
    finally:
        proc.terminate()
        try:proc.wait(timeout=8)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()


class WindowsRuntime:
    def __init__(self,settings):
        self.settings=settings
        self.install=Path(settings['install'])
        self.data=self.install/'data'
        self.python=str(self.install/'python'/'python.exe')
        self.base='http://127.0.0.1:'+str(settings['port'])
        self.tvbase='http://127.0.0.1:'+str(settings.get('companionPort',8098))

    def check(self,version):
        return get(self.base+'/api/status').get('version')==version and get(self.tvbase+'/tv/release.json').get('version')==version

    def companion_ready(self):
        if self.settings.get('companionTask') != 'Reel TV Companion (Signed In)':
            return True
        try:
            return get(self.tvbase+'/api/status').get('app') == 'ReelMedia'
        except (OSError, ValueError):
            return False

    def window(self,action):
        if not get(self.base+'/api/status').get('features',{}).get('householdQuality'):
            # Initial upgrade from 2.6/2.7. An older server has no drain endpoint.
            # Use a longer quiet window, including recent direct-play progress and independent HLS jobs.
            db=self.data/'reel.db'
            with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
                recent=c.execute('SELECT MAX(updated) FROM progress').fetchone()[0] or 0
            busy=recent>time.time()-600 or any((self.data/'cache').glob('job-*'))
            if not busy and os.name=='nt':
                result=subprocess.run([str(Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'),
                    '-NoProfile','-NonInteractive','-Command',
                    f"@(Get-NetTCPConnection -State Established -LocalPort {int(self.settings['port'])},{int(self.settings.get('companionPort',8098))} -ErrorAction SilentlyContinue).Count"],
                    capture_output=True,timeout=12,creationflags=FLAGS)
                count=result.stdout.decode().strip()
                busy=not count.isdigit() or int(count)>0
            return not busy
        secret=(self.data/'household'/'maintenance-key').read_text().strip()
        req=urllib.request.Request(self.base+'/api/maintenance/window',data=json.dumps({'action':action}).encode(),
              headers={'X-Reel-Request':'1','Content-Type':'application/json','X-Reel-Maintenance':secret})
        with urllib.request.urlopen(req,timeout=4) as r:reply=json.load(r)
        return not reply['busy'] and (action!='hold' or reply['held'])

    def task(self,verb):
        subprocess.run(['schtasks.exe','/Run','/TN','Reel Household '+verb],check=True,capture_output=True,timeout=10,creationflags=FLAGS)
        if verb=='Stop':
            def down():
                for url in (self.base,self.tvbase):
                    try:
                        with socket.create_connection(('127.0.0.1',int(url.rsplit(':',1)[1])),timeout=.3):return False
                    except OSError:pass
                return True
            wait_for(down)
        else:
            def up():
                with urllib.request.urlopen(self.tvbase+'/tv/',timeout=2) as page:
                    return page.status==200 and get(self.base+'/api/status').get('app')=='ReelMedia'
            wait_for(up,70)

    def shadow(self,stage,version):
        folder=stage/'rehearsal';folder.mkdir()
        dbcopy(self.data/'reel.db',folder/'reel.db')
        with contextlib.closing(sqlite3.connect(folder/'reel.db')) as c:
            if c.execute("SELECT 1 FROM sqlite_master WHERE name='artwork_settings'").fetchone():
                c.execute("DELETE FROM artwork_settings WHERE name='tmdb'");c.commit()
        # Embeddable Python omits the script's directory from sys.path.
        loader="import pathlib,runpy,sys;script=sys.argv.pop(1);sys.path.insert(0,str(pathlib.Path(script).parent));runpy.run_path(script,run_name='__main__')"
        p=unused_port();core='http://127.0.0.1:'+str(p)
        with child([self.python,'-I','-c',loader,str(stage/'server/server.py'),'--host','127.0.0.1','--port',str(p),'--data',str(folder)],stage/'server'):
            wait_for(lambda:get(core+'/api/status').get('version')==version,30)
            t=unused_port();tv='http://127.0.0.1:'+str(t)
            with child([self.python,'-I','-c',loader,str(stage/'companion/gateway.py'),'--host','127.0.0.1','--port',str(t),'--upstream',core],stage/'companion'):
                wait_for(lambda:get(tv+'/api/status').get('version')==version and get(tv+'/tv/release.json')['version']==version,20)
                with urllib.request.urlopen(core+'/household.js',timeout=3) as r:
                    if b'ReelHousehold' not in r.read():raise ValueError('Candidate web application is incomplete')


class Updater:
    def __init__(self,settings,platform):
        self.runtime=platform
        self.work=Path(settings['workspace']);self.inbox=self.work/'inbox';self.tx=self.work/'transaction.json'
        self.roots={'server':Path(settings['install']),'companion':Path(settings['companion'])}
        self.data=self.roots['server']/'data';self.health=self.data/'household'
        self.state=self.health/'update-status.json'
        self.inbox.mkdir(parents=True,exist_ok=True)

    def status(self,message,**values):
        record(self.state,dict(message=message,at=time.time(),**values))

    def destination(self,name):
        side,rel=name.split('/',1);root=self.roots[side].resolve()
        path=root/rel
        if path.resolve()!=path or not path.resolve().is_relative_to(root):raise ValueError('Linked release destination')
        return path

    def rollback(self,journal):
        backup=Path(journal['backup'])
        if journal['phase']=='applying':
            self.runtime.task('Stop')
            for name,existed in journal['previous'].items():
                dest=self.destination(name)
                if existed:shutil.copy2(backup/name,dest)
                else:dest.unlink(missing_ok=True)
            for ext in ('-shm','-wal'):Path(str(self.data/'reel.db')+ext).unlink(missing_ok=True)
            shutil.copy2(backup/'reel.db',self.data/'reel.db')
        (self.health/'switching.json').unlink(missing_ok=True)
        self.runtime.task('Start')
        self.status('Previous release restored',backup=str(backup))
        self.tx.unlink()

    def tick(self):
        with (self.work/'worker.lock').open('a+b') as lock:
            if not lock.tell():lock.write(b'0');lock.flush()
            lock.seek(0)
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:return
            self.apply_pending()

    def apply_pending(self):
        journal=document(self.tx)
        if journal:
            self.rollback(journal);return
        request=document(self.health/'recover-companion.json',{}).get('requested',0)
        finished=self.work/'companion-recovered.json'
        if request and request!=document(finished,{}).get('requested') and self.runtime.window('hold'):
            try:
                self.runtime.task('Companion');record(finished,{'requested':request})
            finally:self.runtime.window('release')
        bundles=sorted(self.inbox.glob('*.zip'))
        if not bundles:return
        if not self.runtime.companion_ready():
            self.status('Waiting for the signed-in TV companion')
            return
        for name in ('server/server.py','server/web/index.html','companion/gateway.py','companion/web/index.html'):
            if not self.destination(name).is_file():
                self.status('Waiting for a recoverable installation. Missing rollback file: '+name)
                return
        bundle=bundles[0]
        with bundle.open('rb') as stream:signature=hashlib.file_digest(stream,'sha256').hexdigest()
        prev=document(self.state,{})
        if prev.get('failed')==signature:
            held=self.work/'failed';held.mkdir(exist_ok=True);os.replace(bundle,held/bundle.name);return
        if not self.runtime.window('check'):
            self.status('Waiting for a quiet playback window',bundle=bundle.name);return
        quiet=self.work/'quiet.json';stamp=document(quiet,{})
        if stamp.get('bundle')!=signature or prev.get('message')=='Waiting for a quiet playback window':
            record(quiet,{'bundle':signature,'since':time.time()});self.status('Confirming quiet window',bundle=bundle.name);return
        if time.time()-stamp.get('since',0)<120:return
        try:
            with tempfile.TemporaryDirectory(dir=self.work) as tmp:
                stage=Path(tmp);candidate=stage/'candidate.zip';shutil.copyfile(bundle,candidate)
                with candidate.open('rb') as stream:
                    if hashlib.file_digest(stream,'sha256').hexdigest()!=signature:raise ValueError('Release changed while staging')
                manifest=unpack(candidate,stage);version=manifest['version']
                current=get(self.runtime.base+'/api/status')['version']
                if tuple(map(int,version.split('.')))<=tuple(map(int,current.split('.'))):
                    raise ValueError('The staged version must be newer than '+current)
                self.status('Checking candidate beside the running server',version=version)
                self.runtime.shadow(stage,version)
                if not self.runtime.companion_ready():
                    self.status('Waiting for the signed-in TV companion')
                    return
                if not self.runtime.window('hold'):
                    self.status('Waiting for a quiet playback window',bundle=bundle.name);return
                backup=self.roots['server']/'backups'/('before-'+version+'-'+uuid.uuid4().hex[:10])
                backup.mkdir(parents=True)
                journal={'phase':'stopping','backup':str(backup),'previous':{}}
                record(self.tx,journal)
                self.runtime.task('Stop')
                for name in manifest['files']:
                    dest=self.destination(name);existed=dest.is_file();journal['previous'][name]=existed
                    if existed:
                        saved=backup/name;saved.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,saved)
                dbcopy(self.data/'reel.db',backup/'reel.db')
                journal['phase']='applying';record(self.tx,journal)
                record(self.health/'switching.json',{'until':time.time()+300})
                for name in manifest['files']:
                    dest=self.destination(name);dest.parent.mkdir(parents=True,exist_ok=True)
                    tmpfile=dest.with_name(dest.name+'.'+uuid.uuid4().hex+'.tmp')
                    try:shutil.copy2(stage/name,tmpfile);os.replace(tmpfile,dest)
                    finally:tmpfile.unlink(missing_ok=True)
                self.runtime.task('Start');wait_for(lambda:self.runtime.check(version),20)
                self.tx.unlink() # promotion is committed before reopening writes
                (self.health/'switching.json').unlink(missing_ok=True)
                self.status('Installed '+version,backup=str(backup),version=version)
                done=self.work/'installed';done.mkdir(exist_ok=True);os.replace(bundle,done/bundle.name)
        except Exception as error:
            if self.tx.exists():self.rollback(document(self.tx))
            self.status('Update stopped: '+str(error)[:230],failed=signature)
            raise


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest='command',required=True)
    packer=sub.add_parser('pack');packer.add_argument('core',type=Path);packer.add_argument('companion',type=Path);packer.add_argument('zip',type=Path);packer.add_argument('version')
    worker=sub.add_parser('tick');worker.add_argument('settings',type=Path)
    args=cli.parse_args()
    if args.command=='pack':pack(args.core,args.companion,args.zip,args.version)
    else:
        settings=document(args.settings)
        Updater(settings,WindowsRuntime(settings)).tick()
