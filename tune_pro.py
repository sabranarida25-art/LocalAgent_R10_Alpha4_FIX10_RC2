"""Resumable, single-worker tuning. Only completed samples are reusable."""
import json, math, threading, time
from pathlib import Path
from multi_engine import write_choice

class Control:
    def __init__(self):
        self.resume = threading.Event()
        self.resume.set()
        self.stopped = False

    def command(self, name):
        if name == 'pause':
            self.resume.clear()
        elif name == 'resume':
            self.stopped = False
            self.resume.set()
        elif name == 'stop':
            self.stopped = True
            self.resume.set()
        else:
            raise ValueError(name)

    def cancelled(self):
        self.resume.wait()
        return self.stopped

class Journal:
    def __init__(self, base, key, log):
        self.path = Path(base)/'autotune-pro.json'
        self.key, self.log = key, log
        self.rows = {}
        if key:
            try:
                rows = json.loads(self.path.read_text(encoding='utf8'))[key]
                if isinstance(rows,dict):
                    self.rows = rows
            except (OSError,ValueError,TypeError,KeyError):
                pass

    def get(self, name, metric):
        row = self.rows.get(name)
        if isinstance(row,dict):
            value = row.get(metric)
            if type(value) in (float,int) and math.isfinite(value) and value > 0:
                return row.copy()

    def save(self, name, row):
        if self.key:
            self.rows[name] = row
            try:
                write_choice(self.path,self.key,self.rows)
            except OSError as exc:
                self.log('AutoTune PRO — ошибка сохранения '+str(exc))

def variants(mode, helptext):
    names = ['batch','threads']
    for flag, option in [('--flash-attn','fa'),('--no-mmap','nommap'),('--cache-type-k','f16')]:
        if flag in helptext and (option!='f16' or '--cache-type-v' in helptext):
            names.append(option)
    return [mode+'+'+name for name in names]

def apply(args, option):
    args = list(args)
    def replace(flag, value):
        if flag in args:
            args[args.index(flag)+1]=str(value)
        else:
            args.extend([flag,str(value)])
    if option=='threads':
        threads=int(args[args.index('-t')+1])
        new=max(1,threads*2//3)
        replace('-t',new)
        replace('-tb',2*new)
    elif option=='batch':
        replace('-b',512)
        replace('-ub',256)
    elif option=='fa':
        replace('-fa','on')
    elif option=='nommap':
        args.append('--no-mmap')
    elif option=='f16':
        for flag in ('--cache-type-k','--cache-type-v'):
            replace(flag,'f16')
    elif option:
        raise ValueError(option)
    return args

def video_memory(hw):
    """Sample dedicated device memory after unloading the previous profile."""
    import os, subprocess, shutil
    if os.name!='nt':return {}
    try:
        if 'nvidia' in hw.lower():
            tool=shutil.which('nvidia-smi.exe',path=os.pathsep.join([
                str(Path(os.environ['SystemRoot'])/'System32'),
                str(Path(os.environ['ProgramFiles'])/'NVIDIA Corporation'/'NVSMI')]))
            if not tool:return {}
            result=subprocess.run([tool,'--query-gpu=memory.total,memory.free,utilization.gpu,temperature.gpu',
                                   '--format=csv,noheader,nounits','-i','0'],timeout=4,
                                  capture_output=True,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode:return {}
            parts=result.stdout.strip().split(',')
            total,free=map(int,parts[:2])
            extra={k:int(v) for k,v in zip(('load','temp'),parts[2:]) if v.strip().isdigit()}
        elif 'radeon' in hw.lower() or 'amd' in hw.lower():
            from amd_sensors import AMDReader
            driver=AMDReader()
            try:
                driver.open()
                vals={r['Name']:r['Value'] for r in driver.read() if r['SensorType']=='SmallData'}
                total=int(vals['GPU Memory Total'])
                free=total-int(vals['GPU Memory Used'])
                extra={}
            finally:driver.close()
        else:return {}
        if 0<=free<=total and total>0:return dict(total_mib=total,free_mib=free,**extra)
    except (OSError,ValueError,TypeError,RuntimeError,KeyError,AttributeError,subprocess.SubprocessError):
        pass
    return {}

def promising(trials, cache_variant, hw):
    if not hw:return trials
    cache=[p for p in trials if cache_variant(p[0])]
    if not cache:return trials
    sizes=sorted(cache,key=lambda p:cache_variant(p[0])[0],reverse=True)
    chosen=sizes[:2]
    for cap in (12288,10240,8192):
        match=next((x for x in sizes if cache_variant(x[0])[0]<=cap),None)
        if match and len(chosen)<4:chosen.append(match)
    return [p for p in trials if p not in cache or p in chosen]

def progress(state, start, now=None):
    value=dict(state)
    now=time.monotonic() if now is None else now
    if value.get('running') and start is not None:
        value['elapsed']=max(0,int(now-start))
    stamp=value.pop('sample_at',None)
    if stamp and value.get('eta') is not None:
        value['eta']=max(0,round(value['eta']-max(0,now-stamp)))
    if value.get('total'):
        pct=max(0,min(100,round(100*value.get('done',0)/value['total'],1)))
        value.update(percent=pct,remaining=round(100-pct,1))
    return value
