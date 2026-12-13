"""Build and package only the patched engine from the pinned source archive."""
import os, subprocess, shutil
from pathlib import Path
from engine_bundle import verify

def main():
    if os.name!='nt':raise SystemExit('Windows x64 required')
    root=Path(__file__).resolve().parent
    subprocess.run([shutil.which('pwsh') or 'powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',str(root/'build-vulkan.ps1')],cwd=root,check=True)
    if verify(root/'engine_bundle'/'vulkan') is None:raise RuntimeError('Patched engine manifest invalid')
if __name__=='__main__':main()
