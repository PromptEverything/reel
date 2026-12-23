"""Exercise playback handoffs, local analysis and phone download APIs on disposable media."""
import json
import math
import os
from pathlib import Path
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import wave
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import Artwork, Reel, Server, digest
from media_analysis import credit_roll


def melody(seed, duration):
    rng=random.Random(seed); audio=bytearray()
    for _ in range(duration*4):
        f=rng.choice((183,214,268,343,419,530,604,756,840))
        g=rng.choice((115,137,176,210,251,319))
        for i in range(2000):
            audio.extend(struct.pack('<h',int(6200*math.sin(2*math.pi*f*i/8000)+5100*math.sin(2*math.pi*g*i/8000))))
    return audio


def make_episode(root,n,ffmpeg):
    head=n*5
    with wave.open(str(root/'sound.wav'),'wb') as w:
        w.setparams((1,2,8000,0,'NONE','not compressed'))
        for seed,secs in [(10+n,head),(80,23),(100+n,60),(90,23)]:
            w.writeframes(melody(seed,secs))
    file=root/('Example S01E%02d.mp4'%n)
    subprocess.run([ffmpeg,'-v','error','-y','-f','lavfi','-i','color=blue:size=160x90:rate=5','-i',str(root/'sound.wav'),
                    '-shortest','-c:v','libx264','-threads','1','-c:a','aac',str(file)],check=True)
    file.with_suffix('.srt').write_bytes(b'1\r\n00:00:07,000 --> 00:00:09,500\r\nFind the silver compass.\r\n')
    return file


