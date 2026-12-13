"""Fetch pinned upstream sources, verify their contents and apply the Vulkan patch."""
from pathlib import Path, PurePosixPath
import hashlib, json, os, shutil, subprocess, sys, tempfile, urllib.request, zipfile
ROOT = Path(__file__).resolve().parent
BASE = '62e9a6c5690a52758c4c0e0ae2512b3f5ddb6d1c'
PATCH = ROOT / 'engine-source-localagent-vulkan-moe-fix.patch'
def manifest():
    m = json.loads((ROOT/'engine-source-source-manifest.json').read_text(encoding='utf8'))
    if m['base'] != BASE or hashlib.sha256(PATCH.read_bytes().replace(b'\r\n',b'\n')).hexdigest() != m['patch_sha256']:
        raise RuntimeError('Invalid source manifest or patch')
    return m

def assemble(destination=None):
    m = manifest()
    if destination is None:
        print('PASS: pinned source and patch manifest'); return
    destination = Path(destination).resolve()
    with tempfile.TemporaryDirectory(prefix='localagent-src-') as td:
        work = Path(td); archive = work/'upstream.zip'; src = work/'llama.cpp-master'; src.mkdir()
        local = os.environ.get('LOCALAGENT_UPSTREAM_ZIP')
        if local: shutil.copyfile(local, archive)
        else:
            url = 'https://codeload.github.com/ggml-org/llama.cpp/zip/'+BASE
            subprocess.run(['curl','--fail','--location','--retry','3','--output',str(archive),url],check=True)
        with zipfile.ZipFile(archive) as z:
            entries = []
            for i in z.infolist():
                if i.is_dir(): continue
                p = PurePosixPath(i.filename)
                if p.is_absolute() or '..' in p.parts or len(p.parts)<2 or '\\' in i.filename or ':' in i.filename: raise RuntimeError('Unsafe source path')
                rel = '/'.join(p.parts[1:]); entries.append((rel,i))
            h=hashlib.sha256(); seen=set()
            for rel,i in sorted(entries,key=lambda x:x[0]):
                if rel in seen: raise RuntimeError('Duplicate source path')
                seen.add(rel); data=z.read(i); h.update(rel.encode()+b'\0'+hashlib.sha256(data).digest()); target=src/rel; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data)
            if h.hexdigest()!=m['tree_sha256']: raise RuntimeError('Upstream tree SHA256 mismatch')
        subprocess.run(['git','apply','--check',str(PATCH)],cwd=src,check=True)
        subprocess.run(['git','apply',str(PATCH)],cwd=src,check=True)
        with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED,compresslevel=3) as z:
            for p in sorted(src.rglob('*')):
                if p.is_file(): z.write(p,'llama.cpp-master/'+p.relative_to(src).as_posix())
    print('PASS: verified pinned upstream and applied Vulkan patch')
if __name__=='__main__': assemble(sys.argv[1] if len(sys.argv)>1 else None)
