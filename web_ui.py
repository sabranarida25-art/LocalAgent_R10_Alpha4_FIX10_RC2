"""Local-only UI bridge. The existing agent remains responsible for all inference."""
import tune_pro
import json, secrets, threading, webbrowser, sys, os, re, subprocess, base64, time
from pathlib import Path
from speech_output import Speaker
import model_status, paths
from build_info import BUILD_ID, SENSOR_MODE
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ACTIONS = frozenset('send desktop_send stop clear model web verify search mode mic mic_devices mic_select retry_sensors quit files save audio music_folder memory settings folders login diagnostics external tune_pause tune_resume tune_stop updates verify_memory cleanup show_models save_settings speak speak_stop'.split())

AGENT_ACTIONS = frozenset(('agent_save','agent_start','agent_stop','agent_delete','agent_send','agent_open','agent_chrome'))

SETTING_DEFAULTS={'desktop_steps':32,'agent_auto_window':True,'agent_auto_chrome':False,'accept_cookies':False,'max_new':2048,'temperature':0.7,'web_pages':3,'backend':'vulkan','ctx':8192,'n_cpu_moe':0,'threads':12,'model_quant':'UD-Q5_K_XL','moe_cache':True,'moe_cache_max_mib':16384,'moe_mtp':True,'auto_tune':True,'visual_web_research':False}

def validate_settings(v):
    if not isinstance(v,dict) or set(v)!=set(SETTING_DEFAULTS):raise ValueError('Неверные поля настроек')
    for key,lo,hi in [('desktop_steps',8,128),('max_new',128,8192),('web_pages',1,10),('ctx',2048,131072),('n_cpu_moe',0,128),('threads',1,128),('moe_cache_max_mib',512,16384)]:
        if type(v[key]) is not int or not lo<=v[key]<=hi:raise ValueError(key+': неверное значение')
    from llm_optimizer import QUANTS
    if v['model_quant'] not in QUANTS:raise ValueError('Неизвестный квант Qwen4')
    if v['backend'] != 'vulkan':raise ValueError('Неизвестный движок')
    if type(v['temperature']) not in (int,float) or not 0<=v['temperature']<=1.5:raise ValueError('Температура генерации: 0–1,5')
    if any(type(v[k]) is not bool for k in ('agent_auto_window','agent_auto_chrome','accept_cookies','moe_cache','moe_mtp','auto_tune','visual_web_research')):raise ValueError('Неверный переключатель')
    return dict(v)

