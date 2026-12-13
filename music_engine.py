"""Original instrumental synthesis. Local, dependency-free; not MusicGen."""
import math, wave, array, random, os, re, sys

def create_music(prompt, path, stop=lambda:False, progress=lambda x:None):
    q=prompt.casefold(); seed=sum((i+1)*ord(c) for i,c in enumerate(q)); rng=random.Random(seed)
    match=re.search(r'(\d+)\s*(?:секунд|сек\b|seconds)',q)
    duration=min(30,max(4,int(match.group(1)))) if match else 12
    bpm=76 if any(x in q for x in ('спокой','романт','ambient','slow')) else 125 if any(x in q for x in ('быстр','dance','танцев')) else 96
    rate=22050; beat=60/bpm; minor=any(x in q for x in ('груст','минор','sad','minor')); scale=[0,2,3,5,7,8,10] if minor else [0,2,4,5,7,9,11]
    notes=[rng.choice([0,2,4,5,7]) for _ in range(math.ceil(duration/beat*2)+1)]
    def freq(n): return 440*2**((n-69)/12)
    os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
    temp=path+'.part'
    try:
        with wave.open(temp,'wb') as w:
            w.setparams((1,2,rate,0,'NONE','not compressed'))
            for start in range(0,duration*rate,rate//4):
                if stop(): raise InterruptedError('Создание музыки остановлено')
                buf=array.array('h')
                for i in range(start,min(start+rate//4,duration*rate)):
                    t=i/rate; b=int(t/beat); step=int(t/(beat/2)); phase=t%(beat/2); root=[0,5,3,4][(b//4)%4]
                    n=notes[step]; f=freq(60+scale[n%7]+12*(n//7)); bass=freq(36+scale[root]); env=min(1,phase/.015)*max(0,1-phase/(beat/2))**1.4
                    v=.30*env*(math.sin(2*math.pi*f*t)+.18*math.sin(4*math.pi*f*t))+.17*math.sin(2*math.pi*bass*t)*min(1,(t%beat)/.03)
                    v+=.08*math.sin(2*math.pi*freq(48+scale[root])*t)+.04*math.sin(2*math.pi*freq(55+scale[root])*t)
                    v*=min(1,t/.1,(duration-t)/.3); buf.append(int(max(-1,min(1,v))*32767))
                if sys.byteorder!='little': buf.byteswap()
                w.writeframes(buf.tobytes()); progress(min(100,100*(start+rate//4)/(duration*rate)))
        os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.remove(temp)
    return path
