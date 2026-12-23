"""Local library analysis. Published assets are versioned by the source file."""
import array
import collections
import hashlib
import html
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import dvd

LOG = logging.getLogger('reel.analysis')
FORMATS = 'mov,matroska,webm,avi,mpeg,mpegts,asf'
BITMAP = {'dvd_subtitle','hdmv_pgs_subtitle','dvb_subtitle'}
HOP = 4096 / 3 / 11025  # Chromaprint algorithm 1
CLOCK = r'(?:\d+:)?\d{2}:\d{2}[.,]\d{3}'


def seconds(stamp):
    total = 0
    for part in stamp.replace(',', '.').split(':'):
        total = total * 60 + float(part)
    return total


def cues(raw):
    result = []
    for block in re.split(r'\n\s*\n', raw.replace('\r','')):
        match = re.search(r'('+CLOCK+r')\s+-->\s+('+CLOCK+r')[^\n]*\n(.+)', block, re.S)
        if match:
            line = ' '.join(html.unescape(re.sub('<[^>]*>', '', match[3])).split())
            if line and seconds(match[2]) > seconds(match[1]):
                result.append((seconds(match[1]), seconds(match[2]), line[:3000]))
    return result


def stamp(value):
    ms = round(value*1000)
    return '%02d:%02d:%02d.%03d' % (ms//3600000, ms//60000%60, ms//1000%60, ms%1000)


def credit_roll(raw, offset):
    """A sustained run of changing light lettering over a dark field near the end."""
    size = 96*54
    start = None
    previous = b''
    for index in range(len(raw)//size):
        frame = raw[index*size:(index+1)*size]
        dark = sum(pixel<40 for pixel in frame)/size
        bright = sum(pixel>130 for pixel in frame)/size
        changed = sum(abs(a-b)>35 for a,b in zip(frame,previous))
        previous = frame
        if dark>.77 and .006<bright<.18 and changed>=16:
            if start is None: start=index
            if index-start>=9: return offset+max(0,start-1)*2
        else: start=None
    return None


def shared_segment(a,b):
    """Find the longest varied, near-identical run, allowing shifted cold opens."""
    if min(len(a),len(b)) < 95:
        return None
    # Short windows of high fingerprint bits propose offsets; verify the full words.
    anchors = collections.defaultdict(list)
    for j in range(len(b)-12):
        anchors[(b[j]>>24,b[j+12]>>24)].append(j)
    votes = collections.Counter()
    for i in range(0,len(a)-12,3):
        hits = anchors.get((a[i]>>24,a[i+12]>>24),())
        if len(hits) <= 12:
            votes.update(j-i for j in hits)
    best = None
    for shift,_ in votes.most_common(14):
        start = None
        for i in range(max(0,-shift),min(len(a),len(b)-shift)+1):
            good = i < min(len(a),len(b)-shift) and (a[i]^b[i+shift]).bit_count() <= 8
            if good and start is None: start = i
            if not good and start is not None:
                if i-start >= 95 and len(set(a[start:i:4])) >= 12 and (best is None or i-start > best[1]-best[0]):
                    best = (start,i,start+shift,i+shift)
                start = None
    if best:
        return tuple(round(x*HOP+offset,1) for x,offset in zip(best,(0,2.6,0,2.6)))


def input_args(app,item):
    path = app.media_path(item)
    is_dvd = bool(item.get('dvd_title'))
    return ['-format_whitelist','dvdvideo,mpeg' if is_dvd else FORMATS,'-protocol_whitelist','file,pipe',
            *(dvd.input_args(path,item['dvd_title']) if is_dvd else ['-i',str(path)])]


def source_key(item):
    return hashlib.sha256(str((item['id'],item['mtime'],item['size'])).encode()).hexdigest()[:24]


class Analysis:
    def __init__(self, app):
        self.app = app
        self.root = app.data/'analysis'
        self.root.mkdir(exist_ok=True)
        self.wake = threading.Event()
        self.running = False
        self.has_chromaprint = None
        self.message = 'Scheduled for 1–6 am'
        with app.db_lock,app.db:
            app.db.create_function('reel_analysis_revision',3,lambda id,mtime,size:source_key({'id':id,'mtime':mtime,'size':size}),deterministic=True)
            app.db.executescript('''
              CREATE TABLE IF NOT EXISTS analysis(item TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                source TEXT,revision TEXT,folder TEXT,markers TEXT,fingerprints TEXT, tracks TEXT);
              CREATE TABLE IF NOT EXISTS dialogue(item TEXT REFERENCES items(id) ON DELETE CASCADE,start REAL,end REAL,line TEXT);
              CREATE INDEX IF NOT EXISTS dialogue_item ON dialogue(item);
            ''')
            try:
                app.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS dialogue_fts USING fts5(line,content='dialogue',content_rowid='rowid')")
                app.db.executescript('''
                  CREATE TRIGGER IF NOT EXISTS dialogue_insert AFTER INSERT ON dialogue BEGIN
                    INSERT INTO dialogue_fts(rowid,line) VALUES (new.rowid,new.line); END;
                  CREATE TRIGGER IF NOT EXISTS dialogue_delete AFTER DELETE ON dialogue BEGIN
                    INSERT INTO dialogue_fts(dialogue_fts,rowid,line) VALUES ('delete',old.rowid,old.line); END;
                ''')
                self.fts = True
            except Exception:
                self.fts = False
        self.worker = threading.Thread(target=self.schedule,name='reel-analysis',daemon=True)
        self.worker.start()

    def schedule(self):
        last = None
        while not self.app.closed.is_set():
            forced = self.wake.wait(30)
            self.wake.clear()
            if self.app.closed.is_set(): break
            day = time.strftime('%Y-%m-%d')
            if not forced and (last == day or not 1 <= time.localtime().tm_hour < 6): continue
            last = day
            self.running = True
            failures = 0
            try:
                rows = self.app.rows("SELECT i.id FROM items i JOIN libraries l ON l.id=i.library_id WHERE i.unavailable=0 AND l.kind IN ('movies','tv') ORDER BY i.series,i.season,i.episode,i.id")
                for row in rows:
                    if self.app.closed.is_set() or (not forced and not 1<=time.localtime().tm_hour<6): break
                    try:
                        item = self.app.item(row['id'])
                        self.message = item['title']
                        if self.analyze(item):failures+=1
                    except Exception:
                        failures += 1
                        if not self.app.closed.is_set(): LOG.exception('Analysis failed for %s',row['id'])
                self.message = 'Finished · %d titles need another attempt' % failures
            except Exception:
                LOG.exception('Library analysis interrupted')
                self.message = 'Analysis interrupted. See the Reel log.'
            finally: self.running = False

    def run(self,args,cwd,timeout=10800):
        with subprocess.Popen(args,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              creationflags=0x08000000 if os.name=='nt' else 0) as proc:
            deadline = time.monotonic()+timeout
            while True:
                try:
                    out,err = proc.communicate(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if self.app.closed.is_set() or time.monotonic()>deadline:
                        proc.kill();proc.communicate();raise RuntimeError('Analysis interrupted')
            if proc.returncode: raise RuntimeError(err[-1200:].decode(errors='replace'))
            return out,err

    def ff(self,item,work,after,before=(),level='error'):
        return self.run([self.app.ffmpeg,'-hide_banner','-nostdin','-loglevel',level,'-threads','2',
                         *before,*input_args(self.app,item),*after],work)

    def analyze(self,item):
        native = self.app.subtitles(item,generated=False)
        signatures = [(s['id'],Path(s['path']).stat().st_mtime_ns) for s in native if 'path' in s]
        model = self.root/'ggml-base.bin'
        compare_audio = item['kind']=='tv' and bool(item['audio']) and item['duration']>30
        if compare_audio and self.has_chromaprint is None:
            muxers,_ = self.run([self.app.ffmpeg,'-hide_banner','-muxers'],self.root)
            self.has_chromaprint = bool(re.search(rb'(?m)^\s*E\s+chromaprint\s',muxers))
            if not self.has_chromaprint:
                LOG.warning('FFmpeg lacks Chromaprint. Shared-audio intro and credits detection is unavailable.')
        compare_audio = compare_audio and self.has_chromaprint
        # Refresh previously misread Windows sidecars on the next normal pass.
        version = 7 if signatures and os.name == 'nt' else 6
        rev = str((source_key(item),signatures,model.is_file(),compare_audio,version))
        old = self.app.one('SELECT revision,folder FROM analysis WHERE item=?',(item['id'],))
        if old and old['revision']==rev and (self.root/old['folder']).is_dir(): return
        work = Path(tempfile.mkdtemp(dir=self.root,prefix='building-'))
        folder = item['id']+'-'+uuid.uuid4().hex[:12]
        try:
            duration = max(1,item['duration'])
            step = max(10,math.ceil(duration/96))
            self.ff(item,work,['-an','-sn','-vf',f'fps=1/{step}:round=up,scale=160:90:force_original_aspect_ratio=decrease,pad=160:90:(ow-iw)/2:(oh-ih)/2','-frames:v','96','-start_number','0','frame-%03d.jpg'])
            frames = len(list(work.glob('frame-*.jpg')))
            markers = dict(step=step,frames=frames)
            if frames:
                columns=min(8,frames)
                self.run([self.app.ffmpeg,'-v','error','-nostdin','-framerate','1','-i','frame-%03d.jpg',
                          '-vf',f'tile={columns}x{math.ceil(frames/columns)}','-frames:v','1','sheet.jpg'],work)
                markers['columns']=columns
            fingerprints = {}
            if compare_audio:
                window=min(210,duration*.35)
                for kind,at in [('intro',0),('credits',duration-window)]:
                    raw,_=self.ff(item,work,['-t',str(window),'-map','0:a:0','-f','chromaprint','-fp_format','raw','-'],['-ss',str(at)])
                    words=array.array('I');words.frombytes(raw)
                    fingerprints[kind]=[at,words.tolist()]
            if duration>120:
                tail=min(210,duration*.15)
                _,err=self.ff(item,work,['-an','-sn','-vf','scale=160:90,blackdetect=d=0.5:pix_th=0.10','-f','null','-'],['-ss',str(duration-tail)],'info')
                boundaries=[duration-tail+float(x) for x in re.findall(rb'black_end:([\d.]+)',err)]
                # Use a black transition near a repeated credits theme as supporting evidence.
                fingerprints['black']=boundaries
                raster,_=self.ff(item,work,['-an','-sn','-vf','fps=1/2,scale=96:54,format=gray','-f','rawvideo','-'],['-ss',str(duration-tail)])
                roll=credit_roll(raster,duration-tail)
                if roll is not None:
                    cuts=[t for t in boundaries if roll-5<=t<=roll+2]
                    markers['credits']=[round(max(cuts) if cuts else roll,1),round(duration,1)]
            lines=set()
            for track in native:
                lines.update(cues(self.app.subtitle_data(item,track['id']).read_text(encoding='utf-8-sig')))
            tracks=[];partial=False
            for stream in json.loads(item['streams']):
                if stream.get('codec_name') in BITMAP:
                    track='ocr-'+str(stream['index'])
                    try:
                        entries=self.ocr(item,work,stream)
                    except (OSError,RuntimeError,ValueError):
                        if self.app.closed.is_set():raise
                        LOG.exception('Picture subtitle OCR failed for %s, stream %s',item['id'],stream['index'])
                        partial=True
                        shutil.rmtree(work/'ocr',ignore_errors=True)
                        continue
                    if entries:
                        self.write_track(work,track,entries);lines.update(entries)
                        tracks.append(dict(id=track,label=stream.get('tags',{}).get('language','DVD')+' · OCR'))
            if not lines and item['audio'] and model.is_file():
                # Filter paths are relative to the analysis directory to work on Windows drive letters.
                output=work.name+'/speech.srt'
                cli=shutil.which('whisper-cli')
                if cli:
                    self.ff(item,work,['-map','0:a:0','-vn','-ac','1','-ar','16000','-c:a','pcm_s16le','speech.wav'])
                    self.run([cli,'-m',str(model),'-f','speech.wav','-l','auto','-t','2','-osrt','-of','speech'],work)
                    (work/'speech.wav').unlink()
                else:
                    self.ff(item,self.root,['-map','0:a:0','-vn','-sn','-af','whisper=model=ggml-base.bin:language=auto:use_gpu=0:queue=20:format=srt:destination='+output,'-f','null','-'])
                if (work/'speech.srt').exists():
                    entries=cues((work/'speech.srt').read_text(encoding='utf-8-sig'))
                    if entries:
                        self.write_track(work,'speech',entries);lines.update(entries)
                        tracks.append(dict(id='speech',label='Local transcription'))
                    (work/'speech.srt').unlink()
            work.rename(self.root/folder)
            with self.app.db_lock,self.app.db:
                self.app.db.execute('DELETE FROM dialogue WHERE item=?',(item['id'],))
                self.app.db.executemany('INSERT INTO dialogue VALUES (?,?,?,?)',[(item['id'],*c) for c in sorted(lines)])
                self.app.db.execute('INSERT OR REPLACE INTO analysis VALUES (?,?,?,?,?,?,?)',(item['id'],source_key(item),rev+'-partial' if partial else rev,folder,json.dumps(markers),json.dumps(fingerprints),json.dumps(tracks)))
                if fingerprints.get('intro'):self.match_season(item,markers,fingerprints)
            if old: shutil.rmtree(self.root/old['folder'],ignore_errors=True)
            return partial
        finally:
            shutil.rmtree(work,ignore_errors=True)

    def match_season(self,item,markers,fp):
        siblings=self.app.rows('SELECT a.item,a.fingerprints,a.markers FROM analysis a JOIN items i ON i.id=a.item WHERE i.series=? COLLATE NOCASE AND i.season=? AND i.id<>? AND (i.episode=0 OR i.episode<>?) AND i.unavailable=0',
                               (item['series'],item['season'],item['id'],item['episode']))
        for other in siblings:
            previous=json.loads(other['fingerprints']); their=json.loads(other['markers'])
            for kind in ('intro','credits'):
                if not previous.get(kind):continue
                match=shared_segment(fp[kind][1],previous[kind][1])
                if not match: continue
                for m,f,start,end in ((markers,fp,*match[:2]),(their,previous,*match[2:])):
                    begin=f[kind][0]+start;finish=f[kind][0]+end
                    if kind=='credits':
                        cuts=[t for t in f.get('black',[]) if begin-7<=t<=begin+1]
                        if cuts:begin=max(cuts)
                    if kind not in m or finish-begin>m[kind][1]-m[kind][0]:m[kind]=[round(begin,1),round(finish,1)]
            self.app.db.execute('UPDATE analysis SET markers=? WHERE item=?',(json.dumps(their),other['item']))
        self.app.db.execute('UPDATE analysis SET markers=? WHERE item=?',(json.dumps(markers),item['id']))

    @staticmethod
    def write_track(work,name,entries):
        (work/(name+'.vtt')).write_text('WEBVTT\n\n'+'\n\n'.join(stamp(a)+' --> '+stamp(b)+'\n'+line for a,b,line in entries),encoding='utf-8')

    def ocr(self,item,work,stream):
        # Sub2video exposes changes in DVD/PGS bitmap subtitles as timestamped video frames.
        scratch=work/'ocr';scratch.mkdir(exist_ok=True)
        _,log=self.ff(item,scratch,['-filter_complex','[0:%d]format=gray,showinfo[p]'%stream['index'],'-map','[p]','-fps_mode','passthrough','%07d.png'],level='info')
        times=[float(s) for s in re.findall(rb'\bn:\s*\d+\s+pts:\s*-?\d+\s+pts_time:([-\d.]+)',log)]
        images=sorted(scratch.glob('*.png'))
        if not images:
            scratch.rmdir()
            return []
        if os.name=='nt':
            helper=Path(__file__).resolve().parent/'windows'/'ReelSubtitleOcr.exe'
            raw,_=self.run([str(helper),str(scratch),stream.get('tags',{}).get('language','')],scratch)
            recognized=json.loads(raw.decode('utf-8-sig'))
        else:
            recognized={}
            for image in images:
                raw,_=self.run(['tesseract',str(image),'stdout','--psm','6'],scratch)
                recognized[image.name]=raw.decode('utf-8').strip()
        result=[]
        for i,(start,image) in enumerate(zip(times,images)):
            line=recognized.get(image.name,'').strip()
            end=times[i+1] if i+1<len(times) else min(item['duration'],start+5)
            start=max(0,start);end=min(item['duration'],end)
            if line and end>start:
                if result and result[-1][2]==line and abs(result[-1][1]-start)<.01:
                    result[-1]=(result[-1][0],end,line)
                else:
                    result.append((start,end,line))
        shutil.rmtree(scratch)
        return result

    def info(self,item):
        return self.app.one('SELECT folder,markers,tracks FROM analysis WHERE item=? AND source=?',(item['id'],source_key(item)))

    def search(self,query):
        terms=re.findall(r'\w+',query[:240])
        if not terms:return []
        fields='SELECT d.item,d.start,d.line,i.title,i.series FROM dialogue d JOIN items i ON i.id=d.item JOIN analysis a ON a.item=d.item '
        if self.fts:
            sql=fields+"JOIN dialogue_fts f ON f.rowid=d.rowid WHERE dialogue_fts MATCH ? "
            param='"'+' '.join(terms)+'"'
        else:
            sql=fields+"WHERE instr(lower(d.line),lower(?))>0 "
            param=query[:240].strip()
        return self.app.rows(sql+'AND i.unavailable=0 AND a.source=reel_analysis_revision(i.id,i.mtime,i.size) ORDER BY i.series,i.season,i.episode,d.start LIMIT 100',(param,))
