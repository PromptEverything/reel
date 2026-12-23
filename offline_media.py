"""Prepare seekable phone downloads on a single bounded conversion queue."""
import json
import queue
import shutil
import threading
import time

from media_analysis import input_args, source_key


class OfflineMedia:
    def __init__(self,app,error,preferred):
        self.app,self.error,self.preferred=app,error,preferred
        self.folder=app.cache/'downloads'
        self.folder.mkdir(exist_ok=True)
        self.lock=threading.Lock()
        self.states={}
        self.queue=queue.Queue(maxsize=32)
        self.thread=threading.Thread(target=self.work,daemon=True)
        self.thread.start()

    def paths(self,item,quality):
        if quality not in ('480','720','1080') or item['kind'] not in ('tv','movies'):
            raise self.error(400,'Choose a video and download quality.')
        key=source_key(item)+'-'+quality
        return key,self.folder/(key+'.mp4')

    def prepare(self,item,quality,retry=False):
        key,path=self.paths(item,quality)
        with self.lock:
            if path.is_file():
                path.touch()
                return {'state':'ready','bytes':path.stat().st_size,'revision':source_key(item)}
            status=self.states.get(key)
            # A background poll can arrive minutes after the encoder stopped.
            if status and status[0]=='failed' and not retry:
                raise self.error(422,'Download conversion failed. Check the server log and available disk space.')
            if not status or status[0]=='failed':
                try:self.queue.put_nowait((item,quality,key,path))
                except queue.Full:raise self.error(429,'Download queue is full. Try again later.')
                self.states[key]=('queued',time.monotonic())
            return {'state':self.states[key][0]}

    def work(self):
        import logging
        cleaned=0
        while not self.app.closed.is_set():
            now=time.time()
            if now-cleaned>3600:
                for old in self.folder.glob('*.mp4'):
                    try:
                        if now-old.stat().st_mtime>48*3600:old.unlink()
                    except OSError:pass
                with self.lock:
                    self.states={k:v for k,v in self.states.items() if v[0]!='failed' or time.monotonic()-v[1]<3600}
                cleaned=now
            try:item,quality,key,path=self.queue.get(timeout=1)
            except queue.Empty:continue
            tmp=path.with_suffix('.part.mp4')
            try:
                with self.lock:self.states[key]=('converting',time.monotonic())
                kbps={'480':1800,'720':4000,'1080':8000}[quality]
                estimated=int((kbps+192)*125*item['duration'])
                if shutil.disk_usage(self.folder).free<estimated+256*1024*1024:
                    raise OSError('Insufficient free space for this download')
                streams=json.loads(item['streams'])
                audio=self.preferred([s for s in streams if s['codec_type']=='audio'])
                video=next(s for s in streams if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic'))
                cmd=[self.app.ffmpeg,'-v','error','-nostdin','-y',*input_args(self.app,item),'-map','0:'+str(video['index'])]
                if audio:cmd+=['-map','0:'+str(audio['index'])]
                def convert(hardware):
                    video_options=self.app.encoder.options(video,quality,str(kbps)+'k',hardware,dvd=bool(item.get('dvd_title')),crf=23)
                    self.app.analysis.run(cmd+['-sn','-dn',*video_options,'-c:a','aac','-ac','2','-movflags','+faststart',str(tmp)],self.folder)
                hardware=self.app.encoder.supported()
                try:convert(hardware)
                except RuntimeError:
                    if not hardware or self.app.closed.is_set():raise
                    self.app.encoder.fallback()
                    convert(False)
                tmp.replace(path)
                with self.lock:self.states.pop(key,None)
            except Exception:
                logging.getLogger('reel.downloads').exception('Failed to prepare %s',item['id'])
                with self.lock:self.states[key]=('failed',time.monotonic())
            finally:
                tmp.unlink(missing_ok=True)
