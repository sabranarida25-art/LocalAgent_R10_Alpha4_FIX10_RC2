from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import engine_bundle as e
with TemporaryDirectory() as d:
    root=Path(d)/'data'/'llama';source=Path(d)/'bundle';source.mkdir()
    for name in e.REQUIRED:(source/name).write_bytes(name.encode())
    e.make_manifest(source)
    for old in (root/'vulkan',root/'cuda',root/'qwen4-moe-alpha4'/'vulkan'):
        old.mkdir(parents=True);(old/'old.dll').write_bytes(b'old')
    model=root.parent/'models';model.mkdir();(model/'keep.gguf').write_bytes(b'model')
    exe=e.install_current(root,source=source)
    assert exe==root/e.ENGINE_SUBDIR/'vulkan'/'llama-server.exe'
    assert e.verify(exe.parent)==e.verify(source)
    assert not (root/'vulkan').exists() and not (root/'qwen4-moe-alpha4').exists()
    assert len(list((root.parent/'engine-history').rglob('old.dll')))==3
    assert (model/'keep.gguf').read_bytes()==b'model'
    assert e.install_current(root,source=source)==exe
    exe.write_bytes(b'corrupted')
    assert e.install_current(root,source=source)==exe and e.verify(exe.parent)
    (source/'ggml-vulkan.dll').write_bytes(b'bad')
    try:e.install_current(root,source=source)
    except RuntimeError:pass
    else:raise AssertionError('Bad bundle accepted')
    assert e.verify(exe.parent)
    (exe.parent/'legacy.dll').write_bytes(b'extra')
    assert not e.verify(exe.parent)
print('PASS: new engine only, version/hash, idempotent install, archive old engines, preserve models, reject corrupt package, reject mixed DLLs')