def main():
    ffmpeg=os.environ.get('REEL_FFMPEG') or shutil.which('ffmpeg')
    ffprobe=os.environ.get('REEL_FFPROBE') or shutil.which('ffprobe')
    assert ffmpeg and ffprobe
    with tempfile.TemporaryDirectory() as temp,patch.object(Artwork,'start_upgrade'):
        root=Path(temp);shows=root/'shows';shows.mkdir()
        app=Reel(root/'data',ffmpeg,ffprobe);http=None
        try:
            app.write("INSERT INTO libraries(id,name,path,kind) VALUES(1,'Shows',?,'tv')",(str(shows),))
            ids=[]
            for n in [1,2]:
                path=make_episode(shows,n,ffmpeg);key=digest(str(path))[:32];ids.append(key)
                probe=json.loads(subprocess.check_output([ffprobe,'-v','error','-show_streams','-show_format','-of','json',str(path)]))
                app.write("INSERT INTO items(id,library_id,path,title,series,season,episode,duration,width,height,video,audio,container,streams,mtime,size) VALUES(?,1,?,?,'Example',1,?,?,160,90,'h264','aac','.mp4',?,?,?)",
                          (key,str(path),'Episode '+str(n),n,float(probe['format']['duration']),json.dumps(probe['streams']),path.stat().st_mtime,path.stat().st_size))
                app.analysis.analyze(app.item(key))
            for n,key in enumerate(ids,1):
                m=json.loads(app.analysis.info(app.item(key))['markers'])
                assert m['frames']>4 and abs(m['intro'][0]-n*5)<4 and abs(m['intro'][1]-(n*5+23))<4,m
                assert abs(m['credits'][0]-(n*5+83))<5,m
            # Dark pictures alone cannot be tagged as a credits roll.
            assert credit_roll(bytes(96*54*20),60) is None
            print('Shared intros and credits at different timestamps; seek frames generated.')
            for user in ('viewer','other'):
                app.write('INSERT INTO users VALUES (?,?,?,0)',(user,user,'!'))
                app.write('INSERT INTO sessions VALUES (?,?,?,?)',(digest(user),user,user+'-csrf',time.time()+300))
            http=Server(('127.0.0.1',0),app);threading.Thread(target=http.serve_forever,daemon=True).start()
            base='http://127.0.0.1:'+str(http.server_port)
            def req(path,data=None,user='viewer',headers=None):
                auth={'Cookie':'reel_session='+user,'X-Reel-Request':'1','X-Reel-CSRF':user+'-csrf','Content-Type':'application/json'}
                if headers:auth.update(headers)
                request=Request(base+path,data=None if data is None else json.dumps(data).encode(),headers=auth)
                try:
                    with urlopen(request,timeout=10) as reply:
                        raw=reply.read()
                        return reply.status,json.loads(raw) if 'application/json' in reply.headers['Content-Type'] else raw
                except HTTPError as e:return e.code,None
            item='/api/items/'+ids[0]
            assert req('/api/dialogue?q=silver%20compass')[1][0]['start']==7
            assert len(req('/api/dialogue?q=silver%20compass')[1])==2
            assert req(item+'/preview/0')[1].startswith(b'\xff\xd8')
            assert req(item+'/preview/999')[0]==404
            # Two libraries can carry different cuts of the same episode.
            editions=root/'editions';editions.mkdir()
            app.write("INSERT INTO libraries(id,name,path,kind) VALUES(2,'Other editions',?,'tv')",(str(editions),))
            alternate=digest('alternate')[:32]
            app.write("INSERT INTO items(id,library_id,path,title,series,season,episode) VALUES(?,2,?,'Pilot','Example',1,1)",
                      (alternate,str(editions/'pilot.mp4')))
            assert [row['id'] for row in req(item+'/season')[1]]==ids
            app.write('DELETE FROM libraries WHERE id=2')
            assert req(item+'/subtitles/sidecar-0')[1].startswith(b'WEBVTT')
            # This 5 fps source has a 50 second GOP. After a seek, the first
            # segment must be independently playable within the HTTP timeout.
            for position in (0,30):
                started=time.monotonic()
                job=app.start_job(app.item(ids[0]),app.session('viewer'),position,'auto',None)
                try:
                    status,playlist=req(job['url'])
                    elapsed=time.monotonic()-started
                    assert status==200 and b'#EXTINF:4.000000,' in playlist, (status,playlist)
                    assert req(job['url'].replace('index.m3u8','000000.ts'))[0]==200
                    print(f'First four-second HLS segment at {position}s in {elapsed:.2f}s.')
                finally:
                    app.stop_job(job['id'])
            poll='/api/connect/poll'
            source={'client':'tv','name':'TV','state':'paused','item':ids[0],'position':27,'duration':111}
            target={'client':'phone','name':'Phone','state':'idle'}
            src=req(poll,source)[1]['id'];dst=req(poll,target)[1]['id']
            def command(action,**args):return req('/api/connect/control',dict(screen=src,action=action,**args))
            assert req('/api/connect/screens',user='other')[1]==[]
            assert req('/api/connect/control',{'screen':src,'action':'pause'},'other')[0]==404
            assert command('move',to=dst)[0]==200
            first=req(poll,target)[1]['command'];assert first['position']==27 and first['action']=='open'
            assert req(poll,target)[1]['command']['id']==first['id'] and req(poll,source)[1]['command'] is None
            target.update(state='paused',item=ids[0],duration=111,position=27,ack=first['id'])
            req(poll,target);stop=req(poll,source)[1]['command'];assert stop['action']=='stop'
            source['ack']=stop['id'];req(poll,source)
            assert command('join',to=dst)[0]==200
            joined=req(poll,target)[1];assert joined['sync']['position']==27
            target['ack']=joined['command']['id'];req(poll,target)
            assert req('/api/connect/control',{'screen':dst,'action':'seek','value':48})[0]==200
            assert req(poll,source)[1]['command']['value']==48
            # A moved follower must not reopen its former leader's title after stopping.
            third=dict(client='laptop',state='idle')
            laptop=req(poll,third)[1]['id']
            assert req('/api/connect/control',{'screen':dst,'action':'move','to':laptop})[0]==200
            opening=req(poll,third)[1]['command']
            assert req(poll,target)[1]['sync']['item']==ids[0]
            req(poll,dict(third,ack=opening['id'],state='paused',item=ids[0],duration=111,position=27))
            stopping=req(poll,target)[1]['command']
            assert stopping['action']=='stop'
            idle=req(poll,dict(client='phone',state='idle',ack=stopping['id']))[1]
            assert idle['sync'] is None and idle['command'] is None
            print('Account isolation, handoff acknowledgement, shared clock and follower controls passed.')
            path=item+'/download/480'
            # Preparation failures must not be confused with the server's busy 503.
            failed_key,_=app.downloads.paths(app.item(ids[0]),'720')
            with app.downloads.lock:
                app.downloads.states[failed_key]=('failed',time.monotonic())
            assert req(item+'/download/720',{})[0]==422
            with app.downloads.lock:
                app.downloads.states[failed_key]=('failed',time.monotonic()-180)
            assert req(item+'/download/720',{})[0]==422
            assert req(item+'/download/720',{'retry':'false'})[0]==422
            assert req(item+'/download/720',{'retry':True})[1]['state']=='queued'
            assert req(path)[0]==404 and req(item+'/download/900',{})[0]==400
            for _ in range(160):
                code,job=req(path,{});assert code==200,(code,job)
                if job['state']=='ready':break
                time.sleep(.2)
            assert job['state']=='ready'
            assert req(path+'?revision=outdated')[0]==409
            status,part=req(path+'?revision='+job['revision'],headers={'Range':'bytes=0-31'})
            assert status==206 and b'ftyp' in part
            assert req(path,headers={'Cookie':''})[0]==401
            app.write('UPDATE items SET episode=5 WHERE id=?',(ids[1],))
            assert req('/api/items?kind=tv&series=Example&seasonIndex=1&limit=1')[1]['seasons']==[{'season':1,'offset':0,'gaps':[[2,4]]}]
            app.write('UPDATE items SET season=2,episode=1 WHERE id=?',(ids[1],))
            assert req('/api/items?kind=tv&series=Example&seasonIndex=1&limit=1')[1]['seasons'][1]=={'season':2,'offset':1,'gaps':[]}
            season=req('/api/items?kind=tv&series=Example&seasonIndex=1&season=2')[1]
            assert season['total']==1 and season['items'][0]['id']==ids[1] and len(season['seasons'])==2
            app.write('UPDATE items SET season=CASE WHEN id=? THEN 0 ELSE NULL END',(ids[0],))
            specials=req('/api/items?kind=tv&series=Example&seasonIndex=1&season=0')[1]
            assert specials['total']==2 and specials['seasons']==[{'season':0,'offset':0,'gaps':[]}]
            app.write('UPDATE items SET season=1,episode=2 WHERE id=?',(ids[1],))
            app.write('UPDATE items SET season=1 WHERE id=?',(ids[0],))
            req(item+'/progress',{'position':80})
            assert req(item+'/progress',{'position':12,'offlineUpdated':time.time()-120})[1]=={'ok':True,'superseded':True,'position':80,'watched':0}
            assert req(item)[1]['position']==80
            assert req(item+'/progress',{'position':91,'offlineUpdated':time.time()})[1]=={'ok':True}
            assert req(item)[1]['position']==91
            print('Dialogue search, captions, previews, season selection, MP4 range resume and progress conflict resolution passed.')
            if os.environ.get('REEL_TEST_PLAYWRIGHT'):
                import importlib.util
                spec=importlib.util.spec_from_file_location('gateway',ROOT/'tv-companion'/'gateway.py')
                gateway=importlib.util.module_from_spec(spec);spec.loader.exec_module(gateway)
                tv=gateway.TVServer(('127.0.0.1',0),base)
                threading.Thread(target=tv.serve_forever,daemon=True).start()
                with app.connect.lock:app.connect.screens.clear()
                try:
                    subprocess.run(['node',str(ROOT/'tests'/'playback-library.browser.cjs'),base,'http://127.0.0.1:'+str(tv.server_port)],check=True,timeout=120)
                except subprocess.CalledProcessError:
                    for log in app.cache.glob('job-*/ffmpeg.log'):
                        print(log.read_text(errors='replace')[-1500:])
                        print('Player assets:',[p.name for p in sorted(log.parent.glob('*'))][:10])
                    raise
                finally:
                    tv.shutdown();tv.server_close()
            ordinary_run=app.analysis.run
            def without_chromaprint(args,*rest):
                if '-muxers' in args:return b'  E mp4 MP4 muxer',b''
                return ordinary_run(args,*rest)
            with patch.object(app.analysis,'run',without_chromaprint):
                app.analysis.has_chromaprint=None
                app.analysis.analyze(app.item(ids[0]))
            markers=json.loads(app.analysis.info(app.item(ids[0]))['markers'])
            assert markers['frames']>0 and 'intro' not in markers
            assert any(h['item']==ids[0] for h in app.analysis.search('silver compass'))
            print('Dialogue and seek previews remain available without a Chromaprint muxer.')
            app.write("UPDATE libraries SET kind='audiobooks' WHERE id=1")
            app.write("UPDATE items SET book_key='fixture',book='Fixture',track=episode")
            app.write("INSERT INTO libraries(id,name,path,kind) VALUES(2,'Second copy',?,'audiobooks')",(str(editions),))
            app.write("INSERT INTO items(id,library_id,path,title,book_key,track,duration) VALUES(?,2,?,'Alternate','fixture',3,900)",
                      (alternate,str(editions/'third.mp3')))
            assert req(item)[1]['laterSeconds']==req('/api/items/'+ids[1])[1]['duration']
            assert req('/api/items/'+ids[1])[1]['laterSeconds']==0
            assert req(item+'/next')[1]['item']['id']==ids[1]
            assert req('/api/items/'+ids[1]+'/next')[1]['item'] is None
        finally:
            if http:http.shutdown();http.server_close()
            app.close()


if __name__=='__main__':main()
