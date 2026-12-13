"""Автоматическая самопроверка без GPU, без интернета и без живых ИИ (запускается в CI перед сборкой exe)."""
import os, sys, json, time, shutil, tempfile, threading, http.server

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

_TMP = tempfile.mkdtemp(prefix="localagent_test_")
os.environ["LOCALAGENT_HOME"] = os.path.join(_TMP, "home")

import paths, memory, ingest, downloader, llm_server, browser, verifier, agent   # noqa: E402

FAILS = []


def check(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  [{extra}]" if (extra and not cond) else ""))
    if not cond:
        FAILS.append(name)


def test_memory():
    print("память")
    m = memory.Memory(os.path.join(_TMP, "m.db"), os.path.join(_TMP, "mf"))
    a, new = m.add_fact("Столица Франции — Париж", "definition", "test", "web")
    b, new2 = m.add_fact("Столица  Франции - Париж!", "definition")
    check("дедупликация", a == b and new and not new2)
    check("поиск по словоформе", any(r["id"] == a for r in m.search("какой город столицы Франции?")))
    check("decide: верно", memory.decide({"a": "correct", "b": "correct", "c": "correct", "d": "uncertain"})[0] == "verified")
    m.close()


def test_ingest():
    print("файлы")
    d = os.path.join(_TMP, "in")
    os.makedirs(d)
    m = memory.Memory(os.path.join(_TMP, "m2.db"), os.path.join(_TMP, "mf2"))
    files = os.path.join(_TMP, "mf2")
    open(os.path.join(d, "a.txt"), "wb").write("Протокол встречи: договорились о поставке жёстких дисков.".encode("cp1251"))
    r = ingest.ingest_file(m, os.path.join(d, "a.txt"), files)
    check("txt (cp1251)", r["chunks"] == 1 and "дисков" in r["text"])
    open(os.path.join(d, "i.png"), "wb").write(b"\x89PNG\r\n\x1a\n")
    check("картинка сохраняется", ingest.ingest_file(m, os.path.join(d, "i.png"), files)["chunks"] == 0)
    m.close()


class RangeHandler(http.server.BaseHTTPRequestHandler):
    DATA = os.urandom(2 * 1024 * 1024 + 123)

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            body = self.DATA[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(self.DATA) - 1}/{len(self.DATA)}")
        else:
            body = self.DATA
            self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_downloader_and_updates():
    print("загрузчик и автообновление")
    srv = serve(RangeHandler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/f.bin"
    out = os.path.join(_TMP, "dl.bin")
    open(out + ".part", "wb").write(RangeHandler.DATA[:500_000])
    downloader.fetch(url, out, expected=len(RangeHandler.DATA))
    check("докачка (Range)", open(out, "rb").read() == RangeHandler.DATA)
    srv.shutdown()

    tree = [
        {"type": "file", "path": "mmproj-model-f16.gguf", "size": 500, "lfs": {"size": 500, "oid": "mm1"}},
        {"type": "file", "path": "Qwen3-VL-8B-Instruct-Q4_K_M.gguf", "size": 1000, "lfs": {"size": 1000, "oid": "v1"}},
    ]
    sel = downloader.pick_model_files(tree, "Q4_K_M", need_mmproj=True)
    check("выбор VL + mmproj", len(sel) == 2 and any(x.get("is_mmproj") for x in sel))

    check("проверка интервала 3 дня", downloader.should_check_updates(time.time() - 4 * 86400, days=3) is True)
    check("до истечения 3 дней обновление не запускается", downloader.should_check_updates(time.time() - 86400, days=3) is False)

    # Проверка обновления с сохранением старого файла
    vdir = os.path.join(_TMP, "vupd")
    os.makedirs(vdir)
    old_file = os.path.join(vdir, "Qwen-old-Q4_K_M.gguf")
    open(old_file, "wb").write(b"GGUF" + b"\0" * 10)
    downloader._write_manifest(vdir, "repo/test", "Q4_K_M", [{"name": "Qwen-old-Q4_K_M.gguf", "size": 14, "oid": "old"}])

    new_bin = b"GGUF" + b"\1" * 20
    class ModelSrv(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(new_bin)))
            self.end_headers()
            self.wfile.write(new_bin)

    msrv = serve(ModelSrv)
    saved_tree = downloader.hf_tree
    try:
        downloader.hf_tree = lambda repo: [{"type": "file", "path": "Qwen-new-Q4_K_M.gguf", "size": len(new_bin), "lfs": {"size": len(new_bin), "oid": "new"}}]
        # Подменяем URL через fetch_orig
        orig_fetch = downloader.fetch
        downloader.fetch = lambda u, p, progress=None, expected=None, retries=8: orig_fetch(
            f"http://127.0.0.1:{msrv.server_address[1]}/Qwen-new-Q4_K_M.gguf", p, progress, expected, retries)
        upd = downloader.update_model_if_newer(vdir, "repo/test", "Q4_K_M", need_mmproj=False)
        downloader.fetch = orig_fetch
        check("обновление переключило манифест и сохранило старую", upd and os.path.exists(old_file) and os.path.exists(os.path.join(vdir, "Qwen-new-Q4_K_M.gguf")))
    finally:
        downloader.hf_tree = saved_tree
        msrv.shutdown()


def test_role_switching():
    print("переключение моделей Qwen4 <-> VL")
    check("авто: программирование -> text", agent.choose_role("auto", "Напиши сортировку на Python") == "text")
    check("авто: приложено фото -> vision (VL)", agent.choose_role("auto", "Что тут?", image_paths=["a.png"]) == "vision")
    check("авто: вопрос про картинку -> vision (VL)", agent.choose_role("auto", "Распознай текст на скриншоте") == "vision")
    check("ручной режим text -> всегда text", agent.choose_role("text", "Что на фото?", image_paths=["a.png"]) == "text")
    check("ручной режим vision -> всегда vision", agent.choose_role("vision", "Привет") == "vision")


def test_search_and_metrics():
    print("поиск и телеметрия")
    raw = [{"title":"ссылка", "href":"https://www.google.de/url?q=https%3A%2F%2Fexample.org%2Fa"},
           {"title":"настройки", "href":"https://www.google.de/search?q=x"},
           {"title":"повтор", "href":"https://example.org/a"}]
    check("Google: распаковка URL и фильтрация дублей", browser.normalize_results(raw, "google", 5) == [{"title":"ссылка", "url":"https://example.org/a"}])
    statuses=[]
    b=browser.Browser(lambda msg: False, status=statuses.append)
    b.set_hud("Загрузка", 50, "10с", True)
    check("статус без запуска Chrome", b._thread is None and "50.0%" in statuses[-1])
    from unittest.mock import Mock
    b._navigate_batch=Mock(side_effect=lambda jobs,*args:{key:[{'url':'https://example.org','title':'result'}] for key,url,meta in jobs if meta[0]=='bing'})
    b.search_engine='manual';b.search_selected=['bing']
    result=b._web_search('test',1)
    check("Ручной Bing без скрытых поисковиков", result[0]['url']=='https://example.org' and len(b._navigate_batch.call_args.args[0])==1 and 'bing.com' in b._navigate_batch.call_args.args[0][0][1])
    b.search_engine='auto';result=b._web_search('test',1)
    check("Авто: Bing доступен при отсутствии результатов Google", result[0]['url']=='https://example.org' and len(b._navigate_batch.call_args.args[0])==6)
    from telemetry import Monitor
    m=Monitor(); check("монитор без оборудования не падает", isinstance(m.sample(), dict)); m.close()



def test_question_review():
    print("независимые ответы на исходный вопрос без JSON")
    question = "Какие в Риге мероприятия на Новый Год?"
    draft = "ЛОКАЛЬНЫЙ ЧЕРНОВИК: неполный ответ, три источника."
    history = [{"role":"user","content":"ЛИЧНАЯ ИСТОРИЯ, не отправлять"}]
    check("исходный вопрос передаётся дословно", verifier.build_question_prompt(question) == question)
    check("даты, переносы, числа, язык сохраняются", verifier.build_question_prompt("Wie viel?\n31.12.2026, 15 €") == "Wie viel?\n31.12.2026, 15 €")
    class FakeBrowser:
        sites={k:{"name":k} for k in ("a","b","c")}
        def __init__(self): self.calls=[]
        def ask_site(self, key, prompt, timeout, assistant_only=False, stop=None):
            self.calls.append((key,prompt,assistant_only))
            if key == "a": return prompt # Echo is not an answer.
            return f"Ответ {key}: городские мероприятия. https://example.org/{key}"
    class FakeLLM:
        def __init__(self): self.calls=[]
        def chat_stream(self, messages, **kwargs):
            self.calls.append((messages,kwargs))
            yield "Локальный итог: сверить программу города."
    b=FakeBrowser(); l=FakeLLM()
    v=verifier.Verifier(l,b,None,{"verifier_sites":["a","b","b","c"],"verifier_count":2,"answer_timeout":1})
    results=v.verify_question(question,draft,history)
    check("резервные ИИ и дословный вопрос без дублей", b.calls==[(k,question,True) for k in ("a","b","c")])
    check("черновик, история, JSON, ID не отправлены", all(p==question for _,p,_ in b.calls))
    check("обычный текст ответа принят, эхо отклонено", len(results)==4 and bool(results[0].get('error')) and 'Ответ b' in results[1]['answer'])
    payload=json.loads(l.calls[0][0][1]['content'])
    check("одно сравнение только локально", len(l.calls)==1 and payload['local_draft']==draft and len(payload['independent_answers'])==2 and payload['question']==question)
    check("нет передачи истории даже в локальное сравнение", 'ЛИЧНАЯ ИСТОРИЯ' not in str(l.calls))
    report=verifier.format_question_reviews(results)
    check("обычные ответы, итог и предупреждение", 'Локальный итог' in report and 'https://example.org/c' in report and 'не подтверждены' in report)
    check("остановка до следующего ИИ", v.verify_question(question,draft,stop=lambda:True)==[])
    class El:
        def __init__(self,text,links=()):self.text=text;self.links=links
        def inner_text(self):return self.text
        def is_visible(self):return True
        def query_selector_all(self,_):return self.links
        def get_attribute(self,_):return self.text
    class Page:
        url='https://example.org/chat'
        def __init__(self,els):self.els=els
        def query_selector_all(self,_):return self.els
        def inner_text(self,*a,**k):return question+'\nНавигация\nНовый чат\nПользовательские настройки'
    br=browser.Browser(lambda _:False);cfg={'answer':['assistant']}
    check("текст интерфейса не принимается за ответ", br._read_answer(Page([]),cfg,question,'',True)=='')
    check("эхо в DOM отбрасывается", br._read_answer(Page([El(question)]),cfg,question,'',True)=='')
    actual=question+'\nВот программа.'
    page=Page([El(actual,[El('https://example.org/events'),El('javascript:alert(1)')])])
    check("ответ, повторяющий вопрос, сохраняется", br._read_answer(page,cfg,question,'',True)==actual)
    linked=br._with_answer_links(page,cfg,actual)
    check("видимая ссылка сохраняется, не-HTTP исключены", 'https://example.org/events' in linked and 'javascript:' not in linked)
    check("ожидание браузера отменяется", br._wait_answer(page,cfg,question,'',0,10,assistant_only=True,stop=lambda:True) is None)

def test_live_metrics_and_progress():
    from unittest.mock import patch
    llm = llm_server.LLM(paths.DEFAULTS, base_url="http://localhost:1")
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def __iter__(self):
            for obj in ({"choices":[], "timings":{"prompt_n":20,"prompt_ms":100}},
                        {"choices":[{"delta":{"reasoning_content":"thinking"}}]},
                        {"choices":[{"delta":{"content":"hello"}}]},
                        {"choices":[],"usage":{"prompt_tokens":25,"completion_tokens":9},"timings":{"predicted_per_second":12}}):
                yield ("data: "+json.dumps(obj)+"\n").encode()
            yield b"data: [DONE]\n"
    with patch("llm_server.urllib.request.urlopen", return_value=Response()) as u:
        check("SSE: текст и служебные пакеты", "".join(llm.chat_stream([]))=="hello")
        body=json.loads(u.call_args.args[0].data)
        check("запрошены usage и прогресс", body["stream_options"]["include_usage"] and body["return_progress"])
    check("реальные токены и скорость из SSE", llm.metrics["tokens"]==9 and llm.metrics["prompt_tokens"]==25 and llm.metrics["speed"]==12 and llm.metrics["prompt_speed"]==200 and "first" in llm.metrics)
    times=iter([0.,1.,2.]); samples=[]
    tracker=downloader.make_progress_tracker(lambda *a:samples.append(a),clock=lambda:next(times))
    tracker(1000000,4000000); tracker(2000000,4000000); tracker(4000000,4000000)
    check("докачка: скорость только новых байтов", samples[1][2]==50 and samples[1][4]*8000==8000 and samples[1][3]=="2с")
    check("загрузка завершена: 100 процентов и 0 секунд", samples[2][2]==100 and samples[2][3]=="0с")
    aggregate=[]
    cb=downloader.combined_progress([("a",100),("b",300)],lambda *a:aggregate.append(a),{"a":100,"b":50})
    cb("b",150,300)
    check("общий прогресс нескольких файлов", aggregate[0][1:]==(150,400) and aggregate[-1][1:]==(250,400))

def test_direct_sensors():
    from amd_sensors import PMLog, decode_pm
    from telemetry import Monitor, format_sensors
    d=PMLog();d.sensors[8].supported=1;d.sensors[8].value=70
    d.sensors[19].supported=1;d.sensors[19].value=90
    d.sensors[27].supported=0;d.sensors[27].value=99
    d.sensors[1].supported=1;d.sensors[1].value=65535
    check('AMD: valid supported values only',decode_pm(d)==[('GPU Core','Temperature',70.0),('GPU Core','Load',90.0)])
    m=Monitor();m.start();result=m.sample();m.close()
    check('AMD: no GPU or driver does not stop app',isinstance(result,dict))
    check('No invented readings','GPU: н/д' in format_sensors([]))
    from microphone import Recorder
    check('Microphone module imports without device',Recorder().stream is None)

def test_new_metrics():
    import aida_bridge
    from llm_server import LLM, parse_counters
    data=b'<temp><id>TGPU1</id><label>GPU1</label><value>71</value></temp>\0'
    rows=aida_bridge.readings(aida_bridge.parse_values(data))
    check('AIDA64: официальный XML',len(rows)==1 and rows[0]['Value']==71)
    m=LLM(paths.DEFAULTS)
    m._record_metrics({'prompt_progress':{'total':100,'cache':20,'processed':60,'time_ms':200}})
    check('живой прогресс промпта',m.metrics['prompt_tokens']==100 and m.metrics['prompt_speed']==200)
    a=parse_counters('llamacpp:tokens_predicted_total 10\nllamacpp:tokens_predicted_seconds_total 2')
    b=parse_counters('llamacpp:tokens_predicted_total 25\nllamacpp:tokens_predicted_seconds_total 5')
    LLM._apply_counters(a,b,m.metrics)
    check('счётчики запроса без старых токенов',m.metrics['tokens']==15 and m.metrics['speed']==5)
    m._record_metrics({'usage':{'completion_tokens':17}})
    LLM._apply_counters(a,b,m.metrics)
    check('точная статистика SSE имеет приоритет',m.metrics['tokens']==17)

def test_specialized():
    import model_catalog, music_engine, wave
    check("авто: перевод", model_catalog.route("Переведи на русский") == "text")
    check("авто: музыка", model_catalog.route("Создай музыку 4 секунды") == "musicgen")
    check("ручная модель", agent.choose_role("deepcode","Привет") == "deepcode")
    f=os.path.join(_TMP,"music.wav")
    music_engine.create_music("Создай спокойную музыку 4 секунды",f)
    with wave.open(f) as w: check("WAV синтез", w.getnframes()==4*22050)

if __name__ == "__main__":
    print("LocalAgent PRO — dashboard and direct AMD", flush=True)
    try:
        for t in (test_memory, test_ingest, test_downloader_and_updates, test_role_switching, test_search_and_metrics, test_question_review, test_live_metrics_and_progress, test_direct_sensors, test_new_metrics, test_specialized):
            try:
                t()
            except Exception as e:
                import traceback
                traceback.print_exc()
                FAILS.append(t.__name__ + ": " + repr(e))
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    print("\nВСЁ ОК" if not FAILS else "\nПРОВАЛЕНО: " + "; ".join(FAILS))
    sys.exit(0 if not FAILS else 1)
