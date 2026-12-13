"""Windows build entry point shared by GitHub Actions and build.bat."""
import os,subprocess,sys,json
from pathlib import Path

def run(*args,timeout=900):
    print('Running',args,flush=True)
    subprocess.run([sys.executable,'-X','utf8',*args],check=True,timeout=timeout)

def test():
    run('-c','import webview, PIL.ImageGrab')
    for file in sorted(Path('.').glob('test_*.py')):
        if file.name=='test_browser_lifecycle.py':
            run('-m','pytest','-q',file.name)
        else:
            run(file.name)
    run('selftest.py')

def trim(root):
    # Only disposable build outputs in the private bundled interpreter.
    import shutil
    root=Path(root)
    for folder in sorted(root.rglob('__pycache__'),reverse=True):
        if folder.is_dir() and not folder.is_symlink():shutil.rmtree(folder)
    for path in root.rglob('*'):
        if path.is_file() and path.suffix.lower() in ('.pdb','.pyc','.pyo'):
            path.unlink()

def build():
    run('prepare_searx.py')
    run('searx_smoke.py',timeout=300)
    run('prepare_audio.py')
    run('prepare_engines.py',timeout=6000)
    trim('searx_bundle')
    run('-m','PyInstaller',*ARGS,timeout=2400)

def smoke():
    exe=Path('dist/LocalAgent.exe').resolve()
    for name in ('searx','engine'):
        report=Path(name+'-smoke.json')
        report.unlink(missing_ok=True)
        subprocess.run([str(exe),'--selftest-'+name,str(report.resolve())],check=True,timeout=300)
        result=json.loads(report.read_text(encoding='utf-8-sig'))
        print(result)
        if not result.get('ok'):raise RuntimeError(name+' smoke failed')
    print('LocalAgent.exe bytes',exe.stat().st_size)

ARGS=[
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--name",
    "LocalAgent",
    "--collect-all",
    "ddgs",
    "--collect-all",
    "primp",
    "--collect-all",
    "httpx",
    "--collect-all",
    "trafilatura",
    "--collect-all",
    "courlan",
    "--collect-all",
    "htmldate",
    "--collect-all",
    "playwright",
    "--collect-all",
    "tkinterdnd2",
    "--collect-all",
    "certifi",
    "--collect-all",
    "truststore",
    "--collect-all",
    "psutil",
    "--collect-all",
    "webview",
    "--collect-all",
    "pythonnet",
    "--collect-all",
    "clr_loader",
    "--hidden-import",
    "PIL.ImageGrab",
    "--collect-all",
    "pyautogui",
    "--collect-all",
    "pywinauto",
    "--collect-all",
    "comtypes",
    "--collect-all",
    "sounddevice",
    "--collect-all",
    "_sounddevice_data",
    "--exclude-module",
    "pytest",
    "--exclude-module",
    "IPython",
    "--exclude-module",
    "matplotlib",
    "--exclude-module",
    "notebook",
    "--exclude-module",
    "pandas",
    "--noupx",
    "--add-data",
    "searx_bundle;searx_bundle",
    "--add-data",
    "vendor/third_party_licenses;third_party_licenses",
    "--add-data",
    "engine_bundle;engine_bundle",
    "--add-data",
    "audio_bundle;audio_bundle",
    "--add-data",
    "local-agent-pro.html;.",
    "--add-data",
    "mathjax-tex-svg.js;.",
    "--add-data",
    "MATHJAX-LICENSE.txt;.",
    "--hidden-import",
    "pypdf",
    "--hidden-import",
    "docx",
    "--hidden-import",
    "openpyxl",
    "app.py"
]

if __name__=='__main__':
    os.chdir(Path(__file__).resolve().parent)
    {'test':test,'build':build,'smoke':smoke}[sys.argv[1]]()
