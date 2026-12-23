"""Choose a working H.264 encoder and a shared SDR filter chain for streams and downloads."""
import os
import subprocess
import threading
import time


class VideoEncoder:
    def __init__(self, executable):
        self.executable = executable
        self.lock = threading.Lock()
        self.checked = None
        self.available = False
        self.reason = 'Awaiting first conversion'

    def supported(self, force=False):
        with self.lock:
            if not force and self.checked is not None and time.monotonic()-self.checked < 1800:
                return self.available
            try:
                subprocess.run([self.executable, '-v','error','-nostdin','-f','lavfi','-i','color=s=160x96:r=12',
                                '-frames:v','4','-vf','format=nv12','-c:v','h264_qsv','-f','null','-'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=12,
                               creationflags=0x08000000 if os.name=='nt' else 0)
                self.available, self.reason = True, 'Intel Quick Sync verified'
            except (TypeError, OSError, subprocess.SubprocessError):
                self.available, self.reason = False, 'Software H.264 · hardware encoder unavailable'
            self.checked = time.monotonic()
            return self.available

    def fallback(self):
        with self.lock:
            self.available = False
            self.checked = time.monotonic()
            self.reason = 'Software H.264 · hardware conversion failed'

    @staticmethod
    def hdr(video):
        return video.get('color_transfer') in ('smpte2084','arib-std-b67')

    def options(self,video,height,rate,hardware,*,dvd=False,crf=20):
        filters=[]
        if dvd:
            filters.append('bwdif=mode=send_frame:parity=auto:deint=interlaced')
        hdr=self.hdr(video)
        if hdr:
            filters.extend(['zscale=pin=bt2020:min=bt2020nc:tin='+video['color_transfer']+':t=linear:npl=100',
                            'format=gbrpf32le','tonemap=hable:desat=0','zscale=p=bt709:t=bt709:m=bt709:r=tv'])
        filters.extend([f"scale=-2:'min({int(height)},trunc(ih/2)*2)'",'format='+('nv12' if hardware else 'yuv420p')])
        codec=['-c:v','h264_qsv','-preset','veryfast','-b:v',rate] if hardware else ['-c:v','libx264','-preset','veryfast','-crf',str(crf),'-threads','2']
        tags=['-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-color_range','tv'] if hdr else []
        return ['-vf',','.join(filters),*codec,'-maxrate',rate,'-bufsize',str(2*int(rate[:-1]))+'k',*tags]
