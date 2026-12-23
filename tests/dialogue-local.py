"""Verify bitmap OCR and optional local speech recognition on synthetic media.
Set REEL_TEST_MODEL to a ggml-base.bin file to include speech recognition.
"""
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from server import Artwork, Reel, digest


def make_pgs(file):
    from PIL import Image, ImageDraw, ImageFont
    font=ImageFont.truetype(os.environ.get('REEL_TEST_FONT','DejaVuSans.ttf'),34)
    im=Image.new('1',(600,56))
    ImageDraw.Draw(im).text((12,3),"Follow the silver compass",fill=1,font=font)
    raw=bytearray()
    for y in range(im.height):
        x=0
        while x<im.width:
            if im.getpixel((x,y)):
                raw.append(1);x+=1;continue
            run=1
            while x+run<im.width and not im.getpixel((x+run,y)):run+=1
            x+=run
            if run<64:raw.extend((0,run))
            else:raw.extend((0,64+(run>>8),run&255))
        raw.extend((0,0))
    def seg(t,kind,data):return b'PG'+struct.pack('>IIBH',int(t*90000),0,kind,len(data))+data
    def pcs(n,count):
        return struct.pack('>HHBHBBBB',640,360,0x10,n,0x80 if n==0 else 0,0,0,count)
    win=struct.pack('>BBHHHH',1,0,20,260,600,56)
    palette=bytes((0,0,0,16,128,128,0,1,235,128,128,255))
    lines=b'\0\0\0\xc0'+(len(raw)+4).to_bytes(3,'big')+struct.pack('>HH',600,56)+raw
    file.write_bytes(seg(1,0x16,pcs(0,1)+struct.pack('>HBBHH',0,0,0,20,260))+seg(1,0x17,win)+
                     seg(1,0x14,palette)+seg(1,0x15,lines)+seg(1,0x80,b'')+seg(4,0x16,pcs(1,0))+seg(4,0x80,b''))


def main():
    ffmpeg=shutil.which('ffmpeg');ffprobe=shutil.which('ffprobe')
    with tempfile.TemporaryDirectory() as folder, patch.object(Artwork,'start_upgrade'):
        root=Path(folder);lib=root/'library';lib.mkdir()
        app=Reel(root/'data',ffmpeg,ffprobe)
        try:
            app.write("INSERT INTO libraries(id,name,path,kind) VALUES (1,'Movies',?,'movies')",(str(lib),))
            def analyze(file):
                meta=json.loads(subprocess.check_output([ffprobe,'-v','error','-show_format','-show_streams','-of','json',str(file)]))
                streams=meta['streams']
                key=digest(str(file))[:32]
                app.write("INSERT INTO items(id,library_id,path,title,series,duration,video,audio,container,streams,mtime,size) VALUES(?,1,?,?,'',?,'h264',?,?,?,?,?)",
                    (key,str(file),file.stem,float(meta['format']['duration']),'aac' if any(s['codec_type']=='audio' for s in streams) else '',file.suffix,
                     json.dumps(streams),file.stat().st_mtime,file.stat().st_size))
                item=app.item(key);app.analysis.analyze(item);return item
            def convert(args):
                subprocess.run([ffmpeg,'-v','error','-y',*args],check=True)
            sup=root/'captions.sup';make_pgs(sup)
            bitmap=lib/'bitmap.mkv'
            convert(['-f','lavfi','-i','color=c=blue:s=640x360:r=5','-itsoffset','1','-i',str(sup),'-map','0:v','-map','1:s','-t','7',
                     '-c:v','libx264','-threads','1','-c:s','copy',str(bitmap)])
            dvd=lib/'dvd.mkv'
            convert(['-i',str(bitmap),'-map','0:v','-map','0:s','-c:v','copy','-c:s','dvdsub',str(dvd)])
            for source in (bitmap,dvd):
                item=analyze(source)
                tracks=app.subtitles(item)
                assert any(t['id'].startswith('ocr-') for t in tracks), (source,tracks)
                hits=[h for h in app.analysis.search('silver compass') if h['item']==item['id']]
                assert hits and abs(hits[0]['start']-1)<.6,(source,hits)
            print('Blu-ray PGS and DVD VobSub decoded, read by OCR, indexed and exposed as WebVTT.')
            if os.environ.get('REEL_TEST_MODEL'):
                shutil.copyfile(os.environ['REEL_TEST_MODEL'],app.analysis.root/'ggml-base.bin')
                wav=root/'voice.wav'
                subprocess.run(['espeak-ng','-s','135','-w',str(wav),'The silver compass is hidden in the garden.'],check=True)
                voice=lib/'voice.mp4'
                convert(['-f','lavfi','-i','color=s=160x90:r=5','-i',str(wav),'-af','apad=pad_dur=2','-shortest','-c:v','libx264','-threads','1','-c:a','aac',str(voice)])
                item=analyze(voice)
                track=app.subtitle_data(item,'speech').read_text()
                assert 'garden' in track.lower(),track
                assert any(h['item']==item['id'] for h in app.analysis.search('garden'))
                print('Local Whisper produced timed, playable and searchable dialogue.')
        finally:app.close()


if __name__=='__main__':main()
