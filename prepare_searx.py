"""Build-time only: prepare the native SearXNG Python runtime for the one-file EXE.
Uses the official Python installed for this build; no binaries from the reference ZIP.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib

ROOT = Path(__file__).resolve().parent
BUNDLE = ROOT / 'searx_bundle'
VENDOR = ROOT / 'vendor' / 'searxng_native'


def main():
    if sys.platform != 'win32' or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise SystemExit('Build SearXNG on Windows x64 using CPython 3.12')
    for path in VENDOR.rglob("*.toml"):
        with path.open("rb") as f:
            tomllib.load(f)
    base = Path(sys.base_prefix)
    target = BUNDLE / 'python'
    if BUNDLE.exists():
        shutil.rmtree(BUNDLE)
    target.mkdir(parents=True)
    for name in ('python.exe', 'python312.dll', 'python3.dll'):
        shutil.copy2(base / name, target / name)
    for f in base.glob('vcruntime*.dll'):
        shutil.copy2(f, target / f.name)
    for f in base.glob('LICENSE*'):
        if f.is_file(): shutil.copy2(f, target / f.name)
    shutil.copytree(base / 'DLLs', target / 'DLLs', ignore=shutil.ignore_patterns('__pycache__', '*.pdb','_test*.pyd','_ctypes_test*.pyd','_tkinter.pyd','tk86t.dll','tcl86t.dll'))
    shutil.copytree(base / 'Lib', target / 'Lib', ignore=shutil.ignore_patterns('site-packages','__pycache__','test','tests','ensurepip','tkinter','idlelib','turtledemo'))
    packages = target / 'Lib' / 'site-packages'
    packages.mkdir()
    (target / 'python312._pth').write_text('.\nDLLs\nLib\nLib/site-packages\nimport site\n', encoding='ascii')
    subprocess.run([sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check', '--only-binary=:all:', '--no-compile',
                    '--target', str(packages), '-r', str(VENDOR / 'requirements-windows.txt')], check=True)
    shutil.copytree(VENDOR / 'searx', BUNDLE / 'searx', ignore=shutil.ignore_patterns('__pycache__'))
    for name in ('LICENSE','README.md','requirements-windows.txt','limiter.toml'):
        shutil.copy2(VENDOR / name, BUNDLE / name)
    shutil.copy2(ROOT / 'searx_worker.py', BUNDLE / 'searx_worker.py')
    shutil.copy2(VENDOR / 'settings.yml', BUNDLE / 'settings.yml')
    subprocess.run([str(target / 'python.exe'), '-B', '-c', 'import ssl, sqlite3, waitress, flask, flask_babel, lxml, msgspec, httpx, httpx_socks, valkey, whitenoise, anyio, h2, yaml, tzdata; print("SearXNG private runtime imports OK")'], check=True, cwd=BUNDLE)
    print('SearXNG bundle ready:', BUNDLE)


if __name__ == '__main__':
    main()
