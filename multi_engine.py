"""FIX10 portable inference candidates. Downloads verified official release assets.
Only directories created by this module can be cleaned. No installer scripts,
registry changes, model downloads, or shell execution.
"""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request, zipfile
from pathlib import Path

LLAMA_REPO = 'ggml-org/llama.cpp'
COLIBRI_REPO = 'JustVugg/colibri'
COLIBRI_TAG = 'v2.4.0'
COLIBRI_ZIP = 'colibri-v2.4.0-windows-x86_64.zip'
COLIBRI_CUDA_ZIP = 'colibri-v2.4.0-windows-x86_64-cuda.zip'
COLIBRI_HASHES = {
    COLIBRI_ZIP:'7ca472458bb8770c10f3cc6aebda528a9af97e92fc5dcce2c547a831612a5bd0',
    COLIBRI_CUDA_ZIP:'1bb0f3ace32143b065bd07184d8a32d958c401c075325916d49ba791053454b3',
}
MANAGED = 'fix10-managed'
MARKER = 'localagent-managed.json'
KINDS = ('strata-cuda','strata-hip','llama-cuda','colibri-vulkan','colibri-cuda')
BENCHMARK_PROMPT = ('Explain in detail how Mixture of Experts neural networks work. Include routing, expert selection, '
                    'training, inference, memory bandwidth, and practical examples. Write at least 1000 words.')

def hardware():
    if os.name != 'nt': return ''
    try:
        p = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
            'Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,PNPDeviceID | ConvertTo-Json -Compress'],
            capture_output=True, timeout=12, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return p.stdout.decode('utf-8','replace').strip() if p.returncode == 0 else ''
    except (OSError,subprocess.SubprocessError): return ''

def supported_os():
    return os.name=='nt'

def candidates(hw, model):
    if not supported_os() or not hw: return []
    nvidia='nvidia' in hw.lower()
    gpu=any(x in hw.lower() for x in ('nvidia','radeon','amd','intel'))
    result=['llama-cuda'] if nvidia else []
    if gpu and 'qwen4-35b-a3b' in str(model).lower():
        result.append('colibri-vulkan')
        result.extend(strata_kinds(hw))
        if nvidia:result.append('colibri-cuda')
    return result

def strata_kinds(hw):
    kinds=[]
    if 'nvidia' in hw.lower():kinds.append('strata-cuda')
    if re.search(r'(?i)radeon.*?(?:RX\s*9\d{3}|R9700)|gfx12\d{2}',hw):
        kinds.append('strata-hip')
    return kinds

def skipped_engines(hw):
    return [dict(engine=k,status='skipped',reason='Нет NVIDIA' if k.endswith('cuda')
                 else 'Windows HIP требует поддерживаемую Radeon RDNA4')
            for k in ('strata-cuda','strata-hip') if k not in strata_kinds(hw)]

def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def _request(url):
    return urllib.request.Request(url,headers={'User-Agent':'LocalAgent-FIX10','Accept':'application/vnd.github+json'})

def release(repo, tag=None):
    suffix='latest' if tag is None else 'tags/'+tag
    with urllib.request.urlopen(_request('https://api.github.com/repos/'+repo+'/releases/'+suffix),timeout=20) as r:
        return json.load(r)

def choose_assets(data):
    assets=data.get('assets',[])
    for major in ('12','13'):
        for a in assets:
            match=re.search(r'-bin-win-cuda-('+major+r'(?:\.\d+)*)-x64\.zip$',a['name'],re.I)
            if not match or a['name'].lower().startswith('cudart'):continue
            libs=[x for x in assets if x['name'].lower()=='cudart-llama-bin-win-cuda-'+match[1].lower()+'-x64.zip']
            if len(libs)==1:return [a,libs[0]]
    raise RuntimeError('Не найдена совместимая пара Windows x64 CUDA server/runtime в официальном релизе')

