"""Exercise the local HTTP bridge and every action dispatcher without physical hardware."""
import json, queue, urllib.request, urllib.error, threading, re
from pathlib import Path
from web_ui import WebUI, ACTIONS
from build_info import BUILD_ID
import model_catalog
import microphone
microphone.devices=lambda: [{"id":1,"name":"Test mic"}]

class Value:
    def __init__(self,value=None): self.value=value
    def set(self,v): self.value=v
    def get(self): return self.value
class Input:
    def __init__(self):self.value=''
    def delete(self,*a):self.value=''
    def insert(self,*a):self.value=a[-1]
class App:
    def __init__(self):
        self.q=queue.Queue();self.ready=True;self.busy=False;self.recorder=None;self.calls=[];self.inp=Input()
        for k in ('var_model_mode','model_choice','var_web','var_verify','search_choice','mode_choice'):setattr(self,k,Value())
        self.sensor_retry=threading.Event();self.mic_devices=[];self.mic_device=None;self.mic_error=""
    def __getattr__(self,k):
        if k.startswith('_'):raise AttributeError(k)
        return lambda *args:self.calls.append((k,args))

a=App(); w=WebUI(a)
try:
    with urllib.request.urlopen(w.url,timeout=5) as r:
        html=r.read().decode(); assert 'Микрофон' in html and 'Сохранить чат' in html and 'Math.random()' not in html and BUILD_ID in html
    w.state={'ready':True,'build':BUILD_ID,'cards':{'speed':'21.3 ток/с'}}
    w.append('Ответ','bot')
    with urllib.request.urlopen(w.url+'state',timeout=5) as r:
        s=json.load(r); assert s['cards']['speed']=='21.3 ток/с' and s['messages'][0]['text']=='Ответ'
    values={'send':'Привет','model':'vision','web':False,'verify':True,'search':'bing','mode':'Глубокий анализ'}
    for name in sorted(ACTIONS):
        value=values.get(name)
        data=json.dumps({'action':name,'value':value}).encode(); req=urllib.request.Request(w.url+'action',data=data,headers={'Content-Type':'application/json','Origin':w.origin})
        with urllib.request.urlopen(req,timeout=5) as r: assert r.status==202
        assert a.q.get(timeout=2)==('web_action',{'action':name,'value':value})
        w.action({'action':name,'value':value})
    assert a.inp.value=='Привет';assert a.var_model_mode.get()=='vision';assert a.model_choice.get()==model_catalog.LABELS['vision']; assert a.var_web.get() is False; assert a.var_verify.get() is True;assert a.search_choice.get()=='bing';assert a.mode_choice.get()=='Глубокий анализ';assert a.sensor_retry.is_set();assert not w.messages
    expected={'send','stop','new_chat','on_select_model_mode','change_search','apply_work_mode','toggle_mic','on_close','add_files','save_chat','transcribe_audio','open_music_folder','show_memory','open_settings','change_folders','job_login','job_diag','job_update_models','job_verify_memory','job_cleanup','show_models'}
    assert expected <= {k for k,_ in a.calls},expected-{k for k,_ in a.calls}
    a.busy=True;before=len(a.calls);w.action({'action':'send','value':'reject'});assert len(a.calls)==before+1 and a.calls[-1][0]=='set_status' and a.inp.value=='Привет'
    a.busy=False; w.action({'action':'desktop_send','value':'Открой программу Paint'}); assert a.desktop_next is True and a.inp.value=='Открой программу Paint'
    for body,origin,status in [(b'{}','https://example.com',403),(b'{"action":"unknown"}',w.origin,400)]:
        req=urllib.request.Request(w.url+'action',data=body,headers={'Content-Type':'application/json','Origin':origin})
        try:urllib.request.urlopen(req,timeout=5);raise AssertionError('invalid request accepted')
        except urllib.error.HTTPError as e:assert e.code==status
    assert all(x not in html for x in ('Проанализируй код проекта','Составь план задач на день','Найди ошибку в логах'))
    assert all(x in html for x in ('Перевод на немецкий','Поиск в интернете','Анализ документа','data-quick-web','data-quick-file','input.setSelectionRange'))
    assert len(re.findall(r'data-prompt="[^"]+"',html)) == 3
    markup_actions=set(re.findall(r'data-action="([a-z_]+)"',html))
    assert markup_actions <= ACTIONS
    ids=re.findall(r'\bid="([^"]+)"',html); assert len(ids)==len(set(ids))
    assert 'sensor_engine' not in Path('telemetry.py').read_text() and 'amd_sensors' in Path('telemetry.py').read_text()
    print(f'OK: live local HTTP, {len(ACTIONS)} action routes and mock dispatch, busy guard, invalid action/origin rejection, unique HTML IDs, direct sensor source')
finally:w.close()
