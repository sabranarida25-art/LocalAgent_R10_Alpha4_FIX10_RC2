"""Local PCM recording with real peak/RMS telemetry (dBFS)."""
import wave, threading, time, math, array, sys

def levels(data):
    a=array.array('h');a.frombytes(data)
    if sys.byteorder!='little':a.byteswap()
    if not a:return -60.,-60.
    return tuple(max(-60.,20*math.log10(max(v/32768,0.001))) for v in (math.sqrt(sum(x*x for x in a)/len(a)),max(abs(x) for x in a)))

def devices():
    import sounddevice as sd
    return [{'id':i,'name':d['name']} for i,d in enumerate(sd.query_devices()) if d['max_input_channels']>0]

class Recorder:
    def __init__(self):
        self.stream=None;self.file=None;self.lock=threading.Lock();self.error=None;self.rms=-60.;self.peak=-60.;self.started=0.;self.device='';self.warning=''
    def start(self,path,device=None):
        import sounddevice as sd
        self.error=None
        info=sd.query_devices(device,kind='input');rate=int(info['default_samplerate']);self.device=info['name']
        self.file=wave.open(str(path),'wb');self.file.setnchannels(1);self.file.setsampwidth(2);self.file.setframerate(rate)
        def callback(indata,frames,timing,status):
            try:
                data=bytes(indata); rms,peak=levels(data)
                with self.lock:
                    if self.file:self.file.writeframesraw(data)
                    self.rms,self.peak=rms,peak
                    if status:self.warning=str(status)
            except Exception as e:self.error=str(e)
        try:
            self.stream=sd.RawInputStream(device=device,samplerate=rate,channels=1,dtype='int16',callback=callback,blocksize=0);self.started=time.monotonic();self.stream.start()
        except Exception:self.stop();raise
    def snapshot(self):
        with self.lock:return {'rms':round(self.rms,1),'peak':round(self.peak,1),'seconds':max(0,int(time.monotonic()-self.started)) if self.started else 0,'device':self.device,'warning':self.error or self.warning}
    def stop(self):
        try:
            if self.stream:self.stream.stop();self.stream.close()
        finally:
            self.stream=None
            with self.lock:
                if self.file:self.file.close();self.file=None
        if self.error:raise RuntimeError(self.error)
