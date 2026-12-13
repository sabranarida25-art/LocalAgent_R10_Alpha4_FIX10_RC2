"""Portable Strata Control; never expose or reuse a user's running server."""
import os, re, secrets, subprocess
from pathlib import Path

REPO='Niko1221/Strata'

def asset(data,kind):
    matches=[a for a in data['assets'] if re.fullmatch(
        r'strata-control-[\w.-]+-windows-x86_64\.zip',a['name'],re.I) and a.get('digest')]
    if len(matches)!=1:
        raise RuntimeError('Нет однозначного проверяемого архива Strata Control Windows x64')
    return matches[0]

def extract(archive,dest):
    from multi_engine import _unzip
    _unzip(archive,dest)
    for pattern in ('strata_control/__main__.py','strata_control/cli.py','strata.exe'):
        entries=list(dest.rglob(pattern))
        if len(entries)==1:return entries[0]
    raise RuntimeError('Strata Control CLI отсутствует')

def prefix(entry):
    from multi_engine import private_python
    if entry.suffix=='.exe':return [str(entry)]
    python=next((str(p) for p in entry.parent.parent.rglob('python.exe')),None)
    module='strata_control' if entry.name=='__main__.py' else 'strata_control.cli'
    return [python or private_python(),'-B','-c',
        'import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("'+module+'",run_name="__main__")',
        str(entry.parent.parent)]

def arguments(model,ctx,port,data):
    if Path(model).suffix.lower()!='.gguf' or ctx<1:raise ValueError('Strata requires GGUF and context')
    return ['launch','--model-path',str(Path(model).resolve().parent),'--data-dir',str(data),
            '--context',str(ctx//1024)+'k' if ctx%1024==0 else str(ctx),
            '--access','local','--port',str(port),'--parallel','1','--vision','off',
            '--api-key-env','LOCALAGENT_STRATA_KEY','--no-tui','--yes']

def command(entry,kind,model,ctx,port,key):
    from multi_engine import MARKER, _is_link
    entry=Path(entry)
    root=next(p for p in entry.parents if (p/MARKER).is_file())
    data=root.parent/('runtime-'+kind+'-'+key[:20])
    if _is_link(data):raise ValueError('Linked Strata data folder')
    data.mkdir(exist_ok=True)
    env={k:v for k,v in os.environ.items() if not k.startswith(('STRATA_','PYTHON','VIRTUAL_ENV'))}
    env.update(LOCALAGENT_STRATA_KEY=secrets.token_urlsafe(32),PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1',
        STRATA_HOME=str(data),LOCALAPPDATA=str(data),APPDATA=str(data),USERPROFILE=str(data),HOME=str(data))
    cmd=prefix(entry)+arguments(model,ctx,port,data)
    result=subprocess.run(cmd[:-1]+['--plan','--output','json'],cwd=entry.parent,env=env,
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
        timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    plan=result.stdout.decode('utf8','replace').lower()
    backend=kind.split('-')[1]
    if result.returncode or backend not in plan or 'qwen4' not in plan:
        raise RuntimeError('План Strata не подтвердил Qwen4 и '+backend+' (код '+str(result.returncode)+')')
    return cmd,env
