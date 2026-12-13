"""Runs in a separate automatically provisioned Python environment, not in the GUI."""
import sys, json, os
from pathlib import Path

def speech_input(path):
    """Bypass PyAV for PCM WAV; other formats use the pinned decoder."""
    import wave
    import numpy as np
    try:
        with wave.open(str(path),'rb') as f:
            if f.getsampwidth()!=2 or f.getcomptype()!='NONE':return path
            rate=f.getframerate(); channels=f.getnchannels();raw=f.readframes(f.getnframes())
    except (wave.Error,EOFError):return path
    a=np.frombuffer(raw,dtype='<i2').astype(np.float32).reshape(-1,channels).mean(axis=1)/32768.0
    if not len(a):return a
    if rate!=16000:
        from math import gcd
        from scipy.signal import resample_poly
        d=gcd(rate,16000);a=resample_poly(a,16000//d,rate//d).astype(np.float32)
    return a

def main():
    cfg=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    if cfg['role']=='musicgen':
        import torch
        from transformers import AutoProcessor, MusicgenForConditionalGeneration
        from scipy.io.wavfile import write
        torch.set_num_threads(12)
        print('Загрузка MusicGen…',flush=True)
        repo='facebook/musicgen-small'
        processor=AutoProcessor.from_pretrained(repo,trust_remote_code=False)
        model=MusicgenForConditionalGeneration.from_pretrained(repo,trust_remote_code=False).eval().to('cpu')
        print('Генерация аудио на CPU…',flush=True)
        inputs=processor(text=[cfg['prompt']],padding=True,return_tensors='pt')
        with torch.inference_mode():
            audio=model.generate(**inputs,do_sample=True,guidance_scale=3,max_new_tokens=cfg['seconds']*50)
        write(cfg['output'],model.config.audio_encoder.sampling_rate,audio[0,0].float().cpu().numpy())
    elif cfg['role']=='speech':
        from faster_whisper import WhisperModel
        print('Загрузка Whisper…',flush=True)
        model=WhisperModel('small',device='cpu',compute_type='int8',cpu_threads=12)
        segments,info=model.transcribe(speech_input(cfg['input']),beam_size=5)
        with open(cfg['output'],'w',encoding='utf-8') as f:
            for seg in segments:
                line=f'[{seg.start:.1f}–{seg.end:.1f}] {seg.text.strip()}'
                f.write(line+'\n');print(line,flush=True)
    elif cfg['role'] in ('tts_ru','tts_other'):
        from neural_voice import run
        run(cfg)
    else: raise ValueError('Unknown audio role')
if __name__=='__main__': main()
