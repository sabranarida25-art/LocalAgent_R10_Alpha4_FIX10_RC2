"""Capability-gated MoE profiles and measured local inference calibration.
No external model APIs. Never reports predicted speed as measured speed.
"""
import functools, hashlib, json, math, os, platform, re, subprocess, time, urllib.request
from pathlib import Path

from engine_bundle import ENGINE_SUBDIR
from multi_engine import hardware

@functools.lru_cache(maxsize=1)
def gpu_identity(): return hardware()
QUANTS = ('UD-Q4_K_XL', 'UD-Q5_K_XL', 'UD-Q6_K_XL', 'UD-Q8_K_XL', 'Q8_0')
DEFAULT_QUANT = 'UD-Q5_K_XL'

@functools.lru_cache(maxsize=12)
def _probe(exe, stamp):
    if not os.path.isfile(exe): return ''
    try:
        p = subprocess.run([exe, '--help'], cwd=os.path.dirname(os.path.abspath(exe)), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=30, stdin=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return p.stdout.decode('utf-8', 'replace') if p.returncode == 0 else ''
    except (OSError, subprocess.SubprocessError): return ''

def help_text(exe):
    try: stamp=os.stat(exe).st_mtime_ns
    except OSError: return ''
    return _probe(str(exe), stamp)

def has(helptext, flag):
    return bool(re.search(r'(?<![\w-])'+re.escape(flag)+r'(?![\w-])',helptext))

def cache_supported(helptext):
    return all(has(helptext, x) for x in ('--moe-cache-mib','--moe-cache-cpu-share','--cpu-moe','--override-tensor'))

def is_qwen4(settings):
    return 'qwen4-35b-a3b' in str(settings.get('model_repo','')).lower()

def mtp_supported(helptext):
    return has(helptext,'--spec-type') and 'draft-mtp' in helptext and has(helptext,'--spec-draft-n-max')

def candidates(settings, helptext, role):
    ctx=int(settings.get('ctx',8192)); small=min(ctx,4096); manual=int(settings.get('n_cpu_moe',0))
    if role!='text':
        return list(dict.fromkeys(([('vision_gpu',ctx)] if role=='vision' else [])+[('special_auto',ctx),('fit_safe',ctx)]))
    profiles=[]
    if manual: profiles.append((f'moe{manual}',ctx))
    elif is_qwen4(settings):
        if settings.get('moe_cache',True) and cache_supported(helptext):
            cap=max(512,min(16384,int(settings.get('moe_cache_max_mib',16384))))
            for size in dict.fromkeys((cap,min(cap,14336),min(cap,12288),min(cap,10240),min(cap,8192),min(cap,7168),min(cap,6144),min(cap,4096))):
                profiles.append((f'cache{size}_0',ctx))
        if 'radeon vii' in gpu_identity().lower():
            profiles=[p for p in profiles if cache_variant(p[0])[0] <= 12288]
            if settings.get('auto_tune',True):
                profiles=[p for p in profiles if cache_variant(p[0])[0] in (12288,10240)] or profiles[:1]
        if settings.get('auto_tune',True): profiles.insert(0,('auto',ctx))
        if settings.get('moe_mtp',True) and mtp_supported(helptext): profiles.append(('auto_mtp',ctx))
    profiles.extend([('auto',ctx),('fit_safe',ctx)])
    return list(dict.fromkeys(profiles))

def calibration_trials(settings, helptext, profiles, active):
    # Compare identical context, model and prompt. Smaller context is fallback, not a speed win.
    ctx=active[1]
    trials=[active]
    if not settings.get('n_cpu_moe',0):
        trials += [p for p in profiles if p[1]==ctx and (p[0] in ('auto','auto_mtp') or cache_variant(p[0]))]
        if 'radeon vii' in gpu_identity().lower():
            trials=[p for p in trials if p==active or p[0] in ('auto','auto_mtp','cache12288_0','cache10240_0')]
    return list(dict.fromkeys(trials))

def cache_variant(mode):
    match=re.fullmatch(r'cache(\d+)_(0|25|50)(?:_(mtp))?',mode)
    if not match: return None
    return int(match[1]),int(match[2])/100,bool(match[3])

def engine_args(settings, helptext, mode, ctx, role):
    threads=int(settings.get('threads',12)); args=['-t',str(threads),'-tb',str(min(threads*2,128))]
    if has(helptext,'--flash-attn') or not helptext: args+=['-fa','auto']
    if role=='text':
        args+=['-b','1024','-ub','512']
        if mode != 'fit_safe' and all(has(helptext,x) for x in ('--cache-type-k','--cache-type-v')) and 'q8_0' in helptext:
            args+=['--cache-type-k','q8_0','--cache-type-v','q8_0']
        if has(helptext,'--lazy-mode') or not helptext: args+=['--lazy-mode','off']
    variant=cache_variant(mode)
    if variant:
        if role!='text' or not cache_supported(helptext) or not is_qwen4(settings): raise ValueError('MoE cache unsupported')
        mib,share,mtp=variant
        # All active non-expert tensors on GPU; host embeddings and experts are explicit.
        # Do not combine fit with explicit tensor overrides: some versions reject that combination.
        args+=['--fit','off','-ngl','99','--cpu-moe','--override-tensor','per_layer_token_embd=CPU',
               '--moe-cache-mib',str(mib),'--moe-cache-cpu-share',str(share)]
        if mtp:
            if not (has(helptext,'--spec-type') and 'draft-mtp' in helptext and has(helptext,'--spec-draft-n-max')): raise ValueError('MTP unsupported')
            args+=['--spec-type','draft-mtp','--spec-draft-n-max','2']
    elif mode.startswith('moe') and mode[3:].isdigit():
        args+=['--fit','off','-ngl','99','--n-cpu-moe',mode[3:]]
        if is_qwen4(settings) and has(helptext,'--override-tensor'): args+=['--override-tensor','per_layer_token_embd=CPU']
    elif mode in ('auto','auto_mtp','special_auto','fit_safe'):
        args+=['--fit','on','--fit-target','1536' if mode=='fit_safe' else '768']
        if has(helptext,'--fit-ctx'): args+=['--fit-ctx',str(ctx)]
        if has(helptext,'--n-gpu-layers') and 'auto' in helptext: args+=['-ngl','auto']
        if mode=='auto_mtp':
            if role!='text' or not is_qwen4(settings) or not mtp_supported(helptext):raise ValueError('MTP unsupported')
            args+=['--spec-type','draft-mtp','--spec-draft-n-max','2']
    elif mode=='vision_gpu': args+=['-ngl','99']
    else: raise ValueError('Unknown GPU profile '+str(mode))
    return args

def identity(exe, model, settings):
    """Fingerprint engine, model shards, context, CPU and device selection. No model contents read."""
    def stat(p):
        st=os.stat(p);return [str(Path(p).resolve()),st.st_size,st.st_mtime_ns]
    try:
        folder=Path(model).parent
        manifest=folder/'model.json'
        data=json.loads(manifest.read_text(encoding='utf8')) if manifest.exists() else {}
        names=[f['name'] for f in data.get('files',[]) if os.path.basename(f['name'])==f['name']]
        if not names:
            names=[p.name for p in folder.glob(re.sub(r'-\d{5}-of-\d{5}\.gguf$', '-*-of-*.gguf',Path(model).name))] or [Path(model).name]
        from engine_bundle import MARKER,digest
        marker=Path(exe).parent/MARKER
        engine=['bundle',digest(marker)] if marker.is_file() else stat(exe)
        obj=['profile-schema-7',engine,[stat(folder/n) for n in sorted(names)],platform.node(),platform.machine(),os.cpu_count(),gpu_identity(),
             {k:settings.get(k) for k in ('backend','ctx','threads','n_cpu_moe','model_repo','model_quant','moe_cache','moe_cache_max_mib','moe_mtp','auto_tune')}]
        return hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()
    except (OSError,ValueError,TypeError,KeyError):return None

def load_profile(path,key,allowed,ctx,helptext,settings):
    if not key:return None
    try:
        row=json.loads(Path(path).read_text(encoding='utf8')).get(key,{})
        p=tuple(row['profile']); score=float(row['seconds'])
        if p in allowed and math.isfinite(score) and score>0:return p
        if '+' in p[0]:
            import tune_pro
            base=p[0].split('+')[0]
            if p[0] not in tune_pro.variants(base,helptext):return None
            if (base,p[1]) in allowed and math.isfinite(score) and score>0:return p
            v=cache_variant(base)
        else:v=cache_variant(p[0])
        valid_sizes={cache_variant(x[0])[0] for x in allowed if cache_variant(x[0]) and x[1]==p[1]}
        if v and v[0] in valid_sizes and p[1]==ctx and math.isfinite(score) and score>0:
            engine_args(settings,helptext,p[0].split('+')[0],p[1],'text');return p
    except (OSError,ValueError,TypeError,KeyError,IndexError):pass
    return None

def save_profile(path,key,profile,measurements):
    if not key:return
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    try: db=json.loads(path.read_text(encoding='utf8'))
    except (OSError,ValueError):db={}
    if not isinstance(db,dict):db={}
    backups=[dict(profile=list(p),**measurements[p]) for p in sorted(measurements,key=lambda p:measurements[p]['seconds']) if p!=profile]
    db[key]={'backups':backups,'profile':list(profile),'seconds':measurements[profile]['seconds'],'measurements':[{'profile':list(p),**v} for p,v in measurements.items()]}
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(db,ensure_ascii=False,indent=2),encoding='utf8');os.replace(tmp,path)

