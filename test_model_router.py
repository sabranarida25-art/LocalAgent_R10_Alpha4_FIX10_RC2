"""Offline regression tests: identity, fallback, settings and request parameters."""
import tempfile,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
import agent,model_status,model_catalog,downloader,llm_server,app
with tempfile.TemporaryDirectory() as d:
    p=SimpleNamespace(DATA=d,MODEL_TEXT_DIR=d+'/text',MODEL_VISION_DIR=d+'/vision')
    _,repo,quant=model_catalog.MODELS['deep']
    alt=Path(d)/'models'/'qwen3-32b';alt.mkdir(parents=True)
    (alt/'a.gguf').write_bytes(b'GGUF');(alt/'another.gguf').write_bytes(b'GGUF')
    (alt/'model.json').write_text(json.dumps({'repo':repo,'quant':quant,'files':[{'name':'a.gguf','size':4}]}))
    assert Path(model_status.resolve_role_folder(p,'deep'))==alt
    assert downloader.model_path(str(alt))==str(alt/'a.gguf')
    assert model_status.inventory(p,{})['deep']['auto_eligible']
    l=Mock();l.active_role='text';l.active_context=8192;l.last_finish_reason='stop';l.chat_stream.return_value=iter(['ok'])
    m=Mock();m.search.return_value=[]
    a=agent.Agent(l,Mock(),m,{'system':'test','model_switch_mode':'auto','work_mode':'Обычный режим'},log=Mock(),status=Mock())
    with patch('model_status.specialist_status',side_effect=lambda _,role:(role=='deep','fixture',role=='deep')):
        assert ''.join(a.answer([],'Напиши код Python',use_web=False))=='ok'
    assert l.ensure_role.call_args.args[0]=='text'
    (alt/'model.json').unlink();assert not model_status.specialist_status(p,'deep')[0]
    assert (alt/'another.gguf').exists()
s={'thinking':False,'max_new':2048,'temperature':0.7};l=llm_server.LLM(s)
for stream in (True,False):
    assert l._body([],None,None,stream,None)['thinking_budget_tokens']==0
    assert 'thinking_budget_tokens' not in l._body([],None,None,stream,True)
# Invoke actual UI callback with a fake widget container: mode must not overwrite manual selection.
obj=SimpleNamespace(busy=False,S={'model_switch_mode':'deep'},mode_choice=Mock(),var_web=Mock(),var_verify=Mock())
obj.mode_choice.get.return_value='Глубокий анализ'
with patch('paths.save_settings'):
    app.App.apply_work_mode(obj)
assert obj.S['model_switch_mode']=='deep' and obj.S['thinking']
print('OK: alternate verified folder, exact manifest file, reject unknown GGUF, one main text model, reasoning request, manual model preserved')
