"""Offline inference; uv provisions only the selected audio runtime on first use."""
import os, sys, json, subprocess, time, tempfile, shutil
from pathlib import Path
DEPS={'musicgen':['torch>=2.6,<3','transformers>=4.51,<5','scipy','sentencepiece'], 'speech':['faster-whisper==1.2.1','av>=11,<19','scipy>=1.11,<2']}
DEPS.update(tts_ru=['torch>=2.6,<3','numpy','scipy','num2words'],tts_other=['piper-tts>=1.5,<2','numpy','scipy'])
def run_audio(root, role, output, prompt='', input_file='', seconds=8, stop=lambda:False, status=lambda s:None, extra=None):
    root=Path(root)/'audio-runtime'; root.mkdir(parents=True,exist_ok=True)
    bundle=Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/'audio_bundle'
    uv=bundle/'uv.exe'; worker=bundle/'audio_worker.py'
    if not uv.is_file() and not getattr(sys,'frozen',False):
        uv=Path(shutil.which('uv') or 'uv.exe'); worker=Path(__file__).with_name('audio_worker.py')
    if not uv.is_file() or not worker.is_file(): raise RuntimeError('Не найден встроенный аудиодвижок. Пересоберите полный проект.')
    output=Path(output).resolve(); output.parent.mkdir(parents=True,exist_ok=True)
    config={'role':role,'output':str(output),'prompt':prompt,'input':input_file,'seconds':min(20,max(4,int(seconds)))}
    config.update(extra or {})
    env=os.environ.copy(); env.update(UV_CACHE_DIR=str(root/'cache'),UV_PYTHON_INSTALL_DIR=str(root/'python'),HF_HOME=str(root/'models'),PYTHONUTF8='1',PYTHONIOENCODING='utf-8',HF_HUB_DISABLE_TELEMETRY='1')
    # PyInstaller's temporary DLL directory should not affect the independent interpreter.
    if getattr(sys,'frozen',False) and os.name=='nt':
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    cmd=[str(uv),'run','--no-project','--python','3.12']
    if role=='tts_ru':cmd+=['--index','https://download.pytorch.org/whl/cpu']
    for dep in DEPS[role]: cmd+=['--with',dep]
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        cfg=Path(tmp)/'request.json';cfg.write_text(json.dumps(config,ensure_ascii=False),encoding='utf-8')
        cmd+=['python',str(worker),str(cfg)]
        logfile=root/(role+'.log')
        status('Аудиодвижок: проверка / загрузка Python, библиотек и модели…')
        try:
            with open(logfile,'wb') as log:
                proc=subprocess.Popen(cmd,cwd=root,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                try:
                    while proc.poll() is None:
                        if stop():
                            if os.name=='nt': subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                            else: proc.terminate()
                            raise InterruptedError('Аудиозадача остановлена')
                        try:
                            with open(logfile,'rb') as r:
                                r.seek(max(0,logfile.stat().st_size-4096)); lines=r.read().decode('utf-8','replace').replace('\r','\n').splitlines()
                            if lines: status('Аудиодвижок: '+lines[-1][:200])
                        except OSError: pass
                        time.sleep(.5)
                finally:
                    if proc.poll() is None: proc.kill();proc.wait()
                if proc.returncode:
                    detail=logfile.read_text(encoding='utf-8',errors='replace').strip().splitlines()
                    raise RuntimeError(f'Аудиодвижок: код {proc.returncode}. {detail[-1][:400] if detail else "Нет сообщения"}. Журнал: {logfile}')
        finally:
            if getattr(sys,'frozen',False) and os.name=='nt': ctypes.windll.kernel32.SetDllDirectoryW(str(sys._MEIPASS))
    if not output.is_file() or output.stat().st_size==0: raise RuntimeError('Аудиодвижок не создал результат')
    return str(output)
