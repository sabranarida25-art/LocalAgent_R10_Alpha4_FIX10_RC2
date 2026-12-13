import os, sys
for _n, _m in (("stdin", "r"), ("stdout", "w"), ("stderr", "w")):
    if getattr(sys, _n) is None:
        setattr(sys, _n, open(os.devnull, _m))

import queue, threading, time, traceback
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import paths
from build_info import BUILD_ID
import model_catalog, music_engine, audio_runtime
from paths import log
from ingest import IMAGE_EXT

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    _Base = TkinterDnD.Tk
except Exception:
    _Base, DND_FILES = tk.Tk, None

STATUS_RU = {"verified": "проверено", "unverified": "не проверено", "disputed": "спорно",
             "stale": "устарело", "refuted": "опровергнуто"}

TEXT_MODEL_NEED_BYTES = 44e9    # Qwen4 UD-Q5_K_XL, 43.2 GB
VISION_MODEL_NEED_BYTES = 7e9   # Qwen3-VL-8B Q4_K_M + mmproj (~6.5 ГБ)


def ask_folders(parent, data_dir, text_dir, vision_dir, first):
    """Окно выбора папок для программы, модели Qwen4 и модели Qwen VL."""
    win = tk.Toplevel(parent)
    win.title("Куда установить программу и модели (под 16 ГБ видеокарту)" if first else "Папки установки")
    win.resizable(False, False)
    try:
        win.transient(parent)
    except Exception:
        pass
    win.grab_set()
    v_data = tk.StringVar(value=data_dir)
    v_text = tk.StringVar(value=text_dir)
    v_vis = tk.StringVar(value=vision_dir)
    auto = {"text": first, "vis": first}
    res = {}
    pad = {"padx": 10, "pady": 4}
    head = ("Выберите папки для установки программы, движка llama.cpp (с поддержкой VL) и двух моделей под 16 ГБ VRAM:\n"
            "• Qwen4 35B (~43,2 ГБ) — основной текст, логика и код;\n"
            "• Qwen VL (~6.5 ГБ) — зрение, анализ картинок и скриншотов.\n"
            "Папки можно разместить на разных дисках.") if first else            ("Новые папки применятся после перезапуска. Уже скачанные файлы сами не переносятся: "
            "скопируйте их вручную или программа скачает их заново.")
    ttk.Label(win, text=head, wraplength=600, justify="left").grid(row=0, column=0, columnspan=3, sticky="w", **pad)

    def row(r, title, var, key_name):
        ttk.Label(win, text=title).grid(row=r, column=0, columnspan=3, sticky="w", padx=10, pady=(8, 0))
        ent = ttk.Entry(win, textvariable=var, width=74)
        ent.grid(row=r + 1, column=0, columnspan=2, sticky="we", padx=(10, 4))
        info = ttk.Label(win, text="", foreground="#555555")
        info.grid(row=r + 2, column=0, columnspan=3, sticky="w", padx=10)

        def browse():
            d = filedialog.askdirectory(parent=win, title=title, initialdir=os.path.dirname(var.get()) or None, mustexist=False)
            if d:
                if key_name:
                    auto[key_name] = False
                var.set(os.path.normpath(d))

        ttk.Button(win, text="Обзор…", command=browse).grid(row=r + 1, column=2, padx=(0, 10))
        if key_name:
            ent.bind("<Key>", lambda e: auto.update({key_name: False}))
        return info

    i_data = row(1, "1. Папка программы и движка VL (llama.cpp, память, профиль Chrome, логи):", v_data, None)
    i_text = row(4, "2. Папка модели текста Qwen4 35B (~43,2 ГБ):", v_text, "text")
    i_vis = row(7, "3. Папка модели зрения Qwen VL (~6.5 ГБ):", v_vis, "vis")

    def space(info, path, need):
        try:
            import downloader
            f = downloader.free_bytes(path) if path else 0
            ok = f >= need
            info.config(text=f"Свободно на диске: {f / 1e9:.1f} ГБ" + ("" if ok else f" — мало, нужно около {need / 1e9:.1f} ГБ"),
                        foreground="#555555" if ok else "#b00020")
        except Exception:
            info.config(text="")

    guard = {"on": False}

    def refresh(*_):
        if guard["on"]:
            return
        guard["on"] = True
        try:
            d = paths.normalize_dir(v_data.get(), "LocalAgent")
            if auto["text"] and d:
                v_text.set(os.path.join(d, "models", "qwen4-35b"))
            if auto["vis"] and d:
                v_vis.set(os.path.join(d, "models", "qwen-vl"))
            t = paths.normalize_dir(v_text.get(), "qwen4-35b")
            v = paths.normalize_dir(v_vis.get(), "qwen-vl")
            space(i_data, d, 2e9)
            space(i_text, t, TEXT_MODEL_NEED_BYTES)
            space(i_vis, v, VISION_MODEL_NEED_BYTES)
        finally:
            guard["on"] = False

    v_data.trace_add("write", refresh)
    v_text.trace_add("write", refresh)
    v_vis.trace_add("write", refresh)
    refresh()

    def ok():
        d = paths.normalize_dir(v_data.get(), "LocalAgent")
        t = paths.normalize_dir(v_text.get(), "qwen4-35b")
        v = paths.normalize_dir(v_vis.get(), "qwen-vl")
        if not d or not t or not v:
            messagebox.showerror("Папки", "Укажите все три папки.", parent=win)
            return
        if os.path.normcase(os.path.realpath(t)) == os.path.normcase(os.path.realpath(v)):
            messagebox.showerror("Папки", "Для текста и VL нужны разные папки.", parent=win)
            return
        try:
            for x in (d, t, v):
                os.makedirs(x, exist_ok=True)
                probe = os.path.join(x, ".write_test")
                with open(probe, "w") as f:
                    f.write("ok")
                os.remove(probe)
        except OSError as e:
            messagebox.showerror("Папки", f"В эту папку нельзя писать:\n{e}\nВыберите другую.", parent=win)
            return
        res["v"] = (d, t, v)
        win.destroy()

    bar = ttk.Frame(win)
    bar.grid(row=10, column=0, columnspan=3, sticky="e", padx=10, pady=10)
    ttk.Button(bar, text="Установить сюда" if first else "Сохранить", command=ok).pack(side="right")
    ttk.Button(bar, text="Выход" if first else "Отмена", command=win.destroy).pack(side="right", padx=6)
    win.protocol("WM_DELETE_WINDOW", win.destroy)
    win.update_idletasks()
    try:
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - win.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - win.winfo_height()) // 3)
        win.geometry(f"+{x}+{y}")
    except Exception:
        pass
    win.wait_window()
    return res.get("v")