# Fixed text, two measured runs. No question from the user is sent anywhere.
PROMPT=('Explain in detail how Mixture of Experts neural networks work. Include routing, expert selection, '
        'training, inference, memory bandwidth, and practical examples. Write at least 1000 words.')

def benchmark(base):
    result=[]; draft_n=0; draft_accepted=0
    for _ in range(2):
        payload={'prompt':PROMPT,'n_predict':128,'temperature':0.0,'seed':42,'ignore_eos':True,'cache_prompt':False,'stream':False}
        req=urllib.request.Request(base+'/completion',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=120) as r: data=json.loads(r.read())
        t=data['timings']; p=float(t['prompt_per_second']);d=float(t['predicted_per_second'])
        if not all(math.isfinite(v) and v>0 for v in (p,d)) or int(t.get('predicted_n',0))<32:raise ValueError('invalid benchmark timings')
        draft_n+=int(t.get('draft_n',0));draft_accepted+=int(t.get('draft_n_accepted',0))
        # A representative RAG task, not just output tokens; lower is better.
        result.append((p,d,512/p+256/d))
    p,d,s=map(lambda a:sum(a)/len(a),zip(*result))
    return {'prompt_tps':round(p,3),'generation_tps':round(d,3),'seconds':round(s,3),'draft_n':draft_n,'draft_accepted':draft_accepted}

def cache_stats(text):
    hits=misses=0;uploaded=0.0
    for m in re.finditer(r'hits\s*=\s*(\d+),\s*misses\s*=\s*(\d+).*?uploaded\s*=\s*([0-9.]+) MiB',text):
        hits+=int(m[1]);misses+=int(m[2]);uploaded+=float(m[3])
    return {'hits':hits,'misses':misses,'hit_rate':100*hits/max(1,hits+misses),'uploaded_mib':uploaded}

def backups(path,key,allowed,ctx,helptext):
    import tune_pro
    try:
        rows=json.loads(Path(path).read_text(encoding='utf8'))[key]['backups']
        out=[]
        for row in rows:
            mode,n=row['profile']
            base=mode.split('+')[0]
            if n!=ctx or (base,n) not in allowed:continue
            if mode!=base and mode not in tune_pro.variants(base,helptext):continue
            if 0<float(row['seconds'])<math.inf:out.append((mode,n))
        return out
    except (OSError,TypeError,ValueError,KeyError,AttributeError):return []
