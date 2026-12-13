r"""Пути, настройки и лог.
Папки выбираются при первом запуске и запоминаются в location.json (лежит всегда в %LOCALAPPDATA%\LocalAgent):
  data_dir         — программа и данные: llama.cpp, память, файлы, профиль Chrome, настройки, логи;
  model_dir_text   — основная текстовая модель Qwen4 35B (MoE, GPU + RAM);
  model_dir_vision — модель зрения Qwen VL (~6–7 ГБ с mmproj под 16 ГБ VRAM).
Переменная LOCALAGENT_HOME (для тестов) отключает выбор: всё лежит в указанной папке."""
import os, sys, json, time, threading

FROZEN = getattr(sys, "frozen", False)
ENV_HOME = os.getenv("LOCALAGENT_HOME")


def default_home():
    base = os.getenv("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "LocalAgent")


BOOT = ENV_HOME or default_home()
LOCATION = os.path.join(BOOT, "location.json")

DATA = MODEL_DIR = MODEL_TEXT_DIR = MODEL_VISION_DIR = LLAMA_DIR = PROFILE_DIR = FILES_DIR = ""
DB_PATH = LOG = SERVER_LOG = SETTINGS = SITES_OVERRIDE = ""


def normalize_dir(p, sub):
    r"""Корень диска (D:\) засорять не будем: добавляем подпапку sub."""
    p = os.path.normpath(os.path.expanduser((p or "").strip().strip('"')))
    if not p or p == ".":
        return ""
    if os.path.dirname(p) == p:
        p = os.path.join(p, sub)
    return p


def apply(data_dir, model_text_dir=None, model_vision_dir=None, create=False):
    """Выставляет все пути относительно выбранных папок."""
    global DATA, MODEL_DIR, MODEL_TEXT_DIR, MODEL_VISION_DIR, LLAMA_DIR, PROFILE_DIR, FILES_DIR
    global DB_PATH, LOG, SERVER_LOG, SETTINGS, SITES_OVERRIDE
    DATA = data_dir
    MODEL_TEXT_DIR = model_text_dir or os.path.join(DATA, "models", "qwen4-35b")
    MODEL_VISION_DIR = model_vision_dir or os.path.join(DATA, "models", "qwen-vl")
    MODEL_DIR = MODEL_TEXT_DIR
    LLAMA_DIR = os.path.join(DATA, "llama")
    PROFILE_DIR = os.path.join(DATA, "chrome-profile")
    FILES_DIR = os.path.join(DATA, "files")
    DB_PATH = os.path.join(DATA, "memory.db")
    LOG = os.path.join(DATA, "agent.log")
    SERVER_LOG = os.path.join(DATA, "llama-server.log")
    SETTINGS = os.path.join(DATA, "settings.json")
    SITES_OVERRIDE = os.path.join(DATA, "sites.json")
    if create:
        ensure_dirs()


def ensure_dirs():
    for d in (DATA, MODEL_TEXT_DIR, MODEL_VISION_DIR, LLAMA_DIR, PROFILE_DIR, FILES_DIR):
        os.makedirs(d, exist_ok=True)
    probe = os.path.join(DATA, ".write_test")
    with open(probe, "w") as f:
        f.write("ok")
    os.remove(probe)


def read_location():
    try:
        with open(LOCATION, encoding="utf8") as f:
            o = json.load(f)
        if o.get("data_dir"):
            d = o["data_dir"]
            t = o.get("model_dir_text") or o.get("model_dir") or os.path.join(d, "models", "qwen4-35b")
            v = o.get("model_dir_vision") or os.path.join(d, "models", "qwen-vl")
            return {"data_dir": d, "model_dir_text": t, "model_dir_vision": v, "qwen4_location": o.get("qwen4_location", False), "retired_text_dir": o.get("retired_text_dir", "")}
    except Exception:
        pass
    return None


def needs_location():
    return not ENV_HOME and read_location() is None


def save_location(data_dir, model_text_dir, model_vision_dir, retired_text_dir=None):
    if retired_text_dir is None:
        retired_text_dir = (read_location() or {}).get("retired_text_dir", "")
    os.makedirs(os.path.dirname(LOCATION), exist_ok=True)
    with open(LOCATION, "w", encoding="utf8") as f:
        json.dump({
            "data_dir": data_dir,
            "model_dir_text": model_text_dir,
            "model_dir_vision": model_vision_dir,
            "qwen4_location": True,
            "retired_text_dir": retired_text_dir,
        }, f, ensure_ascii=False, indent=2)


def default_locations():
    h = default_home()
    return h, os.path.join(h, "models", "qwen4-35b"), os.path.join(h, "models", "qwen-vl")


if ENV_HOME:
    apply(ENV_HOME, create=True)
else:
    _loc = read_location()
    if _loc:
        apply(_loc["data_dir"], _loc["model_dir_text"], _loc["model_dir_vision"])
    else:
        apply(*default_locations())
    os.makedirs(BOOT, exist_ok=True)

DEFAULTS = {
    # GPU-first; experts and PLE may use host RAM.
    "model_repo": "unsloth/Qwen4-35B-A3B-GGUF",
    "model_quant": "UD-Q5_K_XL",
    "vl_model_repo": "unsloth/Qwen3-VL-8B-Instruct-GGUF",
    "vl_model_quant": "Q4_K_M",
    "model_switch_mode": "auto",  # auto | text | vision
    "auto_update_days": 0,        # автопроверка новых версий моделей раз в N дней
    "last_update_check": 0.0,     # timestamp последней проверки обновлений
    "backend": "vulkan",            # fixed AMD Vulkan bundle
    "ctx": 8192,                 # запрашиваемый контекст; резервные профили могут уменьшать
    "n_cpu_moe": 0,               # 0 = автоматический подбор; положительное значение — стартовый CPU MoE для 35B
    "threads": 12,
    "moe_cache": True,
    "moe_cache_max_mib": 16384,
    "moe_mtp": True,
    "auto_tune": True,
    "visual_web_research": False,
    "max_new": 2048,
    "desktop_steps": 32,
    "agent_auto_window": True,
    "agent_auto_chrome": False,
    "accept_cookies": False,
    "temperature": 0.3,
    "thinking": False,
    "work_mode": "Обычный режим",
    "web_mode": "auto",
    "search_engine": "auto",
    "search_selected": ["google","bing","duckduckgo","brave","mojeek","startpage"],
    "web_pages": 3,
    "verify": True,
    "verifier_sites": ["chatgpt", "claude", "gemini", "grok", "perplexity", "deepseek"],
    "verifier_count": 4,
    "answer_timeout": 240,
    "refute_ratio": 0.75,
    "quarantine_days": 3,
    "stale_days": 30,
    "memory_max_gb": 1000,
    "system": "Ты полезный ассистент. Отвечай на языке пользователя, точно и по делу. "
              "Не выдумывай: если данных нет или они противоречат друг другу — так и скажи.",
}

_lock = threading.Lock()


def load_settings():
    s = dict(DEFAULTS)
    original={}
    try:
        if os.path.exists(SETTINGS):
            with open(SETTINGS, encoding="utf8") as f:
                original=json.load(f)
                s.update(original)
        if s.get("work_mode") not in ("Обычный режим", "Быстрый ответ", "Глубокий анализ", "Проверка источников"):
            s["work_mode"] = "Обычный режим"
        s["thinking"] = s["work_mode"] in ("Глубокий анализ", "Проверка источников")
        if not s.get("multi_search_migrated"):
            s.update(search_engine="auto", multi_search_migrated=True)
        if not s.get("qwen4_migrated"):
            s.update(model_repo="unsloth/Qwen4-35B-A3B-GGUF", model_quant="UD-Q4_K_XL", ctx=8192, threads=12, backend="vulkan", n_cpu_moe=0, auto_update_days=3, qwen4_migrated=True)
        # One-time upgrade, keep every downloaded file and custom locations.
        if not s.get('alpha4_moe_migrated'):
            if s.get('model_switch_mode') in ('fast','code'):s['model_switch_mode']='auto'
            if s.get('model_repo')=='unsloth/Qwen4-35B-A3B-GGUF' and s.get('model_quant')=='UD-Q4_K_XL':s['model_quant']='UD-Q5_K_XL'
            s['auto_update_days']=0
            s['alpha4_moe_migrated']=True
        if s.get('model_switch_mode') in ('fast','code'):s['model_switch_mode']='auto'
        if '14b' in str(s.get('model_repo','')).lower():
            s['model_repo']=DEFAULTS['model_repo'];s['model_quant']=DEFAULTS['model_quant']
        # Expand the previous default ceiling once; preserve lower custom limits.
        if not s.get("alpha4_cache_range_migrated"):
            if s.get("moe_cache_max_mib") == 10240:
                s["moe_cache_max_mib"] = 16384
            s["alpha4_cache_range_migrated"] = True
        for name in ('ctx','threads','n_cpu_moe','auto_update_days','search_engine'):
            if name in original:s[name]=original[name]
        if original.get("alpha4_moe_migrated") or original.get("model_switch_mode") not in ("fast","code"):
            if original.get("model_quant") in ("UD-Q4_K_XL","UD-Q5_K_XL","UD-Q6_K_XL","UD-Q8_K_XL","Q8_0"):
                s["model_quant"]=original["model_quant"]
        s["backend"]="vulkan"
        save_settings(s)
    except Exception:
        pass
    return s


def save_settings_checked(s):
    with _lock:
        temp=SETTINGS+'.tmp'
        with open(temp,'w',encoding='utf8') as f:json.dump(s,f,ensure_ascii=False,indent=2)
        os.replace(temp,SETTINGS)


def save_settings(s):
    try:
        save_settings_checked(s)
    except Exception:
        pass


def log(msg):
    try:
        with _lock, open(LOG, "a", encoding="utf8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass
