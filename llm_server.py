"""Запуск llama-server (llama.cpp) как локального процесса, переключение между Qwen4 35B и Qwen VL (--mmproj)."""
import os, re, json, time, socket, threading, subprocess, urllib.request, urllib.error
import downloader, paths
import model_catalog, model_status
import llm_optimizer as opt
import multi_engine, tune_pro, strata_adapter
from pathlib import Path


def parse_counters(text):
    names = {"prompt_tokens_total", "prompt_seconds_total", "tokens_predicted_total", "tokens_predicted_seconds_total"}
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r"llamacpp:([a-z_]+)\s+([0-9.eE+\-]+)(?:\s+\d+)?", line.strip())
        if m and m[1] in names:
            try: out[m[1]] = float(m[2])
            except ValueError: pass
    return out


class LLMError(Exception):
    pass


class ThinkFilter:
    """Вырезает блоки <think>...</think> из потока."""
    def __init__(self):
        self.buf = ""
        self.inside = False

    def feed(self, s):
        self.buf += s
        out = ""
        while True:
            if self.inside:
                i = self.buf.find("</think>")
                if i < 0:
                    self.buf = self.buf[-7:]
                    return out
                self.buf = self.buf[i + 8:]
                self.inside = False
            else:
                i = self.buf.find("<think>")
                if i >= 0:
                    out += self.buf[:i]
                    self.buf = self.buf[i + 7:]
                    self.inside = True
                    continue
                keep = 0
                for k in range(1, 7):
                    if self.buf.endswith("<think>"[:k]):
                        keep = k
                out += self.buf[:len(self.buf) - keep]
                self.buf = self.buf[len(self.buf) - keep:]
                return out

    def flush(self):
        out = "" if self.inside else self.buf
        self.buf = ""
        return out


