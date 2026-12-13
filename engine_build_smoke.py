"""Validate built Windows binary, avoiding PowerShell native stderr semantics."""
from pathlib import Path
import subprocess, sys
p=Path(sys.argv[1]).resolve();exe=p/'llama-server.exe'
for option,name in [('--help','server-help.txt'),('--version','server-version.txt')]:
    r=subprocess.run([str(exe),option],cwd=p,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=90)
    text=r.stdout.decode('utf8','replace');(p/name).write_text(text,encoding='utf8')
    if r.returncode:raise SystemExit(f'{option} failed: {r.returncode} {text[-1000:]}')
    if option=='--help':
        for f in ('--moe-cache-mib','--moe-cache-cpu-share','--cpu-moe','--override-tensor','--mmproj','--fit','--metrics','--lazy-mode','--spec-type','--spec-draft-n-max','draft-mtp'):
            if f not in text:raise SystemExit('Missing option: '+f)
print('PASS: patched Windows engine help/version')
