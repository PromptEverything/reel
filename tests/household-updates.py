"""Run the real bundle, shadow servers, quiet gate, promotion and rollback on disposable ports."""
import contextlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'windows'))
import household_updates as u


class Fixture(u.WindowsRuntime):
    def __init__(self,settings):
        super().__init__(settings);self.port=settings['port'];self.tvport=settings['companionPort']
        self.python=sys.executable
        self.tv=Path(settings['companion'])
        self.procs=contextlib.ExitStack()
        self.fail=False
        self.allow=True
    def window(self,action):
        return self.allow and super().window(action)
    def task(self,verb):
        if verb=='Stop':self.procs.close();return
        self.procs.enter_context(u.child([self.python,'server.py','--data',str(self.data),'--port',str(self.port)],self.install))
        self.procs.enter_context(u.child([self.python,'gateway.py','--port',str(self.tvport),'--upstream',self.base],self.tv))
        u.wait_for(lambda:u.get(self.base+'/api/status').get('app')=='ReelMedia' and u.get(self.tvbase+'/api/status').get('app')=='ReelMedia',8)
    def check(self,version):
        if self.fail:raise RuntimeError('Synthetic post-switch verification failure')
        return super().check(version)


def ready(worker,bundle):
    worker.tick()
    u.record(worker.work/'quiet.json',{'bundle':u.digest(bundle.read_bytes()),'since':time.time()-180})


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp);cfg=dict(install=str(root/'server'),companion=str(root/'companion'),port=u.unused_port(),companionPort=u.unused_port(),workspace=str(root/'updates'))
        cfg['companionTask']='Reel TV Companion (Signed In)'
        fixture=Fixture(cfg);worker=u.Updater(cfg,fixture)
        bundle=worker.inbox/'release.zip'
        tv=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'tv-companion'
        # This exercises transfer and rollback only. OCR is never invoked.
        core=root/'source'
        (core/'windows').mkdir(parents=True)
        for rel in u.CORE:
            if rel=='windows/ReelSubtitleOcr.exe':
                (core/rel).write_bytes(b'Inert OCR fixture')
            else:
                shutil.copyfile(ROOT/rel,core/rel)
        shutil.copytree(ROOT/'web',core/'web')
        (core/'web'/'private-preview.js').write_bytes(b'local-only test fixture')
        u.pack(core,tv,bundle,'2.8.2')
        with zipfile.ZipFile(bundle) as archive:
            assert 'server/web/private-preview.js' not in archive.namelist()
            assert b'local-only test fixture' not in (archive.read(path) for path in archive.namelist())
        assert not u.allowed('companion/web/private-preview.svg')
        assert not u.allowed('server/web/local.html')
        assert not u.allowed('server/web/../settings.json')
        staging=root/'initial';u.unpack(bundle,staging)
        shutil.copytree(staging/'server',fixture.install);shutil.copytree(staging/'companion',fixture.tv)
        code=fixture.install/'server.py';code.write_text(code.read_text(encoding="utf-8").replace("VERSION = '2.8.2'","VERSION = '2.8.1'"),encoding="utf-8")
        (fixture.tv/'web/release.json').write_text('{"version":"2.8.1"}',encoding="utf-8")
        marker=fixture.install/'local-settings.txt';marker.write_text('keep',encoding="utf-8")
        bad=root/'incomplete.zip'
        with zipfile.ZipFile(bad,'w') as z:z.writestr('release.json','{"version":"2.8.2","files":{}}')
        try:u.unpack(bad,root/'bad');raise AssertionError('Incomplete bundle accepted')
        except ValueError:pass
        fixture.task('Start')
        try:
            with patch.object(fixture,'companion_ready',return_value=False):
                worker.tick()
                assert 'signed-in TV companion' in u.document(worker.state)['message']
                assert bundle.exists() and fixture.check('2.8.1') and not worker.tx.exists()
            with contextlib.closing(sqlite3.connect(fixture.data/'reel.db')) as db, db:
                db.execute("INSERT INTO users VALUES ('already','Household','fixture',1)")
            gateway=fixture.tv/'gateway.py'
            original=gateway.read_bytes();gateway.unlink()
            worker.tick();assert 'Missing rollback file' in u.document(worker.state)['message'] and fixture.check('2.8.1')
            gateway.write_bytes(original)
            fixture.allow=False;worker.tick();assert 'quiet' in u.document(worker.state)['message'] and fixture.check('2.8.1')
            fixture.allow=True;ready(worker,bundle);worker.tick()
            assert fixture.check('2.8.2') and not worker.tx.exists() and not bundle.exists() and marker.read_text(encoding="utf-8")=='keep'
            print('Busy playback deferred the release. The candidate ran beside the original, then both applications switched.')
            candidate=staging/'server/server.py';candidate.write_text(candidate.read_text(encoding="utf-8").replace("VERSION = '2.8.2'","VERSION = '2.8.3'"),encoding="utf-8")
            u.pack(staging/'server',staging/'companion',bundle,'2.8.3')
            ready(worker,bundle)
            fixture.fail=True
            try:worker.tick();raise AssertionError('Broken release was promoted')
            except RuntimeError as error:assert 'Synthetic' in str(error)
            fixture.fail=False
            assert fixture.check('2.8.2') and not worker.tx.exists() and not (worker.health/'switching.json').exists()
            with contextlib.closing(sqlite3.connect(fixture.data/'reel.db')) as db:
                assert db.execute('SELECT name FROM users').fetchall()==[('Household',)]
            assert u.document(worker.state)['failed']==u.digest(bundle.read_bytes())
            print('A post-switch failure restored the previous code, companion and consistent database. The failed release was held.')
        finally:fixture.task('Stop')


if __name__=='__main__':main()
