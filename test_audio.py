import tempfile,wave,struct,math
from pathlib import Path
from microphone import levels
from audio_worker import speech_input
from audio_runtime import DEPS
assert levels(b'\0\0'*100)==(-60.,-60.)
r,p=levels(struct.pack('<100h',*([16384]*100)));assert abs(r+6.0206)<.01 and abs(p-r)<.01
with tempfile.TemporaryDirectory() as d:
    path=Path(d)/'voice.wav'
    with wave.open(str(path),'wb') as w:
        w.setparams((1,2,48000,0,'NONE','not compressed'));w.writeframes(struct.pack('<4800h',*([16384]*4800)))
    a=speech_input(str(path));assert len(a)==1600 and str(a.dtype)=='float32' and abs(float(a[800])-.5)<.01
assert 'faster-whisper==1.2.1' in DEPS['speech'] and 'av>=11,<19' in DEPS['speech']
print('OK: real PCM RMS/peak, silence, 48kHz WAV to 16kHz float32 bypass, pinned speech dependencies')
