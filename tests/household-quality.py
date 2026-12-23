"""Exercise household workflows with two accounts, a real local TV gateway and disposable data."""
import contextlib
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request,urlopen
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import APIError,Artwork,Reel,Server,password_hash
from household_health import Enrollment,device_moves,read_json,publish
from screen_pairing import qr_png
from video_encoder import VideoEncoder
spec=importlib.util.spec_from_file_location('qa_gateway',ROOT/'tv-companion/gateway.py')
gw=importlib.util.module_from_spec(spec);spec.loader.exec_module(gw)


def main():
    with tempfile.TemporaryDirectory() as temp,patch.object(Artwork,'start_upgrade'):
        root=Path(temp);app=Reel(root/'data')
        http=Server(('127.0.0.1',0),app);base='http://127.0.0.1:'+str(http.server_port)
        tv=gw.TVServer(('127.0.0.1',0),base);comp='http://127.0.0.1:'+str(tv.server_port)
        for s in (http,tv):threading.Thread(target=s.serve_forever,daemon=True).start()
        try:
            app.health.config={'companionPort':tv.server_port}
            assert app.health.companion(), 'Health check must follow the configured companion port'
            with patch.dict(app.health.config,companionPort=0):
                assert not app.health.companion()
            def call(url,body=None,auth=None,extra=None):
                headers={'X-Reel-Request':'1','Content-Type':'application/json',**(extra or {})}
                if auth:headers.update(Cookie=auth[0],**{'X-Reel-CSRF':auth[1]})
                req=Request(url,headers=headers,data=None if body is None else json.dumps(body).encode())
                try:response=urlopen(req,timeout=12)
                except HTTPError as error:response=error
                with response:
                    raw=response.read()
                    obj=json.loads(raw) if 'application/json' in response.headers.get('Content-Type','') else raw
                    return response.status,obj,response.headers.get('Set-Cookie','').split(';')[0]
            for name,admin in [('owner',1),('viewer',0)]:
                app.write('INSERT INTO users VALUES (?,?,?,?)',(name,name,password_hash('household-demo'),admin))
            def login(name):
                status,me,cookie=call(base+'/api/login',{'name':name,'password':'household-demo'})
                assert status==200;return cookie,me['csrf']
            owner,viewer=login('owner'),login('viewer')
            app.write("INSERT INTO libraries(id,name,path,kind) VALUES (1,'Test shows',?,'tv')",(str(root),))
            item='a'*32
            app.write("INSERT INTO items(id,library_id,path,title,series,season,episode,duration,video,audio,container,streams,mtime,size) VALUES(?,1,'show.mkv','The Lost Comp','Demo',1,0,1250,'h264','aac','.mkv','[]',1,18)",(item,))
            code,pair,_=call(comp+'/api/pair/start',{'device':'LG TV'});assert code==201,(code,pair)
            assert call(comp+pair['image'])[1].startswith(b'\x89PNG')
            sample=root/'sample.png';sample.write_bytes(qr_png(base+'/#pair='+pair['code']))
            if shutil.which('zbarimg'):
                decoded=subprocess.check_output(['zbarimg','-q','--raw',str(sample)],stderr=subprocess.DEVNULL).decode().strip()
                assert decoded==base+'/#pair='+pair['code']
            assert call(comp+'/api/pair/poll',pair)[1]=={'pending':True}
            assert call(base+'/api/pair/review',pair,viewer)[1]['accounts']==[{'id':'viewer','name':'viewer'}]
            assert call(base+'/api/pair/approve',dict(code=pair['code'],account='owner'),viewer)[0]==403
            assert call(base+'/api/pair/approve',dict(code=pair['code'],account='viewer'),owner)[0]==200
            code,approved,cookie=call(comp+'/api/pair/poll',pair)
            assert code==200 and approved['id']=='viewer' and cookie
            assert call(comp+'/api/me',auth=(cookie,approved['csrf']))[1]['id']=='viewer'
            assert call(comp+'/api/pair/poll',pair)[0]==404
            print('The gateway delivered a QR, the phone approved a viewer, and the TV received one session.')
            queue=call(base+'/api/admin/doctor',auth=owner)[1]['items'];assert len(queue)==1
            assert call(base+'/api/admin/doctor',auth=viewer)[0]==403
            fake={'episodes':[{'id':541,'name':'The Lost Compass','episode_number':1,'runtime':21,'overview':'Episode description from TMDB.'}]}
            with patch.object(app.artwork,'config',return_value={'enabled':True,'token':'dummy'}),patch.object(app.artwork,'search',return_value={'results':[dict(id=2,name='Demo',poster_path='/p.jpg')]}),patch.object(app.artwork,'_json',return_value=fake):
                opts=call(base+'/api/admin/doctor/suggest?id='+item,auth=owner)[1]['options']
            assert opts[0]['title']=='The Lost Compass' and 'runtime' in opts[0]['reason']
            change={**queue[0],**opts[0]}
            assert call(base+'/api/admin/doctor/apply',{'changes':[change,{**change,'revision':'old'}]},owner)[0]==409
            assert app.item(item)['episode']==0
            assert call(base+'/api/admin/doctor/apply',{'changes':[change]},owner)[0]==200
            app.write("UPDATE items SET title='Old',episode=0 WHERE id=?",(item,))
            assert app.one('SELECT tmdb_id FROM doctor_metadata')['tmdb_id']==541 and app.item(item)['overview'].startswith('Episode description')
            assert app.item(item)['title']=='The Lost Compass' and app.item(item)['episode']==1
            print('Doctor ranked TMDB episode candidates, rolled back a stale batch, and preserved an accepted edit during rescan.')
            # Exercise the real handler on loopback with a synthetic source address.
            class TestEnrollment(Enrollment):
                def get_request(self):
                    connection, (_, port) = super().get_request()
                    return connection, ('10.23.45.7', port)
            app.health.root=root/'manager';app.health.root.mkdir()
            app.health.config['home']={'subnet':'10.23.45.0/24'}
            publish(app.health.root/'network-status.json',{'homeVerified':True,'checkedAt':time.time()})
            enrollment=TestEnrollment(('127.0.0.1',0),app.health)
            threading.Thread(target=enrollment.serve_forever,daemon=True).start()
            try:
                connection=HTTPConnection('127.0.0.1',enrollment.server_port,timeout=3)
                origin='http://127.0.0.1:'+str(enrollment.server_port)
                connection.request('POST','/',body='name=Example+handset',headers={'Origin':origin,'Content-Type':'application/x-www-form-urlencoded'})
                reply=connection.getresponse();assert reply.status==200 and b'approval code' in reply.read();connection.close()
                assert app.one('SELECT name FROM household_requests WHERE ip=?',('10.23.45.7',))['name']=='Example handset'
                app.write('DELETE FROM household_requests WHERE ip=?',('10.23.45.7',))
                print('The enrollment page recorded the fixture address and returned its confirmation code.')
            finally:enrollment.shutdown();enrollment.server_close()
            req=app.health.request_phone('10.23.45.77','Guest phone')
            assert call(base+'/api/admin/health/phone',{'id':req['id'],'allow':True,'code':'wrong'},owner)[0]==400
            assert call(base+'/api/admin/health/phone',{'id':req['id'],'allow':True,'code':req['code']},owner)[0]==200
            assert read_json(app.health.folder/'approved.json')=={'phones':['10.23.45.77']}
            app.health.sync_phones({'phones':['10.23.45.77']})
            assert app.one('SELECT state FROM household_requests')['state']=='allowed'
            app.write("INSERT INTO cast_receivers(id,user_id,token_hash,name,kind) VALUES('display-a','viewer','test','Display A','lg')")
            app.write("INSERT INTO cast_receiver_hosts VALUES('display-a','10.23.45.20')")
            app.write("INSERT INTO cast_tv_links VALUES('lg','10.23.45.20','fixture')")
            for new in ('10.23.45.21','10.23.45.22','10.23.45.20'):
                device_moves(app,[dict(kind='lg',original='10.23.45.20',address=new)])
                assert app.one('SELECT address FROM cast_receiver_hosts')['address']==new and app.casting._link('lg',new)=='fixture'
            assert call(base+'/api/admin/health/fix',{'action':'backup'},owner)[0]==200
            with patch.object(app.health,'tv_state',side_effect=lambda row:row):
                health=call(base+'/api/admin/health',auth=owner)[1]
            assert health['lastBackup']>0 and health['libraries'][0]['reachable']
            print('Phone approvals require the displayed code. TV address moves retain pairing, and the catalogue backup passed SQLite checks.')
            key={'X-Reel-Maintenance':app.health.key}
            with app.health.transfer():
                assert not call(base+'/api/maintenance/window',{'action':'hold'},extra=key)[1]['held']
            app.health.last_media=0
            assert call(base+'/api/maintenance/window',{'action':'hold'},extra=key)[1]['held']
            with contextlib.suppress(APIError):
                with app.health.transfer():raise AssertionError('New playback started during cutover')
            assert call(base+'/api/maintenance/window',{'action':'release'},extra=key)[0]==200
            if os.getenv('REEL_QOL_BROWSER'):
                app.write("DELETE FROM doctor_edits");app.write("UPDATE items SET episode=0 WHERE id=?",(item,))
                subprocess.run(['node',str(ROOT/'tests/household-quality.browser.cjs'),base,comp],check=True,timeout=100)
        finally:
            for s in (tv,http):s.shutdown();s.server_close()
            app.close()


if __name__=='__main__':main()