def strip_think(s):
    return re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LLM:
    def __init__(self, S, log=print, base_url=None):
        self.S, self.log, self.base = S, log, base_url
        self.proc = None
        self.n_cpu_moe = None
        self.active_role = None   # "text" (Qwen4 35B) | "vision" (Qwen VL)
        self._lock = threading.Lock()
        self.last_speed = None
        self.metrics = {}
        self._good_profile = None
        self.optimization = {}
        self.tune_progress = {}
        self.control=tune_pro.Control()
        self.tune_start=None
        self.vram={}
        self.server_model_id='localagent-qwen'
        self.engine_report = []
        self.engine_exe = None
        self.engine_kind = "llama-vulkan"
        self._engine_job = None
        self._strata_key=None

    def _api_request(self,path,**kwargs):
        request=urllib.request.Request(self.base+path,**kwargs)
        if self.engine_kind.startswith('strata') and self._strata_key:
            request.add_header('Authorization','Bearer '+self._strata_key)
        return request

    def healthy(self):
        if not self.base:
            return False
        try:
            with urllib.request.urlopen(self._api_request('/v1/models' if self.engine_kind.startswith(('strata','colibri')) else '/health'), timeout=3) as r:
                return r.status == 200
        except Exception:
            return False

    def ensure_role(self, role, status=lambda s: None):
        """Гарантирует, что запущена нужная модель ('text' или 'vision'). При смене роли перезапускает сервер."""
        with self._lock:
            if self.active_role == role and self.healthy():
                return
            self.start(role=role, status=status)

    def start(self, role="text", status=lambda s: None):
        if role in ("fast", "code"): role = "text"
        if self.base and self.healthy() and self.active_role == role:
            return
        self.stop()
        backend = downloader.resolve_backend(self.S["backend"])
        engine_root = os.path.join(paths.LLAMA_DIR, opt.ENGINE_SUBDIR)
        from engine_bundle import active_server
        exe = active_server() or downloader.find_llama_server(os.path.join(engine_root, backend))
        if not exe:
            raise LLMError("llama-server не установлен")

        if role == "vision":
            folder = paths.MODEL_VISION_DIR
            label = "Qwen VL (зрение)"
            mmproj = downloader.mmproj_path(folder)
        else:
            folder = paths.MODEL_TEXT_DIR
            label = "Qwen4 35B (текст)"
            mmproj = None

        if role in model_catalog.MODELS:
            label, repo, quant = model_catalog.MODELS[role]
            folder = model_status.resolve_role_folder(paths, role)
            mmproj = None
            if not downloader.model_matches(folder, repo, quant):
                if hasattr(self,"confirm_download") and not self.confirm_download(label): raise LLMError("Загрузка отменена")
                status("Загрузка: " + label)
                downloader.ensure_model(folder, repo, quant, progress=getattr(self, "download_progress", None), log=self.log)
        if role=='text' and self.S.get('model_repo') and not downloader.model_matches(folder,self.S['model_repo'],self.S['model_quant']):
            raise LLMError('Основная модель не соответствует выбранному репозиторию/квантованию; перезапустите программу для установки')
        if not downloader.model_ready(folder):
            raise LLMError(f"Модель {label} не найдена в {folder}")

        model = downloader.model_path(folder)
        helptext=opt.help_text(exe)
        profiles=opt.candidates(self.S,helptext,role)
        key=opt.identity(exe,model,self.S) if role=='text' else None
        profile_file=os.path.join(paths.DATA,'llama-optimized-profiles.json')
        cached=opt.load_profile(profile_file,key,profiles,int(self.S.get('ctx',8192)),helptext,self.S)
        if cached:
            reserve=opt.backups(profile_file,key,profiles,int(self.S.get('ctx',8192)),helptext)
            profiles=list(dict.fromkeys([cached]+reserve+profiles))
        if role=='text':
            self.log('MoE Expert Cache: '+('поддерживается установленным движком' if opt.cache_supported(helptext) else 'не поддерживается; обычный GPU-first'))
        last=''; active=None
        self.engine_report=[]
        self.engine_kind='llama-vulkan'
        self.tune_start=started=time.monotonic()
        multi=bool(role=='text' and key and multi_engine.supported_os() and self.S.get('auto_tune',True) and not self.S.get('n_cpu_moe',0))
        choice_file=Path(paths.DATA)/'fix10-engine-choice.json'
        saved=multi_engine.read_choice(choice_file,key) if multi else None
        self.journal=tune_pro.Journal(paths.DATA,key,self.log)
        if cached and not saved:
            self.engine_report.extend(dict(v,profile=n[8:],reused=True) for n,v in self.journal.rows.items()
                                      if n.startswith('profile:') and isinstance(v,dict))
        if saved and (len(saved['profile'])!=2 or saved['profile'][1]!=int(self.S.get('ctx',8192))):
            saved=None
        if saved and saved['engine']=='llama-vulkan' and tuple(saved['profile'])!=cached:
            saved=None
        if saved and saved['engine']=='llama-vulkan':
            self.engine_report=list(saved.get('report',[]))
        if saved and saved['engine']!='llama-vulkan':
            try:
                self._start_candidate(saved['engine'], model, tuple(saved['profile']), key, status, exe)
                self.engine_report=saved.get('report',[])
                self.optimization={'measurement':saved,'profile':saved['profile'][0],'context':saved['profile'][1],'reused':True,'engine':saved['engine']}
                self.tune_progress={'running':False,'phase':'Сохранённый движок','done':1,'total':1}
                status('Готово: '+self.engine_kind)
                return
            except Exception as e:
                self.log('Восстановление Vulkan: '+str(e)[:400]);self.stop();self.engine_kind='llama-vulkan';saved=None
                multi_engine.write_choice(choice_file,key,None)
        def launch(profile):
            nonlocal last,active
            self.stop();active=None
            status(f'Запуск {label}: {profile[0]}…')
            try:
                self._launch(exe,model,profile,mmproj=mmproj,role=role)
                err=self._wait(status,label)
                if err is None:
                    active=profile;return True
            except Exception as e:err=str(e)
            last=str(err);self.stop();self.engine_report.append({'profile':profile[0],'error':last[-1000:]});self.log(f'профиль {profile} не запустился: {last[-600:]}')
            return False
        for profile in profiles:
            if launch(profile):break
        if active is not None and cached and cached!=active:
            saved=None
        if active is None and multi:
            self._compare_engines(exe,model,('auto',int(self.S.get('ctx',8192))),key,choice_file,status,base_failed=True)
            return
        if active is None:raise LLMError(f'Не удалось запустить {label}.\n'+last[-800:])
        original=active
        measurements={}
        calibrate=(role=='text' and key and self.S.get('auto_tune',True) and not self.S.get('n_cpu_moe',0)
                   and cached!=active)
        if calibrate:
            trials=opt.calibration_trials(self.S,helptext,profiles,active)
            if multi:trials=tune_pro.promising(trials,opt.cache_variant,opt.gpu_identity())
            def measure(trial,i,total):

                nonlocal active
                if self.control.cancelled():return
                slot='profile:'+str(trial)
                prior=self.journal.get(slot,'seconds')
                if prior:
                    measurements[trial]=prior
                    self.engine_report.append(dict(prior,profile=trial[0],reused=True))
                    return
                self.tune_progress={'running':True,'sample_at':time.monotonic(),'phase':trial[0],'done':i-1,'total':total,'elapsed':round(time.monotonic()-started),'eta':round((time.monotonic()-started)/(i-1)*(total-i+1)) if i>1 else None}
                status(f'Автонастройка: тест {i}/{total} — {trial[0]}')
                if trial!=active and not launch(trial):return
                if self.control.cancelled():return
                try:
                    measurement=opt.benchmark(self.base)
                    if trial[0].split('+')[0].endswith('_mtp') and measurement.get('draft_n',0)<=0:
                        raise ValueError('MTP не создал черновые токены; не считаем ускорение подтверждённым')
                    measurement=dict(measurement,vram_before=self.vram,argv=getattr(self,'launch_command',[]))
                    measurements[trial]=measurement
                    self.journal.save(slot,measurement)
                    self.engine_report.append({'profile':trial[0],**measurement})
                    self.log('Замер '+str(trial)+': '+str(measurement))
                except Exception as e:
                    self.engine_report.append({'profile':trial[0],'error':str(e)[:400]})
                    self.log('Замер недоступен: '+str(e)[:200])
                    self.stop();active=None
            for i,trial in enumerate(trials,1):measure(trial,i,len(trials))
            # Refine the fastest measured cache profile, not the biggest allocation.
            caches=[p for p in measurements if opt.cache_variant(p[0])]
            if caches and 'radeon vii' not in opt.gpu_identity().lower():
                best=min(caches,key=lambda p:measurements[p]['seconds'])
                mib,_,_=opt.cache_variant(best[0]);ctx=best[1]
                refine=[(f'cache{mib}_25',ctx)]
                if self.S.get('moe_mtp',True) and opt.mtp_supported(helptext):refine.append((f'cache{mib}_0_mtp',ctx))
                for i,trial in enumerate(refine,1):measure(trial,i,len(refine))
            if measurements and multi and not self.control.stopped:
                mode,ctx=min(measurements,key=lambda p:measurements[p]['seconds'])
                extra=tune_pro.variants(mode,helptext)
                for i,name in enumerate(extra,1):
                    measure((name,ctx),i,len(extra))
            ranked=sorted(measurements,key=lambda p:measurements[p]['seconds'])
            for winner in list(dict.fromkeys(ranked+[original]+profiles)):
                if active==winner or launch(winner):
                    if winner in measurements and not self.control.cancelled():
                        try:opt.save_profile(profile_file,key,winner,measurements)
                        except OSError as e:self.log('Сохранение профиля: '+str(e)[:160])
                    break
            if active is None:raise LLMError('После калибровки не удалось восстановить модель: '+last[-600:])
        self.tune_progress={'running':False,'phase':'Готово','elapsed':round(time.monotonic()-started)}
        self.n_cpu_moe=active[0];self.active_role=role;self.active_context=active[1]
        self.engine_exe=exe
        if role=='text':
            self._good_profile=active
            self.optimization={'profile':active[0],'context':active[1],'cache_supported':opt.cache_supported(helptext),
                               'measured':active in measurements,'reused':bool(cached==active),
                               'measurement':measurements.get(active,{})}
        if multi and not saved and not self.control.stopped:
            self._compare_engines(exe,model,active,key,choice_file,status)
        elif saved and saved['engine']=='llama-vulkan' and tuple(saved['profile'])==active:
            self.optimization.update(engine='llama-vulkan',measurement=saved,reused=True)
        self.log(f'Движок готов [{role}]: {self.engine_kind} {self.n_cpu_moe}')
        status(f'Готово: {label}, {self.engine_kind}, профиль {self.n_cpu_moe}')

    def _start_candidate(self, kind, model, profile, key, status, primary):
        self.stop()
        self.engine_kind=kind
        def transfer(message):
            self.tune_progress={**self.tune_progress,'running':True,'phase':message}
            status(message)
        entry=primary if kind=='llama-vulkan' else multi_engine.acquire(paths.LLAMA_DIR,kind,transfer,self.log,self.control.cancelled)
        self.engine_exe=entry
        if kind.startswith(('colibri','strata')):
            port=_free_port(); self.base=f'http://127.0.0.1:{port}'
            if kind.startswith('strata'):
                cmd,env=strata_adapter.command(entry,kind,model,profile[1],port,key)
                self._strata_key=env['LOCALAGENT_STRATA_KEY']
            else:cmd,env=multi_engine.colibri_command(entry,kind,model,profile[1],port,key,status)
            self.launch_command=cmd; self.tokenizer_available=False
            with open(paths.SERVER_LOG,'wb') as out:
                self.proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,cwd=str(Path(entry).parent),env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            from winjob import private_job
            self._engine_job=private_job(self.proc)
            if os.name=='nt' and not self._engine_job:
                self.stop();raise LLMError('Не удалось изолировать дочерние процессы '+kind+'')
        else:
            self._launch(entry,model,profile,role='text')
        err=self._wait(status,kind,timeout=900 if kind.startswith('strata') else 120)
        if err:raise LLMError(err)
        self.active_role='text';self.active_context=profile[1];self.n_cpu_moe=profile[0]

    def _compare_engines(self, primary, model, active, key, choice_file, status,base_failed=False):
        hw=opt.gpu_identity(); kinds=multi_engine.candidates(hw,model)
        self.engine_report.extend(multi_engine.skipped_engines(hw))
        if not kinds and base_failed:raise LLMError('Не найден рабочий движок')
        if not kinds:return
        pool=kinds if base_failed else ['llama-vulkan']+kinds
        ctx=active[1]; rows=[]; start=time.monotonic(); total=2*len(pool)+1; done=0
        def stage(name):
            self.tune_progress={'running':True,'sample_at':time.monotonic(),'phase':name,'done':done,'total':total,'elapsed':round(time.monotonic()-start),'eta':round((time.monotonic()-start)/done*(total-done)) if done else None}
            status(name)
        def record(row):
            self.engine_report.append(row)
            try:
                Path(paths.DATA,'fix10-last-tune.json').write_text(json.dumps(self.engine_report,ensure_ascii=False,indent=2),encoding='utf8')
            except OSError:pass
        def sample(kind, profile, phase, length, repeats):
            slot=phase+':'+kind+':'+str(tuple(profile))
            prior=self.journal.get(slot,'e2e_tps')
            if prior:return dict(prior,reused=True)
            if kind!='llama-vulkan' or phase!='screen':
                self._start_candidate(kind,model,tuple(profile),key,status,primary)
            if self.control.cancelled():raise InterruptedError('Остановлено')
            result=multi_engine.benchmark_chat(self,length,repeats,phase)
            if not self.healthy():raise LLMError('Сервер остановился после теста')
            self.journal.save(slot,result)
            return result
        for kind in pool:
            if self.control.cancelled():break
            stage('Сравнение: '+kind)
            profile=active if kind=='llama-vulkan' else (('auto' if kind=='llama-cuda' else 'auto-tier'),ctx)
            try:
                result=sample(kind,profile,'screen',128,1)
                row={'engine':kind,'profile':list(profile),'status':'screen',**result};rows.append(row);record(row)
            except Exception as e:
                record({'engine':kind,'status':'failed','error':str(e)[-1200:]});self.stop()
            done+=1
        finalists=[]
        total=done+len(rows)+1
        for row in sorted(rows,key=lambda r:r['e2e_tps'],reverse=True):
            if self.control.cancelled():break
            kind=row['engine'];stage('Финальный тест: '+kind)
            try:
                result=sample(kind,row['profile'],'final',512,2)
                final={**row,**result,'status':'final'};finalists.append(final);record(final)
            except Exception as e:record({'engine':kind,'status':'failed-final','error':str(e)[-1200:]});self.stop()
            done+=1
        if self.control.cancelled():finalists=[]
        for winner in sorted(finalists,key=lambda r:r['e2e_tps'],reverse=True):
            try:
                if self.control.cancelled():break
                stage('Проверка стабильности: '+winner['engine'])
                self._start_candidate(winner['engine'],model,tuple(winner['profile']),key,status,primary)
                multi_engine.benchmark_chat(self,128,1,'stability')
                if not self.healthy():raise LLMError('Проверка стабильности не пройдена')
                self.optimization={'engine':winner['engine'],'profile':winner['profile'][0],'context':ctx,'measured':True,'measurement':winner}
                if self.control.cancelled():continue
                backups=[r for r in sorted(finalists,key=lambda r:-r['e2e_tps']) if r['engine']!=winner['engine'] and not any(e.get('status')=='failed-restart' and e.get('engine')==r['engine'] for e in self.engine_report)]
                multi_engine.write_choice(choice_file,key,{**winner,'backups':backups,'report':self.engine_report})
                try:multi_engine.cleanup(paths.LLAMA_DIR,winner['engine'],self.log)
                except Exception as exc:self.log('Очистка пропущена: '+str(exc)[:300])
                break
            except Exception as e:record({'engine':winner['engine'],'status':'failed-restart','error':str(e)[-1000:]});self.stop()
        else:
            if base_failed:raise LLMError('Нет стабильного движка. См. диагностику.')
            self._start_candidate('llama-vulkan',model,active,key,status,primary)
            self.optimization={'engine':'llama-vulkan','profile':active[0],'context':ctx}
            # Do not delete candidates or persist a winner if no finalist was verified.
        self.tune_progress={'running':False,'phase':'Готово: '+self.engine_kind,'done':total,'total':total,'elapsed':round(time.monotonic()-start)}

    def _launch(self, exe, model, profile, mmproj=None, role="text"):
        mode, ctx = profile
        mode,_,option=mode.partition('+')
        variant = opt.cache_variant(mode)
        self.vram=tune_pro.video_memory(opt.gpu_identity()) if role=='text' else {}
        if self.vram:
            self.log('VRAM перед запуском: '+str(self.vram))
            if variant and variant[0]+768>self.vram['free_mib']:
                raise LLMError(f"Недостаточно свободной VRAM для {variant[0]} МиБ с резервом 768 МиБ")
        # Target hardware: Radeon VII 16 GiB. Cache alone cannot consume all VRAM.
        if variant and variant[0] >= 16384 and ('radeon vii' in opt.gpu_identity().lower() or not opt.gpu_identity()):
            raise LLMError("Expert Cache 16384 МиБ пропущен: на Radeon VII 16 ГиБ нужна память для остальных тензоров и вычислений")
        threads = int(self.S.get("threads", 12))
        self.active_context=ctx
        self.tokenizer_available=True
        port = _free_port()
        self.base = f"http://127.0.0.1:{port}"
        cmd = [exe, "-m", model, "--host", "127.0.0.1", "--port", str(port), "--jinja", "--metrics", "-c", str(ctx), "-np", "1"]
        if mmproj:
            cmd += ["--mmproj", mmproj]
        cmd += opt.engine_args(self.S,opt.help_text(exe),mode,ctx,role)
        cmd=tune_pro.apply(cmd,option)
        self.launch_command=list(cmd)
        self.log("Запуск: " + subprocess.list2cmdline(cmd))
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(paths.SERVER_LOG, "wb") as out:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                         creationflags=flags, cwd=os.path.dirname(exe),
                                         env={k:v for k,v in os.environ.items() if k != "GGML_VK_FORCE_MAX_ALLOCATION_SIZE"})
        try:
            from winjob import contain
            contain(self.proc)
        except Exception as e:self.log("Windows Job Object: "+str(e)[:160])

    def _wait(self, status, label, timeout=120):
        t0 = time.time()
        while time.time() - t0 < timeout:
            if self.control.stopped and self.engine_kind!='llama-vulkan':return 'Остановлено пользователем'
            if self.proc.poll() is not None and not (self.engine_kind.startswith('strata') and self.proc.returncode==0 and self._engine_job):
                return self._tail() or "llama-server завершился без сообщения"
            try:
                with urllib.request.urlopen(self._api_request('/v1/models' if self.engine_kind.startswith(('strata','colibri')) else '/health'), timeout=3) as r:
                    if r.status == 200:
                        if self.engine_kind.startswith(('strata','colibri')):
                            entries=json.load(r).get('data',[])
                            ids=[row.get('id') for row in entries if isinstance(row,dict) and row.get('id')]
                            if len(ids)!=1:return 'API не подтвердил единственную активную модель'
                            self.server_model_id=ids[0]
                        return None
            except urllib.error.HTTPError:
                pass
            except Exception:
                pass
            status(f"Загрузка {label} в память… {int(time.time() - t0)} с")
            time.sleep(1.0)
        return "таймаут загрузки модели"

    def _tail(self):
        try:
            with open(paths.SERVER_LOG, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 3000))
                return f.read().decode("utf8", "replace")
        except Exception:
            return "llama-server завершился"

    def stop(self):
        self._strata_key=None
        p = self.proc
        if self._engine_job:
            from winjob import close_private_job
            close_private_job(self._engine_job); self._engine_job=None
        self.active_role = None
        self.base = None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(8)
            except Exception:
                p.kill()
                try:p.wait(8)
                except Exception as e:
                    raise LLMError("Предыдущий llama-server не остановился; новый процесс не запускается. Перезапустите Windows.") from e
        self.proc = None

    def _body(self, messages, max_tokens, temperature, stream, thinking):
        S = self.S
        body = {"messages": messages, "stream": stream, "timings_per_token": stream,
                "max_tokens": int(max_tokens or S["max_new"]), "cache_prompt": True,
                "temperature": S["temperature"] if temperature is None else temperature,
                "chat_template_kwargs": {"enable_thinking": bool(S["thinking"] if thinking is None else thinking)}}
        if not body["chat_template_kwargs"]["enable_thinking"]:
            body["thinking_budget_tokens"]=0
        if stream:
            body["stream_options"] = {"include_usage": True}
            body["return_progress"] = True
        return body

    def _request_body(self, body):
        """Use advertised capabilities, not HTTP success as proof of thinking support."""
        if self.engine_kind.startswith('strata'):
            for k in ('return_progress','timings_per_token','cache_prompt','thinking_budget_tokens'):
                body.pop(k,None)
            body['model']=self.server_model_id
            return body
        if self.engine_kind.startswith('colibri'):
            enabled=body.get('chat_template_kwargs',{}).get('enable_thinking',False)
            for k in ('chat_template_kwargs','thinking_budget_tokens','return_progress','timings_per_token','cache_prompt'):
                body.pop(k,None)
            body['model']=self.server_model_id;body['reasoning_effort']='high' if enabled else 'off'
            return body
        if body['chat_template_kwargs']['enable_thinking']:
            return body
        try:
            with urllib.request.urlopen(self.base + '/props', timeout=3) as r:
                props = json.loads(r.read())
            caps = props.get('chat_template_caps') or {}
            if 'none' in (caps.get('reasoning_effort_levels') or []) and 'none' not in (caps.get('reasoning_effort_rejected') or []):
                body['reasoning_effort'] = 'none'
        except Exception:
            pass
        return body

    def _open_chat(self, body):
        """Retry only explicit parameter rejection before a successful HTTP response."""
        optional = ('seed','return_progress', 'stream_options', 'timings_per_token',
                    'thinking_budget_tokens', 'reasoning_effort', 'chat_template_kwargs', 'cache_prompt')
        while True:
            req = self._api_request('/v1/chat/completions',
                data=json.dumps(body).encode(), headers={'Content-Type':'application/json'})
            try:
                return urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as e:
                if e.code not in (400, 422):
                    raise
                with e:
                    detail = e.read(8192).decode('utf8', 'replace')
                # Never remove random parameters for context overflow or unrelated errors.
                key = next((k for k in optional if k in body and k.lower() in detail.lower()), None)
                if key is None or not re.search(r'unsupported|unknown|unrecognized|unexpected|invalid|not allowed|not supported|extra.forbidden', detail, re.I):
                    raise LLMError(f'HTTP {e.code}: {detail[:500]}') from e
                body.pop(key)
                self.metrics.setdefault('dropped_parameters', []).append(key)
                self.log(f'llama-server HTTP {e.code}: удалён несовместимый параметр {key}')

    def _thinking_report(self, enabled, reasoning, visible):
        self.metrics['reasoning_chars'] = len(reasoning)
        self.metrics['visible_chars'] = len(visible)
        self.metrics['thinking_requested'] = enabled
        self.metrics['thinking_observation'] = ('observed' if reasoning else 'not_observed')
        if not enabled and reasoning:
            self.log(f'Обычный режим: обнаружены рассуждения ({len(reasoning)} символов)')
        elif not enabled:
            self.log('Обычный режим: рассуждения в полученном тексте не обнаружены; скрытые токены не исключены')

    def estimate_prompt_tokens(self,messages):
        """Local tokenizer, not another model generation. Leave a template overhead margin."""
        text='\n'.join(str(m.get('content','')) for m in messages)
        if getattr(self,'tokenizer_available',True) is False:return len(text)//2+100
        try:
            req=urllib.request.Request(self.base+'/tokenize',data=json.dumps({'content':text,'add_special':True}).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=2) as r:obj=json.load(r)
            tokens=obj.get('tokens')
            if isinstance(tokens,list):return len(tokens)+48+len(messages)*12
        except Exception:self.tokenizer_available=False
        return len(text)//2+100

    def _record_metrics(self, obj):
        progress = obj.get("prompt_progress") or {}
        if isinstance(progress, dict):
            total, processed, ms = (progress.get(k) for k in ("total", "processed", "time_ms"))
            if isinstance(total, int) and total >= 0: self.metrics["prompt_tokens"] = total
            if isinstance(processed, int) and processed >= 0:
                self.metrics["processed_prompt_tokens"] = processed
                if isinstance(ms, (int,float)) and ms > 0:
                    cache = progress.get("cache", 0)
                    if not isinstance(cache, int): cache = 0
                    self.metrics["prompt_speed"] = max(0, processed-cache)*1000/ms
        timings = obj.get("timings") or {}
        usage = obj.get("usage") or {}
        for src, dst in (("predicted_per_second", "speed"), ("prompt_per_second", "prompt_speed"),
                         ("predicted_n", "tokens"), ("prompt_n", "processed_prompt_tokens")):
            v = timings.get(src)
            if isinstance(v, (int, float)) and v >= 0:
                self.metrics[dst] = v
                self.metrics["_exact_"+dst] = True
        for src, dst in (("completion_tokens", "tokens"), ("prompt_tokens", "prompt_tokens")):
            v = usage.get(src)
            if isinstance(v, int) and v >= 0:
                self.metrics[dst] = v
                self.metrics["_exact_"+dst] = True
        for count, ms, dest in (("predicted_n", "predicted_ms", "speed"), ("prompt_n", "prompt_ms", "prompt_speed")):
            n, t = timings.get(count), timings.get(ms)
            if dest not in self.metrics and isinstance(n, (int, float)) and isinstance(t, (int, float)) and t > 0:
                self.metrics[dest] = n * 1000 / t
        if "speed" in self.metrics:
            self.last_speed = self.metrics["speed"]

    def _read_counters(self):
        if not self.proc or not self.base: return {}
        try:
            with urllib.request.urlopen(self.base + "/metrics", timeout=1.5) as r:
                return parse_counters(r.read().decode("utf8", "replace"))
        except Exception: return {}

    def _poll_counters(self, baseline, target, stop):
        while not stop.wait(0.7):
            self._apply_counters(baseline, self._read_counters(), target)

    @staticmethod
    def _apply_counters(baseline, now, target):
        for count, seconds, dest, speed in (("prompt_tokens_total", "prompt_seconds_total", "processed_prompt_tokens", "prompt_speed"), ("tokens_predicted_total", "tokens_predicted_seconds_total", "tokens", "speed")):
            if count not in baseline or count not in now: continue
            n = now[count] - baseline[count]
            if n <= 0: continue
            target.setdefault(dest, int(n))
            # Update live counter until exact SSE usage/timings supersede it.
            if not target.get("_exact_"+dest): target[dest] = int(n)
            dt = now.get(seconds,0)-baseline.get(seconds,0)
            if dt > 0 and not target.get("_exact_"+speed): target[speed] = n/dt

    def _log_offset(self):
        try: return os.path.getsize(paths.SERVER_LOG) if self.proc else None
        except OSError: return None

    def _log_metrics(self, offset):
        if offset is None: return
        try:
            with open(paths.SERVER_LOG, "rb") as f:
                f.seek(offset)
                text = f.read().decode("utf8", "replace")
            for kind, count, speed in re.findall(r"(prompt eval time|eval time)\s*=.*?/\s*(\d+)\s+(?:tokens|runs).*?,\s*([\d.]+)\s+tokens per second", text):
                if kind == "prompt eval time":
                    self.metrics.setdefault("prompt_speed", float(speed))
                    self.metrics.setdefault("processed_prompt_tokens", int(count))
                else:
                    self.metrics.setdefault("speed", float(speed))
                    self.metrics.setdefault("tokens", int(count))
            if "speed" in self.metrics: self.last_speed = self.metrics["speed"]
        except OSError: pass

    def chat_stream(self, messages, max_tokens=None, temperature=None, stop=None, thinking=None):
        self.metrics = {}
        self.last_finish_reason=None
        baseline = self._read_counters()
        done = threading.Event()
        worker = None
        if baseline:
            worker = threading.Thread(target=self._poll_counters, args=(baseline,self.metrics,done),daemon=True)
            worker.start()
        try:
            yield from self._chat_stream(messages,max_tokens,temperature,stop,thinking)
        finally:
            done.set()
            if worker: worker.join(2)
            self._apply_counters(baseline,self._read_counters(),self.metrics)
            self.last_speed = self.metrics.get("speed")
            self.metrics["finished"] = True

    def _chat_stream(self, messages, max_tokens=None, temperature=None, stop=None, thinking=None):
        body = self._body(messages, max_tokens, temperature, True, thinking)
        enabled = body['chat_template_kwargs']['enable_thinking']
        flt = ThinkFilter()
        started = time.monotonic()
        offset = self._log_offset()
        self.last_speed = None
        raw_content, reasoning, visible = [], [], []
        done = cancelled = False
        with self._open_chat(self._request_body(body)) as r:
            for raw in r:
                if stop and stop():
                    cancelled = True
                    break
                line = raw.decode('utf8', 'replace').strip()
                if not line.startswith('data:'): continue
                data = line[5:].strip()
                if data == '[DONE]':
                    done = True
                    break
                try:
                    obj = json.loads(data)
                except ValueError as e:
                    raise LLMError('Некорректный SSE-пакет') from e
                if obj.get('error'):
                    raise LLMError(str(obj['error']))
                self._record_metrics(obj)
                choices = obj.get('choices') or []
                if not choices: continue
                choice = choices[0]
                delta = choice.get('delta') or {}
                if choice.get('finish_reason'): self.last_finish_reason = choice['finish_reason']
                piece = delta.get('content') or ''
                thought = delta.get('reasoning_content') or ''
                if piece or thought: self.metrics.setdefault('first', time.monotonic()-started)
                if thought:
                    reasoning.append(thought)
                    self.metrics['reasoning_chars'] = self.metrics.get('reasoning_chars', 0) + len(thought)
                if piece:
                    raw_content.append(piece)
                    out = flt.feed(piece)
                    if out:
                        visible.append(out)
                        self.metrics.setdefault('first_visible', time.monotonic()-started)
                        self.metrics['visible_chars'] = self.metrics.get('visible_chars', 0) + len(out)
                        yield out
        self._log_metrics(offset)
        if not done and not cancelled and not self.last_finish_reason:
            self.last_finish_reason = 'interrupted'
            raise LLMError('Поток оборвался без подтверждения завершения; повтор не выполнялся')
        tail = flt.flush()
        if tail and not cancelled:
            visible.append(tail)
            yield tail
        raw_text = ''.join(raw_content)
        inline = re.findall(r'<think>(.*?)(?:</think>|$)', raw_text, re.S)
        self._thinking_report(enabled, ''.join(reasoning)+''.join(inline), ''.join(visible))

    def complete(self, messages, max_tokens=800, temperature=0.1, thinking=False):
        body = self._body(messages, max_tokens, temperature, False, thinking)
        enabled = body['chat_template_kwargs']['enable_thinking']
        self.metrics = {}
        self.last_speed = None
        offset = self._log_offset()
        with self._open_chat(self._request_body(body)) as r:
            obj = json.loads(r.read().decode('utf8'))
        if obj.get('error'): raise LLMError(str(obj['error']))
        self._record_metrics(obj)
        self._log_metrics(offset)
        msg = obj['choices'][0]['message']
        raw = msg.get('content') or ''
        inline = re.findall(r'<think>(.*?)(?:</think>|$)', raw, re.S)
        visible = re.sub(r'<think>.*?(?:</think>|$)', '', raw, flags=re.S).strip()
        self._thinking_report(enabled, (msg.get('reasoning_content') or '')+''.join(inline), visible)
        return visible