def _safe_relative(name):
    # Windows path rules, also enforced when tested on Linux.
    raw=name.replace('\\','/');p=Path(raw)
    if raw.startswith('/') or p.is_absolute() or '..' in p.parts or ':' in raw or any(x.endswith((' ','.')) for x in p.parts):
        raise ValueError('Unsafe archive member: '+name)
    if any(re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',x) for x in p.parts):
        raise ValueError('Reserved archive path')
    return p

def _is_link(path):
    return Path(path).is_symlink() or bool(getattr(os.path,'isjunction',lambda _:False)(path))

def _download(asset, repo, stage, status, cancelled=lambda:False, pinned=None):
    name=asset['name'];url=asset['browser_download_url'];digest=asset.get('digest') or ''
    if pinned: digest='sha256:'+pinned
    if not url.startswith('https://github.com/'+repo+'/releases/download/') or not re.fullmatch(r'sha256:[a-f0-9]{64}',digest):
        raise ValueError('Missing official SHA-256 or invalid release URL')
    if _safe_relative(name).name!=name:raise ValueError('Invalid asset filename')
    archive=Path(stage)/name;total=int(asset['size']);count=0;h=hashlib.sha256();start=time.monotonic()
    if not 0<total<=3*1024**3:raise ValueError('Unsupported archive size')
    if shutil.disk_usage(stage).free<total+1024**3:raise OSError('Недостаточно места для распаковки движка')
    with urllib.request.urlopen(_request(url),timeout=25) as r, archive.open('wb') as f:
        while True:
            if cancelled():raise InterruptedError('Загрузка отменена')
            if time.monotonic()-start>1200:raise TimeoutError('Таймаут загрузки движка')
            block=r.read(1024*1024)
            if not block:break
            count+=len(block)
            if count>total:raise ValueError('Asset exceeds published size')
            h.update(block);f.write(block)
            if count==total or count%(8*1024**2)==0:
                elapsed=time.monotonic()-start
                status(f'Скачивание {name}: {count*100/total:.1f}% · осталось {100-count*100/total:.1f}% · {count/1e6:.0f}/{total/1e6:.0f} МБ · осталось ~{elapsed*(total-count)/max(1,count):.0f} с')
    if count!=total or 'sha256:'+h.hexdigest()!=digest:raise ValueError('Release SHA-256 mismatch')
    return archive

def _unzip(archive, dest, flatten=False, overlay=False):
    with zipfile.ZipFile(archive) as z:
        if sum(x.file_size for x in z.infolist())>5*1024**3:raise ValueError('Expanded archive too large')
        for member in z.infolist():
            rel=_safe_relative(member.filename)
            if ((member.external_attr>>16)&0o170000)==0o120000:raise ValueError('Symlink in archive')
            if member.is_dir():continue
            target=Path(dest)/(rel.name if flatten else rel)
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists() and not overlay:
                with z.open(member) as f:
                    if sha(target)!=hashlib.file_digest(f,'sha256').hexdigest():raise ValueError('Conflicting runtime files')
                continue
            with z.open(member) as src,target.open('wb') as dst:shutil.copyfileobj(src,dst)

def _managed_root(root):
    base=Path(root)/MANAGED
    if _is_link(base):raise ValueError('Managed directory is a link; refusing')
    base.mkdir(parents=True,exist_ok=True)
    return base

def _installed(folder,kind):
    if _is_link(folder) or not folder.is_dir():return None
    try:
        m=json.loads((folder/MARKER).read_text(encoding='utf8'))
        if m['kind']!=kind or not m.get('files'):return None
        for name,value in m['files'].items():
            p=folder/_safe_relative(name)
            if _is_link(p) or not p.is_file() or not p.resolve().is_relative_to(folder.resolve()) or sha(p)!=value:return None
        exe=folder/_safe_relative(m['entry'])
        if not exe.is_file() or m['entry'] not in m['files']:return None
        return str(exe)
    except (OSError,ValueError,TypeError,KeyError):return None

def acquire(root,kind,status,log,cancelled=lambda:False):
    if kind not in KINDS:raise ValueError('Unknown candidate')
    root=_managed_root(root);target=root/kind
    if target.exists():
        exe=_installed(target,kind)
        if exe:return exe
        raise RuntimeError('Существующая папка движка не прошла проверку; не перезаписываем: '+str(target))
    with tempfile.TemporaryDirectory(prefix='.stage-',dir=root) as tmp:
        stage=Path(tmp);dest=stage/'engine';dest.mkdir()
        if kind.startswith('strata-'):
            import strata_adapter as adapter
            repo=adapter.REPO
            data=release(repo)
            arc=_download(adapter.asset(data,kind),repo,stage,status,cancelled)
            entry=adapter.extract(arc,dest)
            arc.unlink()
        elif kind=='llama-cuda':
            data=release(LLAMA_REPO);assets=choose_assets(data);repo=LLAMA_REPO
            for a in assets:
                arc=_download(a,repo,stage,status,cancelled);_unzip(arc,dest,flatten=True);arc.unlink()
            entry=dest/'llama-server.exe'
        else:
            data=release(COLIBRI_REPO,COLIBRI_TAG);repo=COLIBRI_REPO
            names=[COLIBRI_ZIP]+([COLIBRI_CUDA_ZIP] if kind=='colibri-cuda' else [])
            for i,name in enumerate(names):
                a=next(x for x in data['assets'] if x['name']==name)
                arc=_download(a,repo,stage,status,cancelled,COLIBRI_HASHES[name]);_unzip(arc,dest,overlay=bool(i));arc.unlink()
            entries=[p for p in dest.rglob('coli') if p.is_file()]
            if len(entries)!=1:raise RuntimeError('Colibri launcher not found or ambiguous')
            entry=entries[0]
        if not entry.is_file():raise RuntimeError('Missing inference server')
        files={str(p.relative_to(dest)).replace('\\','/'):sha(p) for p in dest.rglob('*') if p.is_file()}
        (dest/MARKER).write_text(json.dumps({'kind':kind,'repo':repo,'tag':data['tag_name'],'entry':str(entry.relative_to(dest)).replace('\\','/'),'files':files}),encoding='utf8')
        dest.rename(target)
    log('Проверенный архив установлен: '+kind+' '+data['tag_name'])
    return str(target/entry.relative_to(dest))

def cleanup(root, keep, log=print, tested=None):
    from strata_adapter import REPO
    base=Path(root)/MANAGED
    if not base.is_dir() or _is_link(base):return
    for kind in KINDS:
        if kind==keep or (tested is not None and kind not in tested):continue
        p=base/kind
        if not p.is_dir() or _is_link(p):continue
        try:
            m=json.loads((p/MARKER).read_text(encoding='utf8'))
            if m.get('kind')!=kind or m.get('repo') not in (LLAMA_REPO,COLIBRI_REPO,REPO):continue
            # Refuse to remove any real model weights or unexpected files in a package.
            if any(_is_link(x) for x in p.rglob('*')):
                log('Не удаляю папку со ссылками: '+str(p));continue
            if any(x.is_file() and not _is_link(x) and x.suffix.lower() in ('.gguf','.safetensors','.strata','.bin') and x.stat().st_size>64*1024**2 for x in p.rglob('*')):
                log('Не удаляю папку с весами: '+str(p));continue
            owned=m.get('files',{})
            actual={x.relative_to(p).as_posix() for x in p.rglob('*') if x.is_file() and x!=p/MARKER}
            if actual!=set(owned) or any(sha(p/x)!=owned[x] for x in actual):
                log('Сохранена папка с изменениями: '+str(p));continue
            shutil.rmtree(p);log('Удалён проигравший движок: '+kind)
        except (OSError,ValueError,TypeError) as e:log('Очистка пропущена: '+str(e)[:200])

def private_python():
    base=Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/'searx_bundle'/'python'/'python.exe'
    if base.is_file():return str(base)
    if not getattr(sys,'frozen',False):return sys.executable
    raise RuntimeError('Внутренний Python для Colibri отсутствует')

def colibri_command(entry, kind, model, ctx, port, model_key, status):
    entry=Path(entry);root=next((p for p in entry.parents if (p/MARKER).is_file()),None)
    if root is None:raise RuntimeError('Colibri package is not managed')
    python=private_python();view=root.parent/('view-'+kind+'-'+model_key[:20]);env=dict(os.environ)
    for k in list(env):
        if k.startswith(('COLI_','Q38_','Q36_')) or k in ('PYTHONHOME','PYTHONPATH','VIRTUAL_ENV'):env.pop(k,None)
    env.update(PYTHONUTF8='1',PYTHONIOENCODING='utf-8',COLI_VULKAN='1' if kind=='colibri-vulkan' else '0')
    # python312._pth in the private interpreter does not add the script folder.
    launcher=[python,'-B','-c','import sys,runpy;sys.path.insert(0,sys.argv.pop(1));sys.argv.pop(0);runpy.run_path(sys.argv[0],run_name="__main__")',str(entry.parent),str(entry)]
    if _is_link(view):raise RuntimeError('Colibri: ссылка вместо папки импорта')
    if not (view/'config.json').is_file():
        if view.exists():raise RuntimeError('Неполный импорт Colibri; сохранён для диагностики')
        status('Colibri: импорт GGUF по ссылке, без копирования весов')
        cmd=launcher+['import',str(model),'--mode','link','--out',str(view)]
        p=subprocess.run(cmd,cwd=entry.parent,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if p.returncode or not (view/'config.json').is_file():raise RuntimeError('Импорт Colibri: '+p.stdout.decode('utf8','replace')[-1500:])
    return launcher+['serve','--model',str(view),'--host','127.0.0.1','--port',str(port),'--ctx',str(ctx),'--model-id','localagent-qwen','--gpu','auto','--auto-tier'],env

def read_choice(path,key):
    try:
        row=json.loads(Path(path).read_text(encoding='utf8')).get(key)
        if isinstance(row,dict) and row.get('engine') in ('llama-vulkan',)+KINDS and isinstance(row.get('profile'),list):return row
    except (OSError,ValueError,TypeError,AttributeError):pass
    return None

def write_choice(path,key,row):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    try:db=json.loads(path.read_text(encoding='utf8'))
    except (OSError,ValueError):db={}
    if not isinstance(db,dict):db={}
    if row is None:db.pop(key,None)
    else:db[key]=row
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,delete=False) as f:
        json.dump(db,f,ensure_ascii=False,indent=2);tmp=f.name
    os.replace(tmp,path)


def benchmark_chat(llm, n=128, repeats=1, phase='screen'):
    """One common API/metric for engine comparison, not a native decode-only rate."""
    runs=[]
    for i in range(repeats):
        if llm.control.cancelled():raise InterruptedError('Остановлено')
        prompt=f'Performance comparison {phase} {i+1}. '+BENCHMARK_PROMPT
        body=llm._body([{'role':'user','content':prompt}],n,0,False,False)
        body.update(cache_prompt=False,seed=42)
        start_ns=time.perf_counter_ns()
        with llm._open_chat(llm._request_body(body)) as r:
            data=json.loads(r.read())
        elapsed_ns=time.perf_counter_ns()-start_ns
        if elapsed_ns<=0:
            raise RuntimeError(f'Некорректное время генерации ({phase}, замер {i+1}): {elapsed_ns} нс')
        usage=data.get('usage') or {}
        choice=(data.get('choices') or [{}])[0]
        count=usage.get('completion_tokens')
        msg=choice.get('message') or {}
        text=(msg.get('content') or '')+(msg.get('reasoning_content') or '')
        if type(count) is not int:
            raise RuntimeError('Нет точного целого usage.completion_tokens')
        if not max(32,int(n*.75)) <= count <= n+8:
            raise RuntimeError(f'Несопоставимая длина генерации: {count} токенов при лимите {n}')
        if not text.strip():
            raise RuntimeError('Пустой ответ движка')
        if not choice.get('finish_reason'):
            raise RuntimeError('Нет finish_reason в ответе движка')
        timings=data.get('timings') or {}
        runs.append({'tokens':count,'wall_s':elapsed_ns/1_000_000_000,
                     'native_decode_tps':timings.get('predicted_per_second'),'finish':choice['finish_reason']})
    return {'e2e_tps':round(sum(r['tokens'] for r in runs)/sum(r['wall_s'] for r in runs),3),'runs':runs}
