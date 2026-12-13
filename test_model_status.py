import tempfile,json
from pathlib import Path
from types import SimpleNamespace
import model_status,model_catalog
with tempfile.TemporaryDirectory() as d:
    p=SimpleNamespace(DATA=d,MODEL_TEXT_DIR=d+'/text',MODEL_VISION_DIR=d+'/vl')
    def make(folder,repo,quant):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        (folder/'m.gguf').write_bytes(b'GGUF')
        (folder/'model.json').write_text(json.dumps({'repo':repo,'quant':quant,'files':[{'name':'m.gguf','size':4}]}))
    _,repo,quant=model_catalog.MODELS['deep'];folder=model_catalog.folder(d,'deep')
    make(folder,repo,quant)
    rows=model_status.inventory(p,{})
    assert rows['deep']['state']=='installed' and rows['deep']['auto_eligible']
    assert rows['text']['state']=='missing'
    assert rows['music']['state']=='builtin'
    llm=SimpleNamespace(active_role='deep',proc=SimpleNamespace(poll=lambda:None))
    assert model_status.with_active(rows,llm)['deep']['active']
    assert 'active' not in rows['deep']
    llm.proc=SimpleNamespace(poll=lambda:1)
    assert 'active' not in model_status.with_active(rows,llm)['deep']
    make(folder,'other',quant)
    assert model_status.inventory(p,{})['deep']['state']=='mismatch'
    (Path(folder)/'m.gguf').write_bytes(b'bad')
    assert model_status.inventory(p,{})['deep']['state']=='partial'
print('OK: installed, missing, mismatched, partial, running and stopped model inventory')
