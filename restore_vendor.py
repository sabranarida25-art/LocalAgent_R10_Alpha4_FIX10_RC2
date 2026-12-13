"""Restore the complete bundled source tree before checking or building."""
from pathlib import Path, PurePosixPath
import hashlib, json, zipfile, shutil, tempfile

ROOT = Path(__file__).resolve().parent

def restore(root=ROOT):
    root = Path(root)
    archive = root / 'vendor_sources.zip'
    manifest = json.loads((root / 'vendor_manifest.json').read_text(encoding='utf-8'))
    chunks = []
    for i, part in enumerate(manifest['parts'], 1):
        name = f'vendor-sources.part{i:03d}'
        if part['name'] != name: raise ValueError('Invalid vendor part name')
        data = (root / name).read_bytes()
        if len(data) != part['size'] or hashlib.sha256(data).hexdigest() != part['sha256']:
            raise ValueError('Vendor part checksum mismatch: ' + name)
        chunks.append(data)
    combined = b''.join(chunks)
    if hashlib.sha256(combined).hexdigest() != manifest['archive_sha256']:
        raise ValueError('Combined vendor archive checksum mismatch')
    archive.write_bytes(combined)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != manifest['archive_sha256']:
        raise ValueError('vendor_sources.zip checksum mismatch: upload original file again')
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / 'vendor'
        stage.mkdir()
        entries = z.infolist()
        if len(entries) != len(manifest['files']) or set(z.namelist()) != set(manifest['files']):
            raise ValueError('Vendor archive manifest mismatch')
        for entry in entries:
            p = PurePosixPath(entry.filename)
            if p.is_absolute() or '..' in p.parts or '\\' in entry.filename or ':' in entry.filename or not p.parts:
                raise ValueError('Unsafe vendor archive path')
            data = z.read(entry)
            if hashlib.sha256(data).hexdigest() != manifest['files'][entry.filename]:
                raise ValueError('Vendor source checksum mismatch: '+entry.filename)
            dest = stage.joinpath(*p.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        target = root / 'vendor'
        # Only the generated vendor directory is replaced, never user data.
        if target.exists(): shutil.rmtree(target)
        stage.rename(target)
    print(f"Restored {len(entries)} verified vendor files.")

if __name__ == '__main__': restore()