class App(_Base):
    def __init__(self):
        super().__init__()
        self.title("LocalAgent PRO — " + BUILD_ID)
        self.geometry("1280x900")
        self.minsize(1000, 720)
        self.configure(bg="#0f172a")
        style=ttk.Style(self); style.theme_use("clam")
        style.configure(".", background="#17253b", foreground="#e2e8f0", font=("Segoe UI",10))
        style.configure("TButton", background="#25466d", foreground="#f8fafc", padding=5)
        style.map("TButton", background=[("active", "#376895"), ("disabled", "#334155")])
        style.configure("TLabelframe", background="#17253b", bordercolor="#385578")
        style.configure("TLabelframe.Label", foreground="#67e8f9", background="#17253b")
        style.configure("TProgressbar", background="#22c55e", troughcolor="#24364e")
        style.configure("TCombobox", fieldbackground="#e2e8f0", foreground="#111827")
        style.configure("Accent.TButton", background="#087e72", foreground="#ffffff")
        tk.Label(self,text="LOCAL AGENT  /  PRO",bg="#0f172a",fg="#67e8f9",font=("Segoe UI",20,"bold"),anchor="w").pack(fill="x",padx=14,pady=5)
        self.setup_location()
        self.S = paths.load_settings()
        self.q = queue.Queue()
        self.history, self.pending, self.pending_images = [], [], []
        self.review_history = []
        self.desktop_history = []
        self.busy = False
        self.ready = False
        self.stop_flag = False
        self.job_started = time.monotonic()
        self.job_elapsed = 0.0
        self.monitor_stop = threading.Event()
        self.sensor_retry = threading.Event()

        import memory, llm_server, browser, agent
        self.mem = memory.Memory(paths.DB_PATH, paths.FILES_DIR, self.S["memory_max_gb"], log)
        self.llm = llm_server.LLM(self.S, log)
        self.llm.download_progress = lambda name,d,t: self._special_progress(name,d,t)
        self.llm.confirm_download = lambda label: self.ui(lambda: messagebox.askyesno("Дополнительная модель",f"Скачать {label} в отдельную папку?",parent=self))
        self.browser = browser.Browser(self.ask_human, log, status=self.set_status, search_engine=self.S.get("search_engine", "auto"))
        self.agent = agent.Agent(self.llm, self.browser, self.mem, self.S, log, status=self.set_status)

        # Compact dashboard: actual independent value cards, not one text line.
        panel = tk.Frame(self,bg="#0f172a");panel.pack(side="top",fill="x",padx=12,pady=4)
        self.cards={}
        specs=[('speed','Генерация','#67e8f9'),('prompt_speed','Промпт','#67e8f9'),('tokens','Токены ответа','#a78bfa'),('prompt_tokens','Токены входа','#a78bfa'),('elapsed','Время задачи','#fbbf24'),('first','Первый токен','#fbbf24'),('gpu_temp','GPU температура','#4ade80'),('gpu_load','GPU нагрузка','#4ade80'),('vram','Видеопамять','#a78bfa'),('cpu','CPU нагрузка','#60a5fa'),('ram','Оперативная память','#60a5fa'),('clock','CPU частота','#4ade80')]
        for i,(key,label,color) in enumerate(specs):
            c=tk.Frame(panel,bg="#1e3049",padx=9,pady=5);c.grid(row=i//6,column=i%6,sticky="nsew",padx=3,pady=3);panel.columnconfigure(i%6,weight=1,uniform="metric")
            tk.Label(c,text=label,bg="#1e3049",fg="#b9c9de",font=("Segoe UI",9),anchor="w").pack(fill="x")
            v=tk.Label(c,text="Ожидание",bg="#1e3049",fg=color,font=("Segoe UI",15,"bold"),anchor="w");v.pack(fill="x");self.cards[key]=v
        self.hardware=ttk.Label(panel,text="",wraplength=1050);self.hardware.grid(row=2,column=0,columnspan=6,sticky="ew",padx=4)
        self.sensor_status=ttk.Label(panel,text="Проверка драйвера AMD…");self.sensor_status.grid(row=3,column=0,columnspan=5,sticky="w",padx=4)
        ttk.Button(panel,text="Обновить датчики",command=self.sensor_retry.set).grid(row=3,column=5,sticky="e")
        frame=ttk.Frame(panel);frame.grid(row=4,column=0,columnspan=6,sticky="ew",padx=4,pady=3)
        info=ttk.Label(frame,text="Проверка файлов…");info.pack(fill="x")
        bar=ttk.Progressbar(frame,maximum=100,mode="determinate");bar.pack(fill="x",pady=2)
        self.download_widgets={"main":(info,bar)}
        self.browser.accept_cookies = self.S.get("accept_cookies", False)
        self.browser.search_selected = self.S.get("search_selected", self.browser.search_selected)
        self.search_choice=tk.StringVar(value=self.S.get("search_engine","auto"))
        self.monitor_thread=threading.Thread(target=self.monitor_hardware,daemon=True);self.monitor_thread.start()
        self.after(500,self.refresh_perf)
        self.recorder=None;self.record_path=None;self.mic_device=None;self.mic_devices=[];self.mic_error=""

        # ---- чат
        self.chat = tk.Text(self, wrap="word", state="disabled", font=("Segoe UI", 13), padx=12, pady=10)
        self.chat.configure(bg="#111d30",fg="#e2e8f0",insertbackground="#ffffff",selectbackground="#345e87")
        self.chat.tag_config("user", foreground="#67e8f9", font=("Segoe UI", 13, "bold"))
        self.chat.tag_config("bot", foreground="#e2e8f0")
        self.chat.tag_config("sys", foreground="#a5b4cb")
        sb = ttk.Scrollbar(self, command=self.chat.yview)
        self.chat.config(yscrollcommand=sb.set)

        # ---- нижняя панель
        bottom = ttk.Frame(self)
        bottom.pack(side="bottom", fill="x")
        self.status = ttk.Label(bottom, text="Запуск…", anchor="w")
        self.status.pack(side="bottom", fill="x", padx=6, pady=(0, 3))

        bar = ttk.Frame(bottom)
        bar.pack(side="bottom", fill="x", padx=6, pady=4)
        self.inp = tk.Text(bar, height=5, font=("Segoe UI", 13), wrap="word")
        self.inp.configure(bg="#25364e",fg="#f8fafc",insertbackground="#ffffff")
        self.inp.pack(side="left", fill="x", expand=True)
        self.inp.bind("<Return>", self.on_enter)
        self.inp.bind("<Shift-Return>", lambda e: None)
        bf = ttk.Frame(bar)
        bf.pack(side="left", padx=6)
        self.send_b = ttk.Button(bf, text="Отправить", style="Accent.TButton", command=self.send, state="disabled")
        self.send_b.pack(fill="x")
        self.stop_b = ttk.Button(bf, text="Стоп", command=self.stop, state="disabled")
        self.stop_b.pack(fill="x", pady=2)
        ttk.Button(bf, text="Новый диалог", command=self.new_chat).pack(fill="x")
        self.mic_b=ttk.Button(bf,text="Микрофон",command=self.toggle_mic);self.mic_b.pack(fill="x",pady=2)

        # ---- панель ручного и автоматического переключения моделей на русском
        model_bar = ttk.LabelFrame(bottom, text="Выбор и функция модели (видеокарта 16 ГБ)")
        model_bar.pack(side="bottom", fill="x", padx=6, pady=(4, 2))
        self.var_model_mode = tk.StringVar(value=self.S.get("model_switch_mode", "auto"))

        labels = list(model_catalog.LABELS.values())
        self.model_choice = tk.StringVar(value=model_catalog.LABELS.get(self.var_model_mode.get(), labels[0]))
        cb_model=ttk.Combobox(model_bar,textvariable=self.model_choice,values=labels,state="readonly",width=48)
        cb_model.pack(side="left",padx=6,pady=4)
        def select_model(event=None):
            mode=next(k for k,v in model_catalog.LABELS.items() if v==self.model_choice.get())
            self.on_select_model_mode(mode, None if mode in ("auto","music","musicgen","speech") else mode)
        cb_model.bind("<<ComboboxSelected>>",select_model)
        self.active_model_lbl=ttk.Label(model_bar,text="Активна: загрузка…",foreground="#67e8f9")
        self.active_model_lbl.pack(side="right",padx=8)
        self.mode_choice=tk.StringVar(value=self.S.get("work_mode", "Обычный режим"))
        mode_box=ttk.Combobox(model_bar,textvariable=self.mode_choice,values=("Обычный режим","Быстрый ответ","Глубокий анализ","Проверка источников"),state="readonly",width=23)
        mode_box.pack(side="left",padx=5)
        mode_box.bind("<<ComboboxSelected>>",self.apply_work_mode)

        # ---- панель инструментов
        tools = ttk.Frame(bottom)
        tools.pack(side="bottom", fill="x", padx=6, pady=(4, 0))
        self.var_web = tk.BooleanVar(value=self.S["web_mode"] != "never")
        self.var_verify = tk.BooleanVar(value=bool(self.S["verify"]))
        ttk.Checkbutton(tools, text="Интернет", variable=self.var_web).pack(side="left")
        ttk.Checkbutton(tools, text="Независимые ответы ИИ (только текущий вопрос)", variable=self.var_verify).pack(side="left", padx=(8, 12))
        ttk.Button(tools,text="Файл / Фото",command=self.add_files).pack(side="left",padx=3)
        ttk.Button(tools,text="Сохранить чат",command=self.save_chat).pack(side="left",padx=3)
        menu=tk.Menu(self,tearoff=False);self.config(menu=menu)
        for label,entries in (("Модели",(("Выбор моделей",self.show_models),("Проверить обновления",self.job_update_models))), ("Память",(("Открыть память",self.show_memory),("Проверить память",self.job_verify_memory),("Очистка",self.job_cleanup))), ("Аудио",(("Музыка",self.open_music_folder),("Аудио в текст",self.transcribe_audio))), ("Настройки",(("Папки",self.change_folders),("Настройки",self.open_settings),("Входы в ИИ",self.job_login),("Диагностика",self.job_diag)))):
            sub=tk.Menu(menu,tearoff=False);menu.add_cascade(label=label,menu=sub)
            for title,cmd in entries:sub.add_command(label=title,command=cmd)
        ttk.Label(tools,text="Поиск:").pack(side="left",padx=3)
        cb=ttk.Combobox(tools,textvariable=self.search_choice,values=("auto","manual","google","bing","duckduckgo"),state="readonly",width=12);cb.pack(side="left");cb.bind("<<ComboboxSelected>>",self.change_search)

        sb.pack(side="right", fill="y")
        self.chat.pack(side="left", fill="both", expand=True)
        if DND_FILES:
            try:
                self.drop_target_register(DND_FILES)
                self.dnd_bind("<<Drop>>", lambda e: self.ingest_async(list(self.tk.splitlist(e.data))))
            except Exception:
                pass
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self.poll)
        from web_ui import WebUI
        try:
            self.web_ui=WebUI(self, agent_root=paths.DATA)
            self.web_ui.launch()
            self.withdraw()
        except Exception as e:
            log(f"Web UI: {e}; using native window")
        log("Build: " + BUILD_ID + " | sensors: AMD ADL2 / psutil")
        threading.Thread(target=self.bootstrap, daemon=True).start()

    def _special_progress(self, name, done, total):
        if not hasattr(self,"_special_tracker"):
            self._special_tracker=self._make_stage_progress("Дополнительная модель")
        self._special_tracker(name,done,total)

    def apply_work_mode(self,event=None):
        mode=self.mode_choice.get()
        if self.busy: return
        self.S["work_mode"] = mode
        self.S["thinking"] = mode in ("Глубокий анализ","Проверка источников")
        self.var_web.set(mode != "Быстрый ответ")
        self.var_verify.set(mode == "Проверка источников")
        # Work mode controls reasoning/web, not the user's model selection.
        paths.save_settings(self.S)

    def save_chat(self):
        dest=filedialog.asksaveasfilename(parent=self,defaultextension=".txt",filetypes=[("Текст","*.txt")])
        if dest:
            with open(dest,"w",encoding="utf-8") as f: f.write(self.chat.get("1.0","end"))

    def show_models(self):
        import model_status
        inventory=model_status.with_active(model_status.inventory(paths,self.S),self.llm)
        win=tk.Toplevel(self); win.title("Управление моделями"); win.geometry("850x440")
        items=[("text",paths.MODEL_TEXT_DIR),("vision",paths.MODEL_VISION_DIR)] + [(r,model_catalog.folder(paths.DATA,r)) for r in model_catalog.MODELS]
        for role,folder in items:
            line=ttk.Frame(win); line.pack(fill="x",padx=10,pady=4)
            ttk.Label(line,text=model_catalog.LABELS[role],width=48).pack(side="left")
            ttk.Label(line,text={"installed":"Установлена", "mismatch":"Другая версия", "partial":"Неполные файлы", "missing":"Не скачана", "unknown":"Не проверено"}.get(inventory.get(role,{}).get("state"),"Не проверено")).pack(side="left")
            def activate(r=role):
                self.model_choice.set(model_catalog.LABELS[r]); self.on_select_model_mode(r,r)
            ttk.Button(line,text="Выбрать / загрузить",command=activate).pack(side="right")
        ttk.Label(win,text="Дополнительные модели хранятся отдельно и не заменяют Qwen4 или VL.",wraplength=790).pack(padx=10,pady=8)
        ttk.Label(win,text=os.path.join(paths.DATA,"models","specialized"),wraplength=790).pack(padx=10)

    def transcribe_audio(self):
        if self.busy or not self.ready: return
        src=filedialog.askopenfilename(parent=self,title="Аудио для распознавания",filetypes=[("Аудиофайлы","*.wav *.mp3 *.m4a *.ogg *.flac *.mp4"),("Все файлы","*.*")])
        if not src: return
        if not messagebox.askyesno("Распознавание речи","При первом использовании будут автоматически скачаны Whisper и его библиотеки. Аудио обрабатывается локально. Продолжить?",parent=self): return
        self.begin_job()
        def work():
            try:
                import datetime
                dest=os.path.join(paths.DATA,"transcripts",datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".txt")
                self._update_active_badge("speech")
                audio_runtime.run_audio(paths.DATA,"speech",dest,input_file=src,stop=lambda:self.stop_flag,status=self.set_status)
                with open(dest,encoding="utf-8") as f: content=f.read()
                self.q.put(("text",f"\nРаспознано: {dest}\n{content}\n","bot"))
            except Exception as e:
                log(traceback.format_exc()); self.q.put(("text",f"\nОшибка аудио: {e}\n","sys"))
            finally: self.q.put(("done",None))
        threading.Thread(target=work,daemon=True).start()

    def open_music_folder(self):
        dest=os.path.join(paths.DATA,"music"); os.makedirs(dest,exist_ok=True)
        if os.name=="nt": os.startfile(dest)

    def change_search(self, event=None):
        engine = self.search_choice.get()
        self.browser.search_engine = engine
        self.S["search_engine"] = engine
        paths.save_settings(self.S)

    def toggle_mic(self):
        if self.recorder is not None:
            rec=self.recorder;self.recorder=None;self.mic_b.config(text="Микрофон")
            try:rec.stop()
            except Exception as e:
                self.mic_error=str(e);self.set_status("Микрофон: "+str(e));return
            self.begin_job()
            src=self.record_path
            def work():
                try:
                    dest=src+".txt"
                    audio_runtime.run_audio(paths.DATA,"speech",dest,input_file=src,stop=lambda:self.stop_flag,status=self.set_status)
                    import re
                    with open(dest,encoding="utf-8") as f: content=re.sub(r"(?m)^\[[^\n]*?\]\s*", "",f.read()).strip()
                    if content:self.q.put(("voice_text",content))
                    else:self.q.put(("text","\nРечь не распознана.\n","sys"))
                except Exception as e:
                    self.mic_error=str(e);self.q.put(("text",f"\nОшибка распознавания: {e}\n","sys"))
                finally:
                    for f in (src,src+".txt"):
                        try:os.remove(f)
                        except OSError:pass
                    self.q.put(("done",None))
            threading.Thread(target=work,daemon=True).start();return
        if self.busy or not self.ready:return
        try:
            import tempfile
            from microphone import Recorder
            fd,self.record_path=tempfile.mkstemp(suffix=".wav",prefix="voice-",dir=paths.DATA);os.close(fd)
            rec=Recorder();rec.start(self.record_path,self.mic_device);self.recorder=rec;self.mic_error=""
            self.mic_b.config(text="Стоп записи");self.status.config(text="Запись речи… нажмите Стоп записи")
        except Exception as e:
            self.mic_error=str(e);self.set_status("Микрофон: "+str(e))

    def monitor_hardware(self):
        from telemetry import Monitor
        monitor=Monitor()
        try:
            monitor.start()
            while not self.monitor_stop.is_set():
                if self.sensor_retry.is_set():
                    self.sensor_retry.clear();monitor.close();monitor=Monitor();monitor.start()
                try:
                    self.q.put(("hardware",monitor.sample()))
                    self.q.put(("sensor_status",monitor.diagnostic))
                except Exception as e:self.q.put(("sensor_status",f"Датчики недоступны: {e}"))
                self.monitor_stop.wait(2)
        finally:monitor.close()

    def refresh_perf(self):
        if self.busy or not self.ready:self.job_elapsed=time.monotonic()-self.job_started
        m=self.llm.metrics
        for key,unit,digits in (("speed"," ток/с",1),("prompt_speed"," ток/с",1),("tokens","",0),("prompt_tokens","",0),("first"," с",1)):
            v=m.get(key,m.get("processed_prompt_tokens") if key=="prompt_tokens" else None)
            self.cards[key].config(text=f"{v:.{digits}f}{unit}" if isinstance(v,(int,float)) else ("Ожидание" if self.busy else "Нет замера"))
        sec=int(self.job_elapsed);self.cards["elapsed"].config(text=f"{sec//60:02d}:{sec%60:02d}")
        self.after(500,self.refresh_perf)

    # ------------------------------------------------------------ выбор папок
    def setup_location(self):
        if paths.ENV_HOME:
            return
        self.update_idletasks()
        if paths.needs_location():
            r = ask_folders(self, paths.DATA, paths.MODEL_TEXT_DIR, paths.MODEL_VISION_DIR, True)
            if not r:
                self.destroy()
                raise SystemExit(0)
            paths.save_location(*r)
            paths.apply(*r)
        elif not paths.read_location().get("qwen4_location"):
            # Migration: only choose the new text folder; keep data, VL and existing engines.
            initial = os.path.join(paths.DATA, "models", "qwen4-35b")
            chosen = filedialog.askdirectory(parent=self, title="Папка новой Qwen4 35B (старые веса сохраняются)", initialdir=paths.DATA, mustexist=False)
            if not chosen:
                self.destroy()
                raise SystemExit(0)
            chosen = paths.normalize_dir(chosen, "qwen4-35b")
            # If a folder already contains a different model, use a separate subfolder.
            import downloader
            old = downloader._manifest(chosen) or {}
            if old and old.get("repo") != "unsloth/Qwen4-35B-A3B-GGUF":
                chosen = os.path.join(chosen, "qwen4-35b")
            if os.path.normcase(os.path.abspath(chosen)) == os.path.normcase(os.path.abspath(paths.MODEL_VISION_DIR)):
                chosen = os.path.join(chosen, "qwen4-35b")
            paths.save_location(paths.DATA, chosen, paths.MODEL_VISION_DIR, retired_text_dir=paths.MODEL_TEXT_DIR)
            paths.apply(paths.DATA, chosen, paths.MODEL_VISION_DIR)
        while True:
            try:
                paths.ensure_dirs()
                return
            except OSError as e:
                messagebox.showerror("Папка недоступна", f"Не удаётся использовать папку:\n{paths.DATA}\n\n{e}", parent=self)
                r = ask_folders(self, paths.DATA, paths.MODEL_TEXT_DIR, paths.MODEL_VISION_DIR, True)
                if not r:
                    self.destroy()
                    raise SystemExit(0)
                paths.save_location(*r)
                paths.apply(*r)

    def change_folders(self):
        if self.busy:
            return
        r = ask_folders(self, paths.DATA, paths.MODEL_TEXT_DIR, paths.MODEL_VISION_DIR, False)
        if r and r != (paths.DATA, paths.MODEL_TEXT_DIR, paths.MODEL_VISION_DIR):
            paths.save_location(*r)
            messagebox.showinfo("Папки", f"Сохранено:\n• программа и движок VL: {r[0]}\n• Qwen4 35B: {r[1]}\n• Qwen VL: {r[2]}\n\nПерезапустите программу.")

    # ------------------------------------------------------------ ручное переключение моделей
    def _update_active_badge(self, role):
        label = model_catalog.LABELS.get(role, "не запущена")
        self.q.put(("badge", f"Активна: {label}"))

    def on_select_model_mode(self, mode, target_role):
        if self.busy:
            self.model_choice.set(model_catalog.LABELS.get(self.S.get("model_switch_mode"),model_catalog.LABELS["auto"]))
            return
        self.S["model_switch_mode"] = mode
        self.var_model_mode.set(mode)
        paths.save_settings(self.S)
        if target_role is None:
            self.set_status("Выбран режим: " + model_catalog.LABELS[mode] + "")
            return
        if not self.ready or self.busy:
            return
        self.begin_job()
        name_ru = model_catalog.LABELS[target_role]
        self.put(f"\n[Ручное переключение на {name_ru}…]\n", "sys")

        def work():
            try:
                self.llm.ensure_role(target_role, status=self.set_status)
                self._update_active_badge(target_role)
                self.q.put(("text", f"Готово: активна модель {name_ru}.\n", "sys"))
            except Exception as e:
                log(traceback.format_exc())
                self.q.put(("text", f"[ошибка переключения: {str(e)[:300]}]\n", "sys"))
            self.q.put(("done", None))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ связь потоков и интерфейса
    def ui(self, fn):
        ev, box = threading.Event(), {}
        self.q.put(("call", fn, box, ev))
        ev.wait()
        if "e" in box:
            raise box["e"]
        return box.get("r")

    def set_status(self, text):
        self.q.put(("status", str(text)))

    def put(self, text, tag="bot"):
        if hasattr(self,"web_ui"): self.web_ui.append(text,tag)
        self.chat.config(state="normal")
        self.chat.insert("end", text, tag)
        self.chat.see("end")
        self.chat.config(state="disabled")

    def visible_dialog(self, fn):
        hidden=self.state()=='withdrawn'
        if hidden:
            self.deiconify();self.lift();self.attributes('-topmost',True);self.update_idletasks()
        try:return fn()
        finally:
            if hidden:
                self.attributes('-topmost',False);self.withdraw()

    def ask_human(self, msg):
        def dlg():
            self.bell()
            self.attributes("-topmost", True)
            self.after(600, lambda: self.attributes("-topmost", False))
            return self.visible_dialog(lambda:messagebox.askyesno("Нужна ваша помощь", msg, parent=self))
        return bool(self.ui(dlg))

    # ------------------------------------------------------------ запуск и автоустановка при первом старте
    def _make_stage_progress(self, stage_name, show_in_chrome=True):
        import downloader
        last = [0.0]
        stage_start=time.monotonic()

        def on_upd(done, total, pct, eta_str, speed_mb):
            now = time.monotonic()
            if now - last[0] < 0.25 and not (total and done >= total):
                return
            last[0] = now
            self.q.put(("download", "main", stage_name, done, total, pct, eta_str, speed_mb, int(now-stage_start)))

        tracker = downloader.make_progress_tracker(on_upd)
        return lambda fname, d, t: tracker(d, t)

    def bootstrap(self):
        try:
            import downloader
            S = self.S
            self.mem.sweep_expired()
            # Purge is available only through the explicit cleanup action.
            backend = downloader.resolve_backend(S["backend"])

            from engine_bundle import runtime
            self.set_status("Проверка базового llama.cpp Vulkan…")
            self.llm.stop()
            runtime(paths.LLAMA_DIR, log)
            need_text = not downloader.model_matches(paths.MODEL_TEXT_DIR, S["model_repo"], S["model_quant"])
            need_vis = not downloader.model_ready(paths.MODEL_VISION_DIR)

            if need_text or need_vis:
                size_t = 43.2e9
                size_v = 6.5e9
                try:
                    if need_text:
                        size_t = downloader.model_size(S["model_repo"], S["model_quant"], need_mmproj=False)
                    if need_vis:
                        size_v = downloader.model_size(S["vl_model_repo"], S["vl_model_quant"], need_mmproj=True)
                except Exception as e:
                    log(f"размер моделей не получен: {e}")

                msg = ("Первый запуск — автоматическая загрузка и установка компонентов для локального запуска:\n"
                       + (f"• модель текста {S['model_repo']} [{S['model_quant']}] (~{size_t / 1e9:.1f} ГБ)\n" if need_text else "")
                       + (f"• модель зрения {S['vl_model_repo']} [{S['vl_model_quant']}] + mmproj (~{size_v / 1e9:.1f} ГБ)\n" if need_vis else "")
                       + f"\nПапка программы: {paths.DATA}\nПапка 35B: {paths.MODEL_TEXT_DIR}\nПапка VL: {paths.MODEL_VISION_DIR}\n"
                       + "\nПрогресс в процентах и оставшееся время будут показаны в главном окне. Продолжить?")
                if not self.ui(lambda: messagebox.askyesno("Установка движка VL и моделей", msg, parent=self)):
                    self.set_status("Установка отменена — перезапустите программу")
                    return

                # Открываем HUD в Chrome, чтобы пользователь видел проценты и оставшееся время

                if need_text:
                    downloader.ensure_model(
                        paths.MODEL_TEXT_DIR, S["model_repo"], S["model_quant"], need_mmproj=False,
                        progress=self._make_stage_progress("Загрузка Qwen4 35B (текст)", show_in_chrome=False),
                        log=log,
                    )
                if need_vis:
                    downloader.ensure_model(
                        paths.MODEL_VISION_DIR, S["vl_model_repo"], S["vl_model_quant"], need_mmproj=True,
                        progress=self._make_stage_progress("Загрузка Qwen VL (зрение)", show_in_chrome=False),
                        log=log,
                    )
                self.browser.clear_hud()

            # Автопроверка новых версий моделей; отдельные старые файлы сохраняются
            if S.get("auto_update_days", 0) > 0 and downloader.should_check_updates(S.get("last_update_check", 0), days=S["auto_update_days"]):
                self._check_and_apply_model_updates(show_in_chrome=False)

            import model_status
            selected=S.get('model_switch_mode','auto')
            start_role=selected if selected in ('text','vision') else 'text'
            if selected in model_catalog.MODELS and model_status.specialist_status(paths,selected)[0]:
                start_role=selected
            self.llm.start(role=start_role,status=self.set_status)
            self.agent.last_model_reason=('Авто' if selected=='auto' else 'Старт')+': '+model_catalog.LABELS[start_role]+'; фактически запущена; профиль '+str(self.llm.n_cpu_moe)
            # Keep retired weights and their recorded location intact.
            self._update_active_badge(start_role)
            self.q.put(("ready", f"готово ({self.llm.engine_kind}, профиль запуска: {self.llm.n_cpu_moe}, контекст профиля {self.llm.active_context})"))
        except Exception as e:
            self.browser.clear_hud()
            log(traceback.format_exc())
            self.q.put(("err", f"{type(e).__name__}: {str(e)[:900]}\n\nПодробности: {paths.LOG}"))

    def _check_and_apply_model_updates(self, show_in_chrome=True):
        import downloader
        S = self.S
        updated_any = False
        try:
            self.set_status("Проверка обновлений моделей (раз в 3 дня)…")
            # Update text only. Existing VL and engines remain untouched.
            updated_any = downloader.update_model_if_newer(paths.MODEL_TEXT_DIR, S["model_repo"], S["model_quant"], progress=self._make_stage_progress("Обновление Qwen4", show_in_chrome), log=log)
            S["last_update_check"] = time.time()
            paths.save_settings(S)
        except Exception as e:
            log(f"ошибка автопроверки обновлений моделей: {e}")
            self.q.put(("text", f"\nОшибка обновления: {e}\n", "sys"))
        finally:
            if show_in_chrome:
                self.browser.clear_hud()
        return updated_any

    def job_update_models(self):
        def fn():
            cur_role = self.llm.active_role or "text"
            self.llm.stop()
            upd = self._check_and_apply_model_updates(show_in_chrome=False)
            self.llm.start(role=cur_role, status=self.set_status)
            self._update_active_badge(cur_role)
            return "Модели обновлены; отдельные старые файлы сохранены.\n" if upd else "Обновление текста не выполнено или не требуется. VL сохранена.\n"
        self.run_job("Проверка обновлений моделей (Qwen4 35B и Qwen VL)", fn)

    # ------------------------------------------------------------ чат
    def on_enter(self, e):
        if not (e.state & 1):
            self.send()
            return "break"

    def send(self):
        text = self.inp.get("1.0", "end").strip()
        if not text or self.busy or not self.ready or self.recorder is not None:
            return
        self.inp.delete("1.0", "end")
        self.desktop_job = bool(getattr(self,"desktop_next",False))
        self.desktop_next = False
        self.begin_job()
        self.put("\nВы: " + text + "\n", "user")
        self.put("Агент: ", "sys")
        threading.Thread(target=self.run_chat, args=(text,), daemon=True).start()

    def begin_job(self):
        self._special_tracker=self._make_stage_progress("Дополнительная модель")
        self.busy, self.stop_flag = True, False
        self.job_started = time.monotonic()
        self.job_elapsed = 0.0
        self.job_events=[]
        self.agent.last_model_reason=""
        self.llm.metrics = {}
        self.send_b.config(state="disabled")
        self.stop_b.config(state="normal")

    def run_chat(self, text):
        try:
            att, self.pending = self.pending, []
            imgs, self.pending_images = self.pending_images, []
            answer, n, t0 = "", 0, time.time()
            self.llm.last_speed = None

            def on_switched(new_role):
                self._update_active_badge(new_role)
                lbl = model_catalog.LABELS.get(new_role,new_role)
                self.q.put(("text", f"[Автопереключение на {lbl}]\n", "sys"))

            import agent
            from desktop_control import direct_action, is_desktop_request, run as run_desktop
            direct = direct_action(text)
            if getattr(self,"desktop_job",False) or (not att and not imgs and is_desktop_request(text)):
                if att or imgs:
                    raise RuntimeError("Перед управлением Windows отправьте приложенные файлы отдельным запросом.")
                if not self.ask_human("Разрешить управление Windows для этой задачи?\n"+text[:500]+"\nСнимки остаются локально. Действия в интерфейсе подтверждаются отдельно."):
                    raise InterruptedError("Управление не разрешено")
                from multiagent import desktop_data_url
                if not direct:
                    self.llm.ensure_role('vision',status=self.set_status);on_switched('vision')
                    for i in range(5,0,-1):
                        if self.stop_flag:raise InterruptedError('Остановлено')
                        self.set_status(f'Захват экрана через {i} сек.');time.sleep(1)
                pieces=[]
                def report(piece):
                    pieces.append(piece);self.q.put(('text',piece))
                ok=run_desktop(self.llm,text,desktop_data_url,lambda:self.stop_flag,self.ask_human,report,context=self.desktop_history,max_steps=int(self.S.get('desktop_steps',32)),progress=lambda msg:self.set_status(msg))
                report('\nКоманда запуска передана Windows; загрузка приложения или сайта отдельно не подтверждена.\n' if ok and direct else '\nЗадача завершена по отчёту исполнителя.\n' if ok else '\nЗадача не подтверждена или остановлена.\n')
                self.desktop_history=(self.desktop_history+[{'role':'user','content':text},{'role':'assistant','content':''.join(pieces)[-4000:]}])[-8:]
                self.review_history.clear()
                self.q.put(('done',None))
                return
            role = agent.choose_role(self.S.get("model_switch_mode","auto"), text, att, imgs)
            if role in ("music", "musicgen", "speech"):
                if role == "speech":
                    self.q.put(("text", "Выберите аудиофайл кнопкой «Аудио → текст».\n", "sys")); self.q.put(("done",None)); return
                import datetime
                dest=os.path.join(paths.DATA,"music",datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")+".wav")
                self._update_active_badge(role)
                if role == "musicgen":
                    if not self.S.get("musicgen_license_confirmed") and not self.ui(lambda: messagebox.askyesno("MusicGen", "Модель MusicGen предназначена для некоммерческого использования. При первом запуске будут скачаны Python, библиотеки и веса. Продолжить?",parent=self)):
                        self.q.put(("done",None)); return
                    self.S["musicgen_license_confirmed"]=True
                    paths.save_settings(self.S)
                    import re
                    m=re.search(r"(\d+)\s*(?:секунд|сек\b|seconds)",text.casefold())
                    seconds=int(m.group(1)) if m else 8
                    self.llm.ensure_role("text", status=self.set_status)
                    prompt=self.llm.complete([{"role":"system","content":"Translate the user's music description into a concise English instrumental music prompt. Return only the description, no instructions."},{"role":"user","content":text}],max_tokens=150,temperature=0.1)
                    self.llm.stop()
                    audio_runtime.run_audio(paths.DATA,role,dest,prompt=prompt,seconds=seconds,stop=lambda:self.stop_flag,status=self.set_status)
                else:
                    music_engine.create_music(text,dest,stop=lambda:self.stop_flag,progress=lambda pct:self.set_status(f"Создание мелодии: {pct:.0f}%"))
                self.q.put(("text",f"Готово: {model_catalog.LABELS[role]}. WAV: {dest}\n","bot"))
                self.q.put(("done",None))
                return
            self._special_tracker = self._make_stage_progress("Дополнительная модель")
            for piece in self.agent.answer(
                self.history, text, att, image_paths=imgs,
                use_web=self.var_web.get(), stop=lambda: self.stop_flag,
                on_role_switched=on_switched,
            ):
                answer += piece
                n += 1
                self.q.put(("text", piece))

            if self.llm.last_speed is not None:
                self.q.put(("text", f"\n[Скорость генерации: {self.llm.last_speed:.2f} токенов/с]\n", "sys"))
            prior_history = list(self.review_history)
            if att or imgs:
                self.review_history.clear()
            else:
                self.review_history += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
                self.review_history = self.review_history[-6:]
            self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
            self.history = self.history[-24:]
            if self.var_verify.get() and not self.stop_flag and answer.strip() and not agent.offline_requested(text):
                from verifier import format_question_reviews
                self.q.put(("text", "\n"))
                if att or imgs:
                    self.q.put(("text", "[Внешняя проверка пропущена: приложенные файлы и изображения не отправляются веб-ИИ.]\n", "sys"))
                else:
                    self.q.put(("status", "Независимые ответы на исходный вопрос…"))
                    res = self.agent.post_verify(text, answer, prior_history, stop=lambda: self.stop_flag)
                    self.q.put(("text", format_question_reviews(res), "sys"))
        except Exception as e:
            log(traceback.format_exc())
            if "400" in str(e):
                self.history.clear()
                self.review_history.clear()
            self.q.put(("text", f"\n[ошибка: {str(e)[:300]} — подробности в agent.log]", "sys"))
            self.q.put(("done", "Ошибка"));return
        self.q.put(("done", "Неполный результат" if self.agent.research_incomplete else None))

    def stop(self):
        self.stop_flag = True

    def new_chat(self):
        if self.busy:
            return
        if hasattr(self,"web_ui"):
            with self.web_ui.lock: self.web_ui.messages.clear()
        self.history.clear()
        self.review_history.clear()
        self.desktop_history.clear()
        self.pending.clear()
        self.pending_images.clear()
        self.chat.config(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.config(state="disabled")

    # ------------------------------------------------------------ фоновые задачи
    def run_job(self, title, fn):
        if self.busy or not self.ready or self.recorder is not None:
            return
        self.begin_job()
        self.put(f"\n[{title}]\n", "sys")

        def work():
            try:
                self.q.put(("text", fn() or "", "sys"))
            except Exception as e:
                log(traceback.format_exc())
                self.q.put(("text", f"[ошибка: {str(e)[:400]}]", "sys"))
            self.q.put(("done", None))
        threading.Thread(target=work, daemon=True).start()

    def job_verify_memory(self):
        def fn():
            from verifier import format_report
            res = self.agent.verifier.verify_memory(8)
            self.agent.maintenance()
            return format_report(res) or "Непроверенных фактов нет."
        self.run_job("Проверка непроверенных фактов в памяти", fn)

    def job_cleanup(self):
        def fn():
            n = self.mem.sweep_expired()
            r = self.agent.verifier.refresh_stale(5)
            p = self.mem.purge(int(self.S["quarantine_days"]), int(self.S["stale_days"]))
            q = self.mem.enforce_quota()
            return (f"Помечено устаревшим: {n}. Обновление из интернета: подтверждено {r['renewed']}, заменено {r['replaced']}, "
                    f"не удалось {r['unknown']}. Удалено: опровергнутых {p['refuted']}, устаревших {p['stale']}, по квоте {q}.\n")
        self.run_job("Очистка и обновление памяти", fn)

    def job_login(self):
        def fn():
            self.browser.open_sites(self.S["verifier_sites"])
            return ("Открыты вкладки всех ИИ в Chrome. Войдите в каждый аккаунт вручную.\n")
        self.run_job("Входы в ИИ", fn)

    def job_external(self):
        def probe():
            try:
                result=self.browser.probe(self.S["verifier_sites"])
                self.external_diagnostic='\n'.join(f"{self.browser.sites[k]['name']} — {v}" for k,v in result.items())
            except Exception as exc:
                self.external_diagnostic='Ошибка внешней проверки — '+str(exc)[:500]
            return self.external_diagnostic
        self.run_job("Внешние ИИ",probe)

    def job_continue(self):
        def resume():
            self.llm.control.command('resume')
            self.llm.stop()
            self.llm.start(role='text',status=self.set_status)
            self._update_active_badge('text')
            return 'AutoTune PRO — '+self.llm.engine_kind
        self.run_job("Продолжение AutoTune PRO",resume)

    def job_diag(self):
        def collect():
            import downloader,json,shutil
            from build_info import BUILD_ID
            lines=[BUILD_ID,time.strftime('%Y-%m-%d %H:%M:%S')]
            for label,read in [
                ('Сервер',lambda: 'отвечает' if self.llm.healthy() else 'нет ответа'),
                ('Движок',lambda:self.llm.engine_kind),
                ('Роль',lambda:self.llm.active_role),
                ('Контекст',lambda:self.llm.active_context),
                ('VRAM перед загрузкой, МиБ',lambda:self.llm.vram),
                ('Команда',lambda:self.llm.launch_command),
                ('Текст',lambda:downloader.model_matches(paths.MODEL_TEXT_DIR,self.S['model_repo'],self.S['model_quant'])),
                ('Зрение',lambda:downloader.model_ready(paths.MODEL_VISION_DIR)),
                ('Свободно, ГиБ',lambda:round(shutil.disk_usage(paths.DATA).free/2**30,2)),
                ('Память',self.mem.stats),
                ('Оптимизация',lambda:self.llm.optimization),
                ('Замеры',lambda:self.llm.engine_report),
                ('Журнал сервера',self.llm._tail)]:
                try:
                    value=read()
                    lines.append(label+' — '+(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2,default=str)))
                except Exception as exc:lines.append(label+' — '+str(exc)[:300])
            report='\n'.join(lines)
            dest=os.path.join(paths.DATA,'diagnostic-fix10.txt')
            try:
                with open(dest,'w',encoding='utf8') as f:f.write(report)
                lines.append('Сохранено в '+dest)
            except OSError as exc:lines.append('Ошибка сохранения '+str(exc))
            self.local_diagnostic='\n'.join(lines)
        threading.Thread(target=collect,daemon=True).start()

    def open_settings(self):
        import json
        try:
            if not os.path.isfile(paths.SETTINGS): paths.save_settings_checked(self.S)
            win=tk.Toplevel(self);win.title('LocalAgent — редактор settings.json');win.geometry('850x620')
            tk.Label(win,text=paths.SETTINGS,anchor='w',wraplength=790).pack(fill='x',padx=12,pady=8)
            frame=tk.Frame(win);frame.pack(fill='both',expand=True,padx=12,pady=4)
            editor=tk.Text(frame,wrap='none',undo=True,font=('Consolas',11));scroll=tk.Scrollbar(frame,command=editor.yview)
            editor.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');editor.pack(fill='both',expand=True)
            editor.insert('1.0',json.dumps(self.S,ensure_ascii=False,indent=2))
            def save():
                try:
                    if self.busy:raise ValueError('Сначала завершите текущую задачу')
                    data=json.loads(editor.get('1.0','end-1c'))
                    if not isinstance(data,dict) or set(data)!=set(self.S):raise ValueError('Сохраните все исходные ключи настроек')
                    from web_ui import validate_settings,SETTING_DEFAULTS
                    validate_settings({k:data[k] for k in SETTING_DEFAULTS})
                    for key,value in self.S.items():
                        if isinstance(value,bool) and type(data[key]) is not bool:raise ValueError(key+': ожидается true/false')
                        if isinstance(value,str) and not isinstance(data[key],str):raise ValueError(key+': ожидается строка')
                    if data.get('model_switch_mode') not in model_catalog.LABELS:raise ValueError('model_switch_mode: неизвестная роль')
                    paths.save_settings_checked(data);self.S.update(data);self.browser.accept_cookies=bool(data['accept_cookies'])
                    messagebox.showinfo('Настройки','Сохранено. Для применения расширенных настроек перезапустите программу.',parent=win);win.destroy()
                except Exception as e:messagebox.showerror('Настройки',str(e),parent=win)
            tk.Button(win,text='Сохранить JSON',command=save).pack(side='left',padx=12,pady=10)
            tk.Button(win,text='Закрыть без изменений',command=win.destroy).pack(side='right',padx=12,pady=10)
            win.lift();win.attributes('-topmost',True);win.after(700,lambda:win.winfo_exists() and win.attributes('-topmost',False));editor.focus_set()
        except Exception as e:
            self.visible_dialog(lambda:messagebox.showerror('Настройки',f'Не удалось открыть встроенный редактор: {e}\n{paths.SETTINGS}',parent=self))

    # ------------------------------------------------------------ файлы и изображения
    def add_files(self):
        fs = filedialog.askopenfilenames(parent=self,title="Выберите файлы или изображения", filetypes=[
            ("Документы и фото", "*.pdf *.docx *.xlsx *.txt *.md *.csv *.json *.html *.py *.log *.png *.jpg *.jpeg *.webp *.bmp"),
            ("Изображения (для Qwen VL)", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"),
            ("Все файлы", "*.*")])
        if fs:
            self.ingest_async(list(fs))

    def ingest_async(self, files):
        if self.busy or not self.ready or self.recorder is not None: return
        self.begin_job()
        def work():
            import ingest
            for f in files:
                try:
                    ext = os.path.splitext(f)[1].lower()
                    self.set_status(f"Загрузка файла {os.path.basename(f)}…")
                    r = ingest.ingest_file(self.mem, f, paths.FILES_DIR, log)
                    if ext in IMAGE_EXT:
                        self.pending_images.append(f)
                        self.q.put(("text", f"\n🖼 {r['name']}: изображение приложено (будет обработано моделью Qwen VL)\n", "sys"))
                    else:
                        if r["text"]:
                            self.pending.append((r["name"], r["text"][:12000]))
                        self.q.put(("text", f"\n📎 {r['name']}: {r['chunks']} фрагм. в памяти" +
                                    (f" ({r['note']})" if r["note"] else "") +
                                    ("; будет приложено к следующему вопросу\n" if r["text"] else "\n"), "sys"))
                except Exception as e:
                    log(traceback.format_exc())
                    self.q.put(("text", f"\n📎 {os.path.basename(f)}: не удалось загрузить — {str(e)[:200]}\n", "sys"))
            self.set_status("Файлы обработаны")
            self.q.put(("done",None))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ окно памяти
    def show_memory(self):
        win = tk.Toplevel(self)
        win.title("Память")
        win.geometry("1100x560")
        top = ttk.Frame(win)
        top.pack(fill="x", padx=6, pady=6)
        q = tk.StringVar()
        st = tk.StringVar(value="все")
        ttk.Entry(top, textvariable=q, width=40).pack(side="left")
        ttk.Combobox(top, textvariable=st, values=["все"] + list(STATUS_RU.values()), width=14, state="readonly").pack(side="left", padx=6)
        info = ttk.Label(top, text="")
        info.pack(side="right")
        cols = ("id", "status", "cat", "src", "text")
        tree = ttk.Treeview(win, columns=cols, show="headings", selectmode="extended")
        for c, w, t in (("id", 60, "ID"), ("status", 100, "Статус"), ("cat", 90, "Категория"), ("src", 220, "Источник"), ("text", 600, "Факт")):
            tree.heading(c, text=t)
            tree.column(c, width=w, anchor="w")
        tree.pack(fill="both", expand=True, padx=6)
        rev = {v: k for k, v in STATUS_RU.items()}

        def refresh(*_):
            tree.delete(*tree.get_children())
            rows = self.mem.list_facts(rev.get(st.get()), q.get().strip() or None, 800)
            for r in rows:
                tree.insert("", "end", iid=str(r["id"]), values=(r["id"], STATUS_RU.get(r["status"], r["status"]), r["category"],
                                                                 (r["source"] or "")[:60], r["text"][:300].replace("\n", " ")))
            s = self.mem.stats()
            info.config(text=f"всего {s['total']} | файлов {s['docs']} | {s['bytes'] / 1e6:.1f} МБ")

        def act(fn):
            for i in tree.selection():
                fn(int(i))
            refresh()
        bar = ttk.Frame(win)
        bar.pack(fill="x", padx=6, pady=6)
        ttk.Button(bar, text="Найти / обновить", command=refresh).pack(side="left")
        ttk.Button(bar, text="Удалить выбранное", command=lambda: act(self.mem.delete_fact)).pack(side="left", padx=4)
        ttk.Button(bar, text="Считать верным", command=lambda: act(lambda i: self.mem.set_status(i, "verified"))).pack(side="left")
        ttk.Button(bar, text="Считать неверным", command=lambda: act(lambda i: self.mem.set_status(i, "refuted"))).pack(side="left", padx=4)
        st.trace_add("write", refresh)
        refresh()

    # ------------------------------------------------------------ цикл событий
    def poll(self):
        try:
            while True:
                item = self.q.get_nowait()
                k = item[0]
                if k == "web_action":
                    try: self.web_ui.action(item[1])
                    except Exception as e: self.put(f"Ошибка интерфейса: {e}\n","sys")
                elif k == "text":
                    self.put(item[1], item[2] if len(item) > 2 else "bot")
                elif k == "download":
                    _, key, stage, d, t, pct, eta, speed = item[:8]
                    self.web_download={"stage":stage,"done":d,"total":t,"pct":pct,"eta":eta,"speed":speed*8000,"elapsed":item[8] if len(item)>8 else None}
                    info, bar = self.download_widgets[key]
                    percent = f"{pct:.1f}%" if pct is not None else "размер уточняется"
                    total = f"{t/1e6:,.1f}" if t else "?"
                    info.config(text=f"{stage}: {percent} | {d/1e6:,.1f} / {total} МБ | {speed*8000:,.0f} кбит/с ({speed:.2f} МБ/с) | Осталось: {eta}")
                    bar.configure(value=pct or 0)
                elif k == "download_state":
                    self.web_download={"stage":item[2]}
                    self.download_widgets[item[1]][0].config(text=item[2])
                    if item[1] == "sensors":
                        self.download_widgets[item[1]][1].configure(value=100 if "встроен в EXE" in item[2] else 0)
                elif k == "sensor_status":
                    self.sensor_status.config(text=item[1])
                elif k == "hardware":
                    readings=item[1]
                    for key in ("gpu_temp","gpu_load","vram","cpu","ram","clock"):
                        self.cards[key].config(text=readings.get(key,"Недоступно"))
                    self.hardware.config(text="  ·  ".join(f"{label}: {readings[key]}" for key,label in (("hotspot","Hotspot"),("hbm","HBM"),("gpu_power","GPU мощность"),("gpu_clock","GPU частота"),("clock","CPU частота"),("disk","Диск свободно")) if key in readings))
                elif k == "voice_text":
                    self.web_voice=item[1]; self.web_voice_id=getattr(self,"web_voice_id",0)+1
                    self.inp.insert("end",(" " if self.inp.get("1.0","end").strip() else "")+item[1])
                    self.inp.focus_set()
                elif k == "status":
                    self.status.config(text=item[1])
                    if self.busy:
                        events=getattr(self,'job_events',[])
                        message=str(item[1])[:900]
                        if not events or events[-1]['text']!=message:
                            events.append({'time':time.strftime('%H:%M:%S'),'text':message});self.job_events=events[-80:]
                    if hasattr(self,"web_ui") and self.web_ui.agents:self.web_ui.agents.status(item[1])
                elif k == "badge":
                    self.active_model_lbl.config(text=item[1])
                elif k == "call":
                    _, fn, box, ev = item
                    try:
                        box["r"] = fn()
                    except BaseException as e:
                        box["e"] = e
                    finally:
                        ev.set()
                elif k == "ready":
                    self.ready = True
                    self.q.put(("download_state", "main", "Все необходимые модели и движки готовы"))
                    self.job_elapsed = time.monotonic() - self.job_started
                    self.status.config(text="Готово: " + item[1])
                    self.send_b.config(state="normal")
                    self.put("Модели Qwen4 35B и Qwen VL готовы (настроено под 16 ГБ VRAM). Пишите или перетаскивайте фото/документы.\n", "sys")
                elif k == "done":
                    self.job_elapsed = time.monotonic() - self.job_started
                    self.busy = False
                    self.stop_b.config(state="disabled")
                    self.send_b.config(state="normal" if self.ready else "disabled")
                    self.status.config(text="Остановлено" if self.stop_flag else (item[1] or "Готово"))
                elif k == "err":
                    self.status.config(text="Ошибка")
                    self.q.put(("download_state", "main", "Ошибка установки / запуска. См. журнал."))
                    if messagebox.askretrycancel("Ошибка запуска", item[1] + "\n\nПовторить попытку?", parent=self):
                        self.status.config(text="Повторный запуск…")
                        threading.Thread(target=self.bootstrap, daemon=True).start()
        except queue.Empty:
            pass
        if hasattr(self,"web_ui"): self.web_ui.snapshot()
        self.after(100, self.poll)

    def on_close(self):
        self.llm.control.command("stop")
        if hasattr(self,"web_ui"): self.web_ui.close()
        self.stop_flag=True
        try:
            from searx_runtime import shutdown
            shutdown()
        except Exception as e:log("SearXNG shutdown: "+str(e)[:160])
        if self.recorder:
            try:self.recorder.stop()
            except Exception:pass
        self.monitor_stop.set()
        if self.monitor_thread.is_alive(): self.monitor_thread.join(3)
        try:
            self.llm.stop()
            self.browser.close()
            self.mem.close()
        finally:
            self.destroy()


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=='--selftest-engine':
        import json
        try:
            from engine_bundle import smoke_test
            result=smoke_test()
        except Exception:
            result={'ok':False,'error':traceback.format_exc()}
        with open(sys.argv[2],'w',encoding='utf8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
        sys.exit(0 if result.get('ok') else 1)
    elif len(sys.argv)==3 and sys.argv[1]=='--selftest-searx':
        import json
        result={}
        messages=[]
        try:
            from searx_smoke import run
            result=run(log=messages.append)
        except Exception:
            result={'ok':False,'error':traceback.format_exc()}
        result['log']=messages
        with open(sys.argv[2],'w',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
        sys.exit(0 if result.get('ok') else 1)
    elif len(sys.argv)==4 and sys.argv[1]=='--local-window':
        try:
            import webview
            from urllib.parse import urlparse
            u=urlparse(sys.argv[2])
            if u.scheme!='http' or u.hostname!='127.0.0.1' or not u.port:raise ValueError('Local URL required')
            main_window=sys.argv[3]=='LocalAgent PRO'
            webview.create_window(sys.argv[3],sys.argv[2],width=1400 if main_window else 1000,height=850 if main_window else 760,min_size=(800,600),maximized=main_window)
            webview.start(gui='edgechromium',private_mode=True)
        except Exception:
            log(traceback.format_exc());sys.exit(1)
    else:App().mainloop()
