"""Isolated HTTP + actual FFmpeg output checks; never uses live data or media."""
import argparse, importlib.util, json, pathlib, shutil, sqlite3, subprocess, sys, tempfile, threading, time, urllib.request
from unittest import mock

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--server',default=str(ROOT/'server.py'))
    parser.add_argument('--ffmpeg',required=True)
    parser.add_argument('--ffprobe',required=True)
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location('audio_test_server',args.server)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    checks=0
    def check(ok,label):
        nonlocal checks
        assert ok,label
        checks+=1;print('PASS',label,flush=True)
    workspace=pathlib.Path(tempfile.gettempdir()).resolve()
    temporary=pathlib.Path(tempfile.mkdtemp(prefix='audio-integration-',dir=workspace)).resolve()
    assert temporary.parent==workspace
    app=None;httpd=None
    try:
        media=temporary/'media';media.mkdir()
        source=media/'Portuguese-first.mkv'
        subprocess.run([args.ffmpeg,'-v','error','-nostdin','-y','-f','lavfi','-i','color=c=blue:s=160x90:r=5:d=3',
                        '-f','lavfi','-i','sine=frequency=440:duration=3','-f','lavfi','-i','sine=frequency=880:duration=3',
                        '-map','0:v','-map','1:a','-map','2:a','-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-g','5',
                        '-c:a','aac','-metadata:s:a:0','language=por','-metadata:s:a:1','language=eng',
                        '-disposition:a:0','0','-disposition:a:1','0',str(source)],capture_output=True,check=True,timeout=25,creationflags=0x08000000 if sys.platform=="win32" else 0)
        with mock.patch.object(module.Artwork,'start_upgrade'):
            app=module.Reel(temporary/'data',args.ffmpeg,args.ffprobe)
        app.write('INSERT INTO users VALUES (?,?,?,0)',('test','test','unused'))
        app.write('INSERT INTO sessions VALUES (?,?,?,?)',(module.digest('test-session'),'test','test-csrf',time.time()+3600))
        lib=app.add_library('Synthetic media',str(media),'movies')
        probe=app.probe(source);streams=probe['streams']
        app.write('INSERT INTO items(id,library_id,path,title,series,season,episode,year,overview,duration,video,audio,container,width,height,streams,unavailable) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)',
                  ('synthetic',lib,str(source),'Synthetic','','0','0','2000','',3,'h264','aac','.mkv',160,90,json.dumps(streams)))
        httpd=module.Server(('127.0.0.1',0),app)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        base='http://127.0.0.1:'+str(httpd.server_port)
        def request(path,data=None):
            headers={'Cookie':'reel_session=test-session'}
            if data is not None:headers.update({'Content-Type':'application/json','X-Reel-Request':'1','X-Reel-CSRF':'test-csrf'})
            req=urllib.request.Request(base+path,headers=headers,data=None if data is None else json.dumps(data).encode())
            with urllib.request.urlopen(req,timeout=5) as r:return json.loads(r.read())
        check(request('/api/status')['features'].get('preferredAudio')==1,'Public status identifies activated audio preference support')
        item=request('/api/items/synthetic')
        check([t['index'] for t in item['audioTracks']]==[1,2],'API preserves original absolute stream order')
        check([t['language'] for t in item['audioTracks']]==['por','eng'] and item['defaultAudioIndex']==2,'API advertises English default without reordering tracks')
        for label,tags,explicit,expected in [
            ('Portuguese-first / omitted audio',['por','eng'],None,2),
            ('English-first / omitted audio',['eng','por'],None,1),
            ('no English / omitted audio',['spa','jpn'],None,1),
            ('missing tags / omitted audio',[None,None],None,1),
            ('manual Portuguese',['por','eng'],1,1),
            ('manual English',['por','eng'],2,2),
            ('invalid choice falls back to English',['por','eng'],999,2),
            ('regional English',['por','EN_us'],None,2),
        ]:
            changed=json.loads(json.dumps(streams))
            for s,language in zip([s for s in changed if s['codec_type']=='audio'],tags):
                s['tags']={} if language is None else {'language':language}
            app.write('UPDATE items SET streams=? WHERE id=?',(json.dumps(changed),'synthetic'))
            # Capture only new isolated FFmpeg launches; never start live playback.
            captured=[]
            class Process:
                def __init__(self,command,**kwargs):captured.append(command)
                def poll(self):return 0
            with mock.patch.object(module.subprocess,'Popen',Process):
                body={'position':0,'quality':'auto'}
                if explicit is not None:body['audio']=explicit
                started=request('/api/items/synthetic/play',body)
            maps=[captured[0][i+1] for i,x in enumerate(captured[0]) if x=='-map']
            check(maps==['0:0','0:'+str(expected)],label+' maps correct actual stream')
            app.stop_job(started['id'])
        app.write('UPDATE items SET streams=? WHERE id=?',(json.dumps(streams),'synthetic'))
        for explicit,frequency in [(None,880),(1,440)]:
            body={'position':0,'quality':'auto'}
            if explicit is not None:body['audio']=explicit
            started=request('/api/items/synthetic/play',body);job=app.jobs[started['id']]
            check(job['process'].wait(timeout=15)==0,'Synthetic compatible stream finishes successfully')
            # Count positive-going zero crossings in decoded PCM to distinguish tracks.
            pcm=subprocess.run([args.ffmpeg,'-v','error','-nostdin','-i',str(job['folder']/'index.m3u8'),'-map','0:a:0','-ac','1','-ar','8000','-f','s16le','pipe:1'],capture_output=True,check=True,timeout=10,creationflags=0x08000000 if sys.platform=="win32" else 0).stdout
            import array
            values=array.array('h');values.frombytes(pcm)
            crossings=sum(a<=0<b for a,b in zip(values,values[1:]));actual=crossings/(len(values)/8000)
            check(abs(actual-frequency)<30,('omitted choice plays English' if explicit is None else 'manual choice plays Portuguese')+' tone in actual HLS output')
            app.stop_job(started['id'])
        check(module.preferred_audio([]) is None,'No audio tracks is a safe empty fallback')
        print(f'{checks} server audio checks passed against {pathlib.Path(args.server).name}.',flush=True)
    finally:
        if httpd:httpd.shutdown();httpd.server_close()
        if app:app.close()
        assert temporary.parent==workspace
        shutil.rmtree(temporary)


if __name__=='__main__':main()
