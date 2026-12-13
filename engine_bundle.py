"""One versioned Vulkan engine for all models; archive, never merge, old DLLs."""
import hashlib, json, os, shutil, sys, tempfile, uuid, datetime, subprocess
from pathlib import Path

ENGINE_SUBDIR = 'alpha4-vulkan-fix2'
ENGINE_ID = '62e9a6c5690a52758c4c0e0ae2512b3f5ddb6d1c-localagent-moe-fix1'
REQUIRED = frozenset(('llama-server.exe','llama.dll','ggml.dll','ggml-base.dll','ggml-vulkan.dll','ggml-cpu.dll','mtmd.dll','libomp.dll'))
MARKER = 'engine-manifest.json'

def bundle_path():
    return Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / 'engine_bundle' / 'vulkan'

def digest(path):
    with open(path,'rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def make_manifest(folder):
    folder=Path(folder)
    files={p.name:digest(p) for p in sorted(folder.iterdir()) if p.is_file() and p.name != MARKER}
    if not REQUIRED.issubset(files): raise RuntimeError('Missing engine files: '+str(sorted(REQUIRED-files.keys())))
    manifest={'engine_id':ENGINE_ID,'files':files}
    (folder/MARKER).write_text(json.dumps(manifest,indent=2),encoding='utf8')
    return manifest

def verify(folder):
    folder=Path(folder)
    try:
        m=json.loads((folder/MARKER).read_text(encoding='utf-8-sig'))
        files=m['files']
        if m['engine_id']!=ENGINE_ID or not isinstance(files,dict) or not REQUIRED.issubset(files): return None
        if set(p.name for p in folder.iterdir()) != set(files)|{MARKER}: return None
        for name,value in files.items():
            p=folder/name
            if Path(name).name!=name or '/' in name or '\\' in name or not p.is_file() or p.is_symlink() or digest(p)!=value:return None
        return m
    except (OSError,ValueError,TypeError,KeyError):return None

def archive(root, old, log):
    if not old.exists():return None
    if old.is_symlink() or not old.is_dir():raise RuntimeError('Нестандартная папка движка, не перемещаю: '+str(old))
    history=root.parent/'engine-history'
    history.mkdir(parents=True,exist_ok=True)
    dest=history/(old.name+'-'+uuid.uuid4().hex[:12])
    old.rename(dest)
    try:
        with (history/'history.jsonl').open('a',encoding='utf8') as f:
            f.write(json.dumps({'original':str(old),'archive':str(dest),'date':datetime.datetime.now(datetime.timezone.utc).isoformat()},ensure_ascii=False)+'\n')
    except OSError as e:log('Запись журнала архива: '+str(e))
    log('Архив старого движка: '+str(dest))
    return dest

def check_busy(root):
    """Never start another inference engine while a previous owned server runs."""
    if os.name!='nt':return
    import psutil
    root=Path(root).resolve()
    for p in psutil.process_iter(['name','exe']):
        try:
            info=p.info
            if str(info.get('name','')).casefold()!='llama-server.exe':continue
            exe=info.get('exe')
            if exe and Path(exe).resolve().is_relative_to(root):
                raise RuntimeError(f'Предыдущий LocalAgent llama-server (PID {p.pid}) ещё работает. Закройте старый LocalAgent/PowerShell; при зависании перезапустите Windows.')
        except (psutil.NoSuchProcess,psutil.AccessDenied,OSError):continue

def install_current(root, log=print, source=None):
    root=Path(root); source=Path(source) if source is not None else bundle_path()
    root.mkdir(parents=True,exist_ok=True)
    check_busy(root)
    expected=verify(source)
    if expected is None:raise RuntimeError('В EXE нет полного исправленного Vulkan или не совпадает SHA-256. Сборка отклонена; старый движок не запускается.')
    parent=root/ENGINE_SUBDIR;parent.mkdir(exist_ok=True)
    target=parent/'vulkan'
    if verify(target)!=expected:
        with tempfile.TemporaryDirectory(prefix='.engine-stage-',dir=root) as tmp:
            staged=Path(tmp)/'vulkan';shutil.copytree(source,staged)
            if verify(staged)!=expected:raise RuntimeError('Проверка копии Vulkan не пройдена')
            backup=archive(root,target,log) if target.exists() else None
            try:staged.rename(target)
            except Exception:
                if backup is not None:backup.rename(target)
                raise
    # Migrate only known legacy engine locations, after the new copy is verified.
    # Old models, settings, browser profiles and unrelated folders never touched.
    old_paths=[root/'vulkan',root/'cuda',root/'qwen4-moe-alpha4']
    old_paths+=sorted(p for p in root.glob('previous-vulkan-*') if p.is_dir())
    for old in old_paths:
        if old.exists():
            try:archive(root,old,log)
            except OSError as e:log('Старый движок оставлен на диске (занят/нет доступа), не используется: '+str(old)+' '+str(e))
    log('Активный Vulkan: '+str(target)+' | '+ENGINE_ID)
    return target/'llama-server.exe'


def smoke_test():
    """Called by CI inside the single compiled EXE, without model or GPU."""
    with tempfile.TemporaryDirectory(prefix='localagent-smoke-') as tmp:
        root=Path(tmp)/'llama'
        exe=install_current(root,log=lambda _:None)
        p=subprocess.run([str(exe),'--help'],cwd=exe.parent,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        text=p.stdout.decode('utf8','replace')
        flags=('--moe-cache-mib','--moe-cache-cpu-share','--mmproj','--spec-type','draft-mtp','--fit','--metrics')
        if p.returncode or not all(f in text for f in flags):raise RuntimeError('Packaged server smoke failed: '+text[-1500:])
        return {'ok':True,'engine_id':ENGINE_ID,'files':len(verify(exe.parent)['files']),'flags':list(flags),'gpu_runtime_tested':False}

_runtime=None

def runtime(root, log=print):
    """Use one verified copy inside the unpacked EXE, including for VL."""
    global _runtime
    root=Path(root)
    if not getattr(sys,'frozen',False):
        _runtime=install_current(root,log)
        return _runtime
    source=bundle_path()
    expected=verify(source)
    if not expected:raise RuntimeError('Повреждён комплект Vulkan')
    root.mkdir(exist_ok=True,parents=True)
    check_busy(root)
    old=root/ENGINE_SUBDIR/'vulkan'
    from multi_engine import _is_link
    if not any(_is_link(p) for p in (root,old.parent,old,old/MARKER)) and verify(old)==expected:
        try:
            for name in [*expected['files'],MARKER]:(old/name).unlink()
            old.rmdir()
        except OSError as exc:log('Не удалось удалить дубликат Vulkan: '+str(exc))
    _runtime=source/'llama-server.exe'
    return _runtime

def active_server():
    return str(_runtime) if _runtime is not None else None