class WebUI:
    def __init__(self, app, agent_root=None):
        self.speaker=Speaker(); self.app=app; self.token=secrets.token_urlsafe(32); self.state={}; self.messages=[]; self.lock=threading.Lock(); self.window=None; self.agents=None; self.agent_windows={}; self.agent_notice="";self.action_notice="";self.action_seq=0;self.fallback_agents=set()
        if agent_root is not None:
            from multiagent import Manager
            self.agents=Manager(app, agent_root)
        html=(Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/'local-agent-pro.html').read_bytes()
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def reply(self,code,body,kind='application/json; charset=utf-8'):
                self.send_response(code); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(body)
            def result(self,code,obj): self.reply(code,json.dumps(obj,ensure_ascii=False,allow_nan=False).encode())
            def do_GET(self):
                if self.path==f'/{owner.token}/': return self.reply(200,html,'text/html; charset=utf-8')
                if self.path==f'/{owner.token}/mathjax.js':
                    path=Path(getattr(sys,'_MEIPASS',Path(__file__).parent))/'mathjax-tex-svg.js'
                    if path.is_file():return self.reply(200,path.read_bytes(),'application/javascript; charset=utf-8')
                if self.path==f'/{owner.token}/state':
                    with owner.lock: return self.result(200,{**owner.state,'messages':owner.messages})
                m=re.fullmatch(r'/'+re.escape(owner.token)+r'/frame/([a-f0-9]{32})(?:\?v=\d+)?',self.path)
                if m and owner.agents:
                    data=owner.agents.frame(m.group(1))
                    if data:return self.reply(200,base64.b64decode(data.split(',',1)[1]),'image/png')
                self.result(404,{'error':'Not found'})
            def do_POST(self):
                if self.path!=f'/{owner.token}/action' or self.headers.get('Origin')!=owner.origin or self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.result(403,{'error':'Forbidden'})
                try:
                    n=int(self.headers.get('Content-Length','0')); assert 0<n<=200000
                    obj=json.loads(self.rfile.read(n)); assert isinstance(obj,dict) and obj.get('action') in (ACTIONS | AGENT_ACTIONS)
                    owner.app.q.put(('web_action',obj)); self.result(202,{'accepted':True})
                except Exception: self.result(400,{'error':'Invalid request'})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler); self.server.daemon_threads=True
        self.origin=f'http://127.0.0.1:{self.server.server_port}'; self.url=f'{self.origin}/{self.token}/'
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
    def _native_window(self,url,title):
        command=[sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(Path(__file__).with_name('app.py'))]
        env=os.environ.copy()
        if getattr(sys,'frozen',False):env['PYINSTALLER_RESET_ENVIRONMENT']='1'
        return subprocess.Popen(command+['--local-window',url,title],env=env)
    def launch_agent(self,i):
        p=self.agents.get(i)
        existing=self.agent_windows.get(i)
        if existing and existing.poll() is None:return 'Окно агента уже открыто'
        url=self.url+'#agent='+p['id']
        if os.name=='nt':
            try:self.agent_windows[i]=self._native_window(url,'LocalAgent — '+p['name'])
            except OSError:
                if not webbrowser.open_new(url):raise RuntimeError('Не удалось открыть окно агента')
        elif not webbrowser.open_new(url):raise RuntimeError('Не удалось открыть окно агента')
        return 'Открывается окно агента'
    def launch(self):
        if os.name != 'nt':
            if not webbrowser.open(self.url): raise RuntimeError("Не удалось открыть браузер")
            return
        self.window=self._native_window(self.url,"LocalAgent PRO")
    def append(self,text,tag):
        with self.lock:
            if not text.strip() and (not self.messages or self.messages[-1]['tag']!=tag):return
            if self.messages and self.messages[-1]['tag']==tag: self.messages[-1]['text']+=text
            else: self.messages.append({'tag':tag,'text':text})
            if len(self.messages)>500: self.messages=self.messages[-500:]
    def snapshot(self):
        a=self.app
        if self.window is not None and self.window.poll() is not None:
            code=self.window.returncode;self.window=None
            if code==0:
                a.after(0,a.on_close);return
            a.deiconify();a.set_status('WebView2 недоступен. Используется резервное окно.')
            from tkinter import messagebox
            if messagebox.askyesno('WebView2 недоступен','Не удалось открыть встроенное окно. Открыть тот же современный интерфейс в браузере?',parent=a):
                if webbrowser.open(self.url):a.withdraw()
        for i,window in list(self.agent_windows.items()):
            if window.poll() is not None:
                self.agent_windows.pop(i,None)
                if window.returncode and i not in self.fallback_agents:
                    self.fallback_agents.add(i)
                    try:
                        if not webbrowser.open_new(self.url+'#agent='+i):raise RuntimeError('браузер не открыл окно')
                        self.agent_notice='Встроенное окно не запустилось; открыт резервный браузер'
                    except Exception as e:self.agent_notice='Ошибка открытия окна: '+str(e)[:200]
        if self.agents:self.agents.tick()
        now=time.monotonic()
        if now-getattr(self,'_inventory_at',-1e9)>=3:
            self._inventory=model_status.inventory(paths,a.S)
            self._inventory_at=now
        inventory=model_status.with_active(self._inventory,a.llm)
        with self.lock:
            self.state={'build':BUILD_ID,'sensor_mode':SENSOR_MODE,'ready':a.ready,'busy':a.busy,'status':a.status.cget('text'),'sensor':a.sensor_status.cget('text'),'active':a.active_model_lbl.cget('text'),'cards':{k:v.cget('text') for k,v in a.cards.items()},'download':getattr(a,'web_download',{}),'job_events':getattr(a,'job_events',[]),'generation_detail':{k:v for k,v in a.llm.metrics.items() if k in ('visible_chars','reasoning_chars','first_visible') and isinstance(v,(int,float))},'finish_reason':getattr(a.llm,'last_finish_reason',None),'model':a.var_model_mode.get(),'models':__import__('model_catalog').LABELS,'model_inventory':inventory,'model_reason':getattr(a.agent,'last_model_reason',''),'optimization':getattr(a.llm,'optimization',{}),'tune_progress':tune_pro.progress(getattr(a.llm,'tune_progress',{}),getattr(a.llm,'tune_start',None)),'video_memory':getattr(a.llm,'vram',{}),'engine_report':getattr(a.llm,'engine_report',[]),'engine_kind':getattr(a.llm,'engine_kind',''),'tune_state':('stopped' if a.llm.control.stopped else 'paused' if not a.llm.control.resume.is_set() else 'active') if hasattr(a.llm,'control') else '', 'external_diagnostic':getattr(a,'external_diagnostic',''),'local_diagnostic':getattr(a,'local_diagnostic',''),'web':a.var_web.get(),'verify':a.var_verify.get(),'search':a.search_choice.get(),'search_selected':a.S.get('search_selected',[]),'mode':a.mode_choice.get(),'recording':a.recorder is not None,'mic':a.recorder.snapshot() if a.recorder else {},'mic_devices':a.mic_devices,'mic_device':a.mic_device,'mic_error':a.mic_error,'voice':getattr(a,'web_voice',''),'voice_id':getattr(a,'web_voice_id',0),'hardware':a.hardware.cget('text'),'agents':self.agents.snapshot() if self.agents else [],'agent_notice':self.agent_notice,'action_notice':self.action_notice,'action_seq':self.action_seq,'speech_output':self.speaker.snapshot(),'preferences':{k:a.S.get(k,d) for k,d in SETTING_DEFAULTS.items()}}
    def action(self,o):
        self.action_seq+=1
        try:
            self.action_notice='Обработка: '+str(o.get('action',''))
            self._action(o)
            if self.action_notice.startswith('Обработка:'):self.action_notice='Команда обработана: '+str(o.get('action',''))
        except Exception as e:
            self.action_notice='Ошибка: '+str(e)[:400]
            self.app.set_status(self.action_notice)

    def _action(self,o):
        a=self.app; k=o.get('action'); v=o.get('value')
        if k.startswith('tune_'):
            if k=='tune_resume' and a.llm.control.stopped:
                if a.ready and not a.busy and a.recorder is None:a.job_continue()
                return
            a.llm.control.command(k[5:])
            return
        if k=='diagnostics':
            a.job_diag()
            return
        if k=='external':
            a.job_external()
            return
        if k=='speak':
            if v is None:return
            if a.recorder is not None:raise RuntimeError('Остановите запись микрофона перед озвучиванием')
            self.speaker.speak(v);return
        if k=='speak_stop':self.speaker.stop();return
        if k=='mic' and a.recorder is None:self.speaker.stop()
        if k in AGENT_ACTIONS:
            try:
                if not self.agents:raise RuntimeError('Агенты недоступны')
                self.agent_notice=self.launch_agent(v) if k=='agent_open' else self.agents.command(k,v)
                if k in ('agent_start','agent_send') and getattr(self.app,'S',{}).get('agent_auto_window',True):
                    try:self.agent_notice+=' · '+self.launch_agent(v if k=='agent_start' else v['id'])
                    except Exception as e:self.agent_notice+=' · Ошибка открытия окна: '+str(e)[:200]
                self.action_notice=self.agent_notice
            except Exception as e:self.agent_notice='Ошибка: '+str(e)[:300];self.action_notice=self.agent_notice
            return
        idle = a.ready and not a.busy and a.recorder is None
        if k in ('send','desktop_send','clear','model','web','verify','search','mode','files','audio','memory','settings','folders','login','diagnostics','updates','verify_memory','cleanup','show_models') and not idle:
            self.action_notice='Недоступно: выполняется задача или загрузка';a.set_status('Дождитесь завершения текущей задачи или загрузки'); return
        if k=='save_settings':
            if not idle:raise RuntimeError('Сначала завершите текущую задачу')
            settings=validate_settings(v);import paths
            restart=any(a.S.get(key)!=settings[key] for key in ('backend','ctx','n_cpu_moe','threads','model_quant','moe_cache','moe_cache_max_mib','moe_mtp','auto_tune'))
            updated={**a.S,**settings};paths.save_settings_checked(updated);a.S.update(settings);a.browser.accept_cookies=settings["accept_cookies"]
            self.action_notice='Настройки сохранены. Перезапустите LocalAgent для применения настроек движка.' if restart else 'Настройки сохранены';return
        if k in ('send','desktop_send') and isinstance(v,str) and not a.busy and a.ready and a.recorder is None:
            a.desktop_next=(k=='desktop_send'); a.inp.delete('1.0','end'); a.inp.insert('1.0',v); a.send()
        elif k=='stop':
            if a.recorder is not None: a.toggle_mic()
            else: a.stop()
        elif k=='clear' and not a.busy:
            a.new_chat()
            with self.lock: self.messages.clear()
        elif k=='model' and v in __import__('model_catalog').LABELS and not a.busy:
            a.var_model_mode.set(v); a.model_choice.set(__import__('model_catalog').LABELS[v]); a.on_select_model_mode(v,None if v in ('auto','music','musicgen','speech') else v)
        elif k=='web' and not a.busy: a.var_web.set(bool(v))
        elif k=='verify' and not a.busy: a.var_verify.set(bool(v))
        elif k=='search' and not a.busy:
            from browser import SEARCH_ENGINES
            if isinstance(v,dict):
                mode=v.get('mode'); selected=v.get('selected')
                if mode not in ('auto','manual') or not isinstance(selected,list) or any(x not in SEARCH_ENGINES for x in selected) or (mode=='manual' and not selected):raise ValueError('Выберите хотя бы один поисковик')
                a.S['search_selected']=list(SEARCH_ENGINES) if mode=='auto' else list(dict.fromkeys(selected));a.browser.search_selected=a.S['search_selected'];a.search_choice.set(mode);a.change_search();a.set_status('Поиск: '+('все поисковики' if mode=='auto' else ', '.join(a.S['search_selected'])))
            elif v in ('google','bing','duckduckgo','auto'):a.search_choice.set(v);a.change_search()
        elif k=='mode' and not a.busy and v in ('Обычный режим','Быстрый ответ','Глубокий анализ','Проверка источников'): a.mode_choice.set(v); a.apply_work_mode()
        elif k=='mic_devices':
            from microphone import devices
            a.mic_devices=devices()
            self.action_notice='Устройства записи обновлены'
        elif k=='mic_select':
            if a.recorder is not None or a.busy:raise RuntimeError('Сначала завершите запись или задачу')
            if v is not None and (type(v) is not int or v not in [d['id'] for d in a.mic_devices]):raise ValueError('Неизвестный микрофон')
            a.mic_device=v;self.action_notice='Микрофон выбран'
        elif k=='mic':
            if a.recorder is None and not idle:raise RuntimeError('Запись недоступна во время задачи или загрузки')
            a.toggle_mic()
        elif k=='retry_sensors': a.sensor_retry.set()
        elif k=='quit': a.on_close()
        elif k in ('files','save','audio','music_folder','memory','settings','folders','login','diagnostics','updates','verify_memory','cleanup','show_models'):
            methods={'files':'add_files','save':'save_chat','audio':'transcribe_audio','music_folder':'open_music_folder','memory':'show_memory','settings':'open_settings','folders':'change_folders','login':'job_login','diagnostics':'job_diag','updates':'job_update_models','verify_memory':'job_verify_memory','cleanup':'job_cleanup','show_models':'show_models'}
            # Native dialogs use the existing desktop parent. No shell commands from web input.
            fn=getattr(a,methods[k])
            if k in ('files','save','audio','folders','memory','show_models') and hasattr(type(a),'visible_dialog'):
                a.visible_dialog(fn)
            else:fn()
            a.update_idletasks()
    def close(self):
        self.speaker.stop()
        if self.agents:self.agents.close()
        if self.window is not None and self.window.poll() is None:self.window.terminate()
        for window in self.agent_windows.values():
            if window.poll() is None:window.terminate()
        self.server.shutdown(); self.server.server_close()
