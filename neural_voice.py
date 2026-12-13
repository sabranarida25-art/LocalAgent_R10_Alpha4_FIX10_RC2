"""CPU-only local TTS; runs inside the existing uv audio environment."""
import re, os, wave, tempfile, urllib.request, shutil
from pathlib import Path

VOICES={'de':'de/de_DE/thorsten/medium/de_DE-thorsten-medium','lv':'lv/lv_LV/aivars/medium/lv_LV-aivars-medium','en':'en/en_US/lessac/medium/en_US-lessac-medium'}
SPEAKERS=('eugene','aidar','baya','kseniya','xenia')

def detect(text):
    if re.search('[а-яё]',text,re.I): return 'ru'
    if re.search('[āčēģīķļņšūž]',text,re.I): return 'lv'
    if re.search(r'[äöüß]|\b(?:und|der|die|das|ist|nicht|ein)\b',text,re.I): return 'de'
    return 'en'

def chunks(text, limit=350):
    result=[]
    for sentence in re.split(r'(?<=[.!?…])\s+|\n+',text):
        while len(sentence)>limit:
            i=sentence.rfind(' ',0,limit+1)
            if i<1:i=limit
            result.append(sentence[:i].strip());sentence=sentence[i:].strip()
        if sentence.strip():result.append(sentence.strip())
    return result

def download(url,path):
    if path.is_file() and path.stat().st_size>0:return
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.part')
    print('Загрузка голоса: '+path.name,flush=True)
    try:
        with urllib.request.urlopen(url,timeout=60) as r,tmp.open('wb') as f:shutil.copyfileobj(r,f)
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)

def run(cfg):
    import numpy as np
    import winsound
    from scipy.io.wavfile import write
    from scipy.signal import resample_poly
    from fractions import Fraction
    lang=cfg['lang']; text=cfg['prompt']; lang=detect(text) if lang in ('auto','default') else lang
    cache=Path.cwd()/'neural-voices'; cache.mkdir(exist_ok=True)
    print('Подготовка нейросетевого голоса: '+lang,flush=True)
    if lang=='ru':
        import torch
        torch.set_num_threads(4)
        path=cache/'v5_5_ru.pt';download('https://models.silero.ai/models/tts/ru/v5_5_ru.pt',path)
        model=torch.package.PackageImporter(str(path)).load_pickle('tts_models','model');model.to(torch.device('cpu'))
        from num2words import num2words
        def synth(t,p):
            t=re.sub(r'(?<![\w.,])\d+(?![\w.,])',lambda m:num2words(int(m[0]),lang='ru') if len(m[0])<10 else m[0],t)
            with torch.inference_mode(): a=model.apply_tts(text=t,speaker=cfg['speaker'],sample_rate=48000,put_accent=True,put_yo=True)
            write(p,48000,(a.detach().cpu().numpy().clip(-1,1)*32767).astype(np.int16))
    else:
        from piper import PiperVoice
        rel=VOICES[lang]; name=rel.rsplit('/',1)[1]; path=cache/(name+'.onnx')
        for suffix in ('.onnx','.onnx.json'):download('https://huggingface.co/rhasspy/piper-voices/resolve/main/'+rel+suffix,cache/(name+suffix))
        model=PiperVoice.load(str(path))
        def synth(t,p):
            with wave.open(str(p),'wb') as f:model.synthesize_wav(t,f)
    parts=chunks(text)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        for i,t in enumerate(parts):
            print(f'Озвучивание: фрагмент {i+1}/{len(parts)}',flush=True)
            p=Path(tmp)/'voice.wav'; synth(t,p)
            from scipy.io.wavfile import read
            sr,a=read(p); ratio=Fraction(100,100+cfg['rate']*8)
            if ratio!=1:a=resample_poly(a.astype(np.float32),ratio.numerator,ratio.denominator,axis=0)
            a=(a.astype(np.float32)*cfg['volume']/100).clip(-32768,32767).astype(np.int16)
            write(p,sr,a);winsound.PlaySound(str(p),winsound.SND_FILENAME|winsound.SND_NODEFAULT)
    Path(cfg['output']).write_text('ok',encoding='utf-8')
