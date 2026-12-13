"""Local integration tests with mock inference, screen and Chrome. No real capture/network."""
import base64, io, json, queue, tempfile, time, urllib.request, urllib.error
from types import SimpleNamespace
from unittest.mock import patch, Mock
from pathlib import Path
from PIL import Image
from multiagent import Manager, normalize, desktop_data_url
from web_ui import WebUI, AGENT_ACTIONS

cfg=normalize({'name':'a','task':'b','screen':True,'web':True,'verify':True,'all_screens':True})
assert cfg['model']=='auto' and cfg['all_screens'] and not cfg['verify'] and cfg['web']
for invalid in [{'name':'','task':'x'},{'name':'x','task':'y','count':101},{'name':'x','task':'y','interval':1}]:
    try:normalize(invalid);raise AssertionError('invalid settings accepted')
    except ValueError:pass
print('OK: arbitrary instructions, validation and screen plus web, external verification blocked')

with patch('PIL.ImageGrab.grab',return_value=Image.new('RGB',(320,200),'red')) as capture:
    data=desktop_data_url(True);capture.assert_called_once_with(all_screens=True)
    assert Image.open(io.BytesIO(base64.b64decode(data.split(',',1)[1]))).size==(320,200)
print('OK: in-memory screenshot encoding, selected monitors')

with tempfile.TemporaryDirectory() as tmp:
    a=SimpleNamespace(ready=True,busy=False,recorder=None,stop_flag=False,begin_job=Mock(),set_status=Mock(),q=queue.Queue(),
                      S={'system':'test','memory_max_gb':1},llm=Mock(),_update_active_badge=Mock())
    m=Manager(a,tmp)
    m.command('agent_save',{'name':'Рабочий стол','task':'анализ','screen':True,'model':'vision','count':2});i=m.snapshot()[0]['id']
    m.command('agent_start',i);assert m.snapshot()[0]['left']==2
    a.busy=True;m.tick();assert m.active is None;a.busy=False
    with patch('multiagent.threading.Thread') as thread:m.tick();assert m.active==i and thread.called
    assert m.snapshot()[0]['active'] and m.snapshot()[0]['left']==1
    p=m.get(i)
    a.llm.chat_stream.return_value=iter(['Снимок ','проанализирован'])
    with patch.object(m,'_wait_screen',return_value=True),patch('multiagent.desktop_data_url',return_value=data),patch.object(m,'_browser',side_effect=AssertionError('screen must never use Chrome')):
        m.run(p)
    a.llm.ensure_role.assert_called_once();assert a.llm.ensure_role.call_args.args[0]=='vision'
    messages=a.llm.chat_stream.call_args.args[0];assert messages[-1]['content'][1]['image_url']['url']==data
    row=m.get(i);assert row['left']==1 and row['result']=='Снимок проанализирован' and row['history'][-1]['role']=='assistant'
    assert m.active is None and a.q.get()==('done',None)
    assert 'data:image' not in m.path.read_text(encoding='utf8')
    restored=Manager(a,tmp);assert restored.get(i)['left']==0 and restored.get(i)['history'][-1]['content']=='Снимок проанализирован'
    m.command('agent_stop',i);assert m.get(i)['left']==0
    m.command('agent_save',{'id':i,'name':'Новая задача','task':'произвольная','model':'fast','web':True});assert not m.get(i)['history'] and not m.get(i)['result']
    m.command('agent_send',{'id':i,'text':'Уточнение'});assert m.get(i)['question']=='Уточнение' and m.get(i)['left']==1
    with patch('multiagent.threading.Thread'):m.tick()
    m.command('agent_stop',i);assert a.stop_flag and m.get(i)['left']==0
print('OK: actual worker with mocked VL, screen never uses browser, queue, repeat, history, stop, reset on restart and privacy when changing modes')

with tempfile.TemporaryDirectory() as tmp:
    app=SimpleNamespace(q=queue.Queue())
    w=WebUI(app,agent_root=tmp)
    try:
        def post(action,value,origin=None):
            body=json.dumps({'action':action,'value':value}).encode()
            req=urllib.request.Request(w.url+'action',data=body,headers={'Content-Type':'application/json','Origin':origin or w.origin})
            with urllib.request.urlopen(req,timeout=5) as r:assert r.status==202
            kind,obj=app.q.get(timeout=2);assert kind=='web_action';w.action(obj)
        post('agent_save',{'name':'Тест','task':'Новая задача','web':False});i=w.agents.snapshot()[0]['id']
        post('agent_start',i);assert w.agents.get(i)['left']==1
        post('agent_stop',i);assert not w.agents.get(i)['left']
        post('agent_send',{'id':i,'text':'Диалог'});assert w.agents.get(i)['question']=='Диалог'
        post('agent_stop',i)
        with patch.object(w,'launch_agent',return_value='Открыто') as launch:post('agent_open',i);launch.assert_called_once_with(i)
        post('agent_chrome',i);assert w.agent_notice.startswith('Ошибка:')
        post('agent_delete',i);assert not w.agents.snapshot()
        try:post('agent_save',{},origin='https://example.com');raise AssertionError('foreign origin accepted')
        except urllib.error.HTTPError as e:assert e.code==403
    finally:w.close()
print(f'OK: live HTTP and dispatch for {len(AGENT_ACTIONS)} agent commands; foreign origin denied')
