"""Offline Windows speech synthesis; no text in command line, no cloud service."""
import os, re, json, subprocess, threading, base64, tempfile
from pathlib import Path
from neural_voice import detect, SPEAKERS

SCRIPT = r'''$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
[Console]::InputEncoding=[System.Text.Encoding]::UTF8
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$r=[Console]::In.ReadToEnd() | ConvertFrom-Json
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
 $voices=@($s.GetInstalledVoices() | Where-Object {$_.Enabled} | ForEach-Object {$_.VoiceInfo})
 $v=$voices | Where-Object {$_.Culture.TwoLetterISOLanguageName -eq $r.lang} | Select-Object -First 1
 if ($r.lang -ne 'default') { if (!$v) {throw ('No installed Windows voice for '+$r.lang)}; $s.SelectVoice($v.Name) }
 $s.Rate=[int]$r.rate; $s.Volume=[int]$r.volume
 $s.SetOutputToDefaultAudioDevice(); $s.Speak([string]$r.text)
} finally { $s.Dispose() }
'''

def clean_text(text):
    text=re.sub(r'```[\s\S]*?```',' Код пропущен. ',text)
    text=re.sub(r'!?(?:\[([^\]]+)\])\([^)]*\)',r'\1',text)
    text=re.sub(r'https?://\S+',' ссылка ',text)
    text=re.sub(r'(?m)^\s*\|?[\s:|-]+\|[\s:|-]+$','',text)
    return re.sub(r'\s+',' ',re.sub(r'[#*_`|]',' ',text)).strip()

class Speaker:
    def __init__(self):
        self.lock=threading.Lock(); self.neural_lock=threading.Lock(); self.proc=None; self.seq=0; self.state='Готово'; self.active=False
    def snapshot(self):
        with self.lock:return {'active':self.active,'status':self.state}
    def stop(self):
        with self.lock:
            self.seq+=1
            if self.proc and self.proc.poll() is None:
                try:self.proc.terminate()
                except OSError:pass
            self.proc=None;self.active=False;self.state='Остановлено'
    def speak(self, value):
        if not isinstance(value,dict):raise ValueError('Неверные параметры озвучивания')
        raw=value.get('text'); lang=value.get('lang','auto'); speaker=value.get('speaker','eugene'); rate=value.get('rate',0); volume=value.get('volume',80)
        if not isinstance(raw,str) or len(raw)>100000 or lang not in ('default','auto','ru','de','lv','en','windows') or speaker not in SPEAKERS or type(rate) is not int or not -5<=rate<=5 or type(volume) is not int or not 0<=volume<=100:raise ValueError('Неверные параметры озвучивания')
        text=clean_text(raw)
        if not text:raise ValueError('Нет текста для озвучивания')
        if os.name!='nt':raise RuntimeError('Озвучивание доступно в Windows')
        self.stop()
        with self.lock:
            seq=self.seq; self.active=True;self.state='Озвучивание…'
            threading.Thread(target=self._run,args=(seq,dict(text=text,lang=lang,rate=rate,volume=volume,speaker=speaker)),daemon=True).start()
    def _run(self,seq,payload):
        if payload['lang']!='windows':
            self._neural(seq,payload);return
        payload['lang']='default'
        proc=None
        try:
            exe=os.path.join(os.environ.get('SystemRoot',r'C:\Windows'),'System32','WindowsPowerShell','v1.0','powershell.exe')
            encoded=base64.b64encode(SCRIPT.encode('utf-16le')).decode('ascii')
            with self.lock:
                if seq!=self.seq:return
                proc=subprocess.Popen([exe,'-NoProfile','-NonInteractive','-EncodedCommand',encoded],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0));self.proc=proc
            _,err=proc.communicate(json.dumps(payload,ensure_ascii=False).encode('utf-8'))
            status='Чтение завершено' if proc.returncode==0 else 'Ошибка озвучивания: '+err.decode('utf-8','replace')[-600:]
        except Exception as e:status='Ошибка озвучивания: '+str(e)
        with self.lock:
            if seq==self.seq:self.proc=None;self.active=False;self.state=status

    def _neural(self,seq,payload):
        import paths, audio_runtime
        def stopped():
            with self.lock:return seq!=self.seq
        def status(t):
            with self.lock:
                if seq==self.seq:self.state=t
        try:
            lang=detect(payload['text']) if payload['lang'] in ('auto','default') else payload['lang']
            with self.neural_lock, tempfile.TemporaryDirectory() as d:
                if stopped():return
                audio_runtime.run_audio(paths.DATA,'tts_ru' if lang=='ru' else 'tts_other',Path(d)/'done.txt',prompt=payload['text'],stop=stopped,status=status,extra={**payload,'lang':lang})
            message='Чтение завершено'
        except Exception as e:message='Ошибка нейроголоса: '+str(e)
        with self.lock:
            if seq==self.seq:self.active=False;self.state=message
