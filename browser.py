"""Видимый Chrome под управлением Playwright: вопросы веб-ИИ, поиск в интернете, чтение страниц,
а также отображение плавающего HUD-оверлея прогресса (проценты и оставшееся время) в окне Chrome."""
import os, re, time, queue, threading, urllib.parse, base64
from datetime import datetime
import paths, sites_config
import browser_guard

SEARCH_ENGINES = {
    'google': ('https://www.google.de/search?hl=de&q=', 'a:has(h3)'),
    'bing': ('https://www.bing.com/search?q=', 'li.b_algo h2 a, li.b_algo a.tilk'),
    'duckduckgo': ('https://html.duckduckgo.com/html/?q=', 'a.result__a'),
    'brave': ('https://search.brave.com/search?q=', 'a.result-header, a.heading-serpresult, a:has(.snippet-title), a[data-testid="result-header"]'),
    'mojeek': ('https://www.mojeek.com/search?q=', 'a.ob, .results-standard h2 a'),
    'startpage': ('https://www.startpage.com/sp/search?query=', 'a.w-gl__result-title, a.result-link, a[data-testid="result-title"]'),
}

def search_selection(mode, selected):
    mode_norm = (mode or 'auto').strip().lower()
    if mode_norm == 'auto':
        return list(SEARCH_ENGINES)
    if mode_norm == 'manual':
        if not isinstance(selected, (list, tuple)):
            return []
        norm_sel = [(x or '').strip().lower() for x in selected]
        return [k for k in SEARCH_ENGINES if k in norm_sel]
    return [mode_norm] if mode_norm in SEARCH_ENGINES else []


def merge_search_results(groups, n):
    # Round robin prevents Google from filling the entire result budget.
    out, seen = [], set()
    for i in range(max((len(g) for g in groups), default=0)):
        for g in groups:
            if i >= len(g): continue
            r = g[i]; u = urllib.parse.urlsplit(r['url'])
            key = (u.netloc.lower(), u.path.rstrip('/'), tuple(sorted((k,v) for k,v in urllib.parse.parse_qsl(u.query) if not k.startswith('utm_') and k not in ('fbclid','gclid'))))
            if key in seen: continue
            seen.add(key); out.append(r)
            if len(out) >= n: return out
    return out

CAPTCHA_HINTS = ("just a moment", "verify you are human", "captcha", "attention required", "checking your browser",
                 "are you a robot", "unusual traffic", "bots use duckduckgo", "подтвердите, что вы не робот",
                 "проверка безопасности", "подтвердите, что вы человек")
LOGIN_URL_HINTS = ("/login", "/log-in", "/signin", "/sign-in", "/sign_in", "/auth/", "accounts.google.com",
                   "auth.openai.com", "/sso", "/signup", "/register")


class BrowserError(Exception):
    pass


def looks_blocked(title, url, text, login_visible=False, check_login=True):
    p=urllib.parse.urlsplit(url or '')
    host=(p.hostname or '').lower(); path=p.path.lower()
    challenge=browser_guard.challenge_reason(title,url,text)
    if challenge:return challenge
    if p.scheme in ('chrome-error','edge-error'):
        return 'страница ошибки браузера'
    head=(text or '')[:800].strip().lower()
    if re.fullmatch(r'(?:access denied|forbidden|service unavailable|page not found|bad gateway|this site can.t be reached|доступ запрещён|страница не найдена)(?:[.!]|\s*[-|].*)?',(title or '').strip(),re.I):
        return 'страница ошибки сайта'
    login_path=bool(re.search(r'/(?:login(?:\.php)?|log-in|signin|sign-in|sign_in|auth|sso|signup|register|checkpoint)(?:/|$)',path))
    social=host in ('facebook.com','instagram.com') or host.endswith(('.facebook.com','.instagram.com'))
    social_wall=social and (login_visible or bool(re.search(r'(?:log in|sign in) to (?:continue|see|view)|log in to instagram|anmelden, um|войдите, чтобы',head,re.I)))
    auth_host=host in ('accounts.google.com','auth.openai.com')
    if check_login and (login_visible or login_path or social_wall or auth_host):
        return 'нужно войти в аккаунт'
    return None


def hit_limit(text, markers):
    t = (text or "").lower()
    return any(m.lower() in t for m in markers or [])


def parse_date(s):
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).timestamp()
        except Exception:
            return None
    return None


def new_lines(before, after):
    seen = {l.strip() for l in (before or "").splitlines() if l.strip()}
    return "\n".join(l.strip() for l in (after or "").splitlines() if l.strip() and l.strip() not in seen)


def clean_ddg_url(href):
    try:
        p = urllib.parse.urlparse(href)
        if "duckduckgo.com" in p.netloc:
            q = urllib.parse.parse_qs(p.query)
            if "uddg" in q:
                return q["uddg"][0]
            return None
        return href
    except Exception:
        return None


def normalize_results(raw, engine, n):
    out, seen = [], set()
    for r in raw:
        u = r.get("href") or ""
        if engine == "duckduckgo": u = clean_ddg_url(u) or ""
        if engine == 'bing':
            v=urllib.parse.urlsplit(u)
            if (v.hostname or '') in ('bing.com','www.bing.com') and v.path.startswith('/ck/'):
                token=urllib.parse.parse_qs(v.query).get('u',[''])[0]
                try:
                    if token.startswith('a1'):
                        payload=token[2:];u=base64.urlsafe_b64decode(payload+'='*(-len(payload)%4)).decode('utf8')
                    elif token.startswith(('https://','http://')):u=token
                    else:continue
                except (ValueError,UnicodeError):continue
        p = urllib.parse.urlparse(u)
        if engine == "google" and p.path == "/url" and (p.hostname or "").endswith(("google.de", "google.com")):
            q = urllib.parse.parse_qs(p.query)
            u = (q.get("q") or q.get("url") or [""])[0]
            p = urllib.parse.urlparse(u)
        host = p.hostname or ""
        if p.scheme not in ("http", "https") or not host or u in seen: continue
        if host in ("search.brave.com", "www.mojeek.com", "www.startpage.com", "startpage.com", "html.duckduckgo.com", "google.de", "www.google.de", "google.com", "www.google.com", "www.bing.com", "duckduckgo.com") or host.startswith(("accounts.google.", "consent.google.", "webcache.google")): continue
        title = (r.get("title") or "").strip()
        if not title: continue
        seen.add(u)
        out.append({"title": title, "url": u})
        if len(out) >= n: break
    return out


_EXTRACT_JS = """() => {
  const meta = s => { const e=document.querySelector(s); return e ? (e.getAttribute('content')||e.getAttribute('datetime')||'') : ''; };
  const date=meta('meta[property="article:published_time"]')||meta('meta[name="date"]')||meta('meta[itemprop="datePublished"]')||meta('time[datetime]');
  // Read only: never remove nodes from the live browser document.
  const excluded='nav,footer,aside,form,script,style,noscript,[role=navigation],[role=banner],#onetrust-banner-sdk,#CybotCookiebotDialog,#bnp_container,#__localagent_hud__';
  const candidates=[...document.querySelectorAll('article,main,[role=main],.article-content,.entry-content,.post-content')].filter(e=>!e.closest(excluded));
  candidates.sort((a,b)=>(b.innerText||'').length-(a.innerText||'').length);
  const topCandidates=candidates.filter((c,idx)=>idx===0 || (!candidates[0].contains(c) && !c.contains(candidates[0]) && (c.innerText||'').trim().length>250));
  const roots=topCandidates.length ? topCandidates : [document.body];
  const seen=new Set();
  const parts=[];
  let wholeLen=0;
  for(const root of roots){
    wholeLen += (root.innerText||'').trim().length;
    const nodes=[...root.querySelectorAll('h1,h2,h3,h4,h5,p,li,dt,dd,tr,time,blockquote,pre,section > div')].filter(e=>{
      if(e.closest(excluded) || !e.getClientRects().length) return false;
      if(e.tagName==='DIV' && e.querySelector('p,h1,h2,h3,h4,li,blockquote,pre')) return false;
      return true;
    });
    for(const e of nodes){
      const t=(e.innerText||'').trim();
      if(t && !seen.has(t)){
        seen.add(t);
        parts.push(t);
      }
    }
  }
  let text=parts.join('\\n');
  const whole=roots.map(r=>(r.innerText||'').trim()).filter(Boolean).join('\\n\\n');
  if(text.length < wholeLen * 0.8){
    text=whole;
  }
  return {title:document.title,text,date};
}"""

_HUD_JS = """(payload) => {
  const id = '__localagent_hud__';
  let el = document.getElementById(id);
  if (!payload) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    el = document.createElement('div');
    el.id = id;
    el.style.cssText = [
      'position:fixed', 'right:18px', 'bottom:18px', 'z-index:2147483647',
      'background:rgba(15,23,42,0.94)', 'color:#f8fafc', 'padding:12px 16px',
      'border-radius:12px', 'border:1px solid rgba(148,163,184,0.35)',
      'font:13px/1.45 "Segoe UI",system-ui,sans-serif',
      'box-shadow:0 10px 28px rgba(0,0,0,0.4)', 'min-width:270px', 'max-width:400px',
      'pointer-events:none'
    ].join(';');
    document.body.appendChild(el);
  }
  const hasPct = (typeof payload.pct === 'number');
  const pct = hasPct ? Math.max(0, Math.min(100, payload.pct)) : null;
  const pctStr = hasPct ? ` — ${pct.toFixed(1)}%` : '';
  const etaStr = payload.eta ? ` · Осталось: ${payload.eta}` : '';
  const bar = hasPct
    ? `<div style="margin-top:7px;height:6px;background:rgba(255,255,255,0.16);border-radius:999px;overflow:hidden">` +
      `<div style="height:100%;width:${pct.toFixed(1)}%;background:#38bdf8;transition:width 0.25s ease"></div></div>`
    : '';
  el.innerHTML =
    `<div style="font-weight:700;color:#38bdf8;margin-bottom:3px">Локальный агент${pctStr}${etaStr}</div>` +
    `<div style="color:#e2e8f0">${payload.text || ''}</div>` + bar;
}"""


class BrowserTimeout(BrowserError):
    maybe_executed = False          # True: действие уже шло, исход неизвестен


class _Job:
    __slots__ = ("fn", "args", "ev", "lock", "state", "r", "e", "abandoned", "thread")

    def __init__(self, fn, args):
        self.fn, self.args = fn, args
        self.ev, self.lock = threading.Event(), threading.Lock()
        self.state = "queued"       # queued -> running -> done  |  queued -> cancelled
        self.r = self.e = self.thread = None
        self.abandoned = False      # вызывающий ушёл по таймауту, пока fn выполнялась


class Browser:
    supports_visual_research = True
    CALL_TIMEOUT = 120.0
    CLOSE_JOIN = 15.0
    _q_open = False
    _current = None
    _closing = False
    _recovering = False

    def __init__(self, ask_human, log=print, sites=None, status=None, search_engine="google", profile_dir=None): 
        self.ask_human = ask_human
        self.status = status or (lambda text: None)
        self.search_engine = search_engine
        self.search_selected = list(SEARCH_ENGINES)
        self.accept_cookies = False
        self._cookie_attempts = set()
        self._manual_blockers = {}
        self._search_rotation = 0
        self.profile_dir = profile_dir or paths.PROFILE_DIR
        self.log = log
        self.sites = sites or sites_config.load_sites()
        self._q = queue.Queue()
        self._thread = None
        self._pw = None
        self._ctx = None
        self._pages = {}
        self._initial_blank = None
        self._start_lock = threading.Lock()
        self._hud_state = None

    def _spawn_locked(self):                      # только под _start_lock, старый поток мёртв
        q = queue.Queue()
        self._q, self._q_open, self._current = q, True, None
        self._thread = threading.Thread(target=self._loop, args=(q,),
                                        name="browser-worker", daemon=True)
        self._thread.start()

    def _drain(self, q, why):
        while True:
            try:
                job = q.get_nowait()
            except queue.Empty:
                return
            if job is None:
                continue
            with job.lock:
                if job.state == "queued":
                    job.state, job.e = "done", BrowserError(why)
            job.ev.set()

    def _loop(self, q):
        try:
            while True:
                job = q.get()
                if job is None:
                    break
                with job.lock:
                    if job.state != "queued":     # отменено вызывающим по таймауту
                        continue
                    job.state = "running"
                self._current = job
                try:
                    job.r = job.fn(*job.args)
                except BaseException as e:
                    job.e = e
                with job.lock:
                    job.state = "done"
                    late = job.abandoned
                # No queued side effects may follow an operation with unknown outcome.
                with self._start_lock:
                    if late:
                        was_open = self._q_open
                        self._drain(q, "Предыдущая операция завершилась после таймаута; команда отменена")
                        if not was_open:
                            q.put(None)
                    self._current = None
                job.ev.set()
                if late:
                    self.log("Chrome: операция завершилась после таймаута; результат отброшен")
        finally:
            with self._start_lock:                # закрыть приём ДО разбора очереди
                if self._q is q:
                    self._q_open = False
            self._drain(q, "Браузер остановлен; действие не выполнено")
            try:
                if self._ctx:
                    self._ctx.close()
            except Exception:
                pass
            try:
                if self._pw:
                    self._pw.stop()
            except Exception:
                pass
            self._pw = None; self._ctx = None; self._pages = {}
            self._manual_blockers = {}; self._initial_blank = None; self._current = None

    def _call(self, fn, *args):
        return self._call_to(self.CALL_TIMEOUT, fn, *args)

    def _call_to(self, timeout, fn, *args):
        if threading.current_thread() is self._thread:
            return fn(*args)
        job = _Job(fn, args)
        with self._start_lock:                    # внутри только put_nowait/start: не блокируется
            t = self._thread
            if self._closing or self._recovering:
                raise BrowserError("Браузер завершает работу или восстанавливается")
            if t is not None and t.is_alive():
                if not self._q_open:
                    raise BrowserError("Браузер завершает работу; повторите команду позже")
                cur = self._current
                if cur is not None and cur.abandoned:
                    raise BrowserError("Chrome занят зависшей операцией; команды не принимаются "
                                       "(см. recover_hung())")
            else:
                self._spawn_locked()
                t = self._thread
            job.thread = t
            self._q.put(job)
        self._await(job, timeout)
        if job.e is not None:
            raise job.e
        return job.r

    def _await(self, job, timeout):
        deadline = None if timeout is None else time.monotonic() + timeout
        while not job.ev.wait(0.25 if deadline is None else max(0, min(0.25, deadline-time.monotonic()))):
            dead = not job.thread.is_alive()
            late = deadline is not None and time.monotonic() >= deadline
            if not (dead or late):
                continue
            with job.lock:
                if job.state == "done":
                    return
                started = job.state == "running"
                if started:
                    job.abandoned = True          # fn уже шла: отменить нельзя
                else:
                    job.state = "cancelled"       # не начата: гарантированно не выполнится
            err = BrowserTimeout("Таймаут операции Chrome (%s)" % ("поток завершился" if dead else
                                 "%.0f c" % timeout) + ("; исход неизвестен, НЕ повторяйте вслепую"
                                 if started else "; действие не выполнено"))
            err.maybe_executed = started
            raise err

    def close(self):
        with self._start_lock:
            t = self._thread
            if t is None or not t.is_alive() or self._closing or self._recovering:
                return
            if self._q_open:
                self._q_open = False
                self._q.put(None)
            if threading.current_thread() is t:
                return
            self._closing = True
        try:
            t.join(self.CLOSE_JOIN)
            if t.is_alive():
                self.log("Chrome: таймаут закрытия; закрываю только Chrome агента")
                self._kill_agent_chrome()
                t.join(5)
                if t.is_alive():
                    self.log("Chrome: рабочий поток завис; нужен перезапуск программы")
        finally:
            with self._start_lock:
                self._closing = False

    def recover_hung(self):
        """Explicit recovery, never automatically retry an action of unknown outcome."""
        with self._start_lock:
            if self._closing or self._recovering:
                raise BrowserError("Chrome уже завершает работу или восстанавливается")
            self._recovering = True
        try:
            return self._kill_agent_chrome()
        finally:
            with self._start_lock:
                self._recovering = False

    def _kill_agent_chrome(self):
        try:
            import psutil
        except ImportError:
            self.log("Chrome: нет psutil — принудительное закрытие недоступно")
            return 0
        norm = lambda p: os.path.normcase(os.path.realpath(os.path.abspath(p.strip('"'))))
        if not self.profile_dir:
            return 0
        mine, n = norm(self.profile_dir), 0
        try:
            kids = psutil.Process().children(recursive=True)   # только потомки этой программы
        except psutil.Error:
            return 0
        for p in kids:
            try:
                if p.name().lower() not in ("chrome.exe", "chrome", "chromium", "chromium.exe", "google-chrome", "google-chrome-stable"):
                    continue
                for a in p.cmdline():
                    if a.startswith("--user-data-dir=") and norm(a.split("=", 1)[1]) == mine:
                        p.kill(); n += 1
                        break
            except psutil.Error:
                pass
        return n

    # ---------- контекст (только в рабочем потоке) ----------
    def _context_closed(self, ctx):
        if self._ctx is ctx:
            self.log('Chrome: контекст закрыт; устаревшие вкладки сброшены')
            self._ctx = None
            self._pages = {}
            self._manual_blockers = {}
            self._initial_blank = None

    def _ensure_ctx(self):
        if self._ctx is not None:
            old = self._ctx
            try:
                _ = self._ctx.pages                              # локальный кэш: смерть Chrome не видит
                self._ctx.cookies("http://127.0.0.1/")           # реальный round-trip к браузеру
                return self._ctx
            except Exception as e:
                self.log(f'Chrome: контекст недоступен: {type(e).__name__}: {e}')
                self._context_closed(old)
                try:
                    old.close()
                except Exception:
                    pass
                pw, self._pw = self._pw, None
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass
        try:
            from playwright.sync_api import sync_playwright
            if self._pw is None:
                self._pw = sync_playwright().start()
            ctx = self._pw.chromium.launch_persistent_context(
                self.profile_dir, channel="chrome", headless=False, no_viewport=True,
                chromium_sandbox=True, args=["--start-maximized"])
            try:
                ctx.on("close", lambda *_: self._context_closed(ctx))
                pages = ctx.pages
                blank = pages[0] if len(pages) == 1 and pages[0].url == "about:blank" else None
            except BaseException:
                try:
                    ctx.close()                                   # не оставляем осиротевший Chrome
                except Exception:
                    pass
                raise
            self._ctx, self._pages, self._manual_blockers, self._initial_blank = ctx, {}, {}, blank
            self.log('Chrome: создан новый контекст агента')
            return ctx
        except Exception as e:
            self.log(f'Chrome launch: {type(e).__name__}: {e}')
            pw, self._pw = self._pw, None                         # следующий запуск — со свежим драйвером
            if pw is not None:
                try:
                    pw.stop()
                except Exception:
                    pass
            raise BrowserError("Не удалось запустить Google Chrome. Установите Chrome и закройте окна Chrome, "
                               "открытые из этой программы.\n" + str(e)[:300]) from e

    def _page_for(self, key):
        ctx = self._ensure_ctx()
        p = self._pages.get(key)
        if p is not None and any(p is x for x in self._manual_blockers.values()):p=None
        if p is None or p.is_closed():
            # Reuse only a blank page known to be ours, never an arbitrary user-created blank tab.
            blank=self._initial_blank
            self._initial_blank=None
            if key=='_research' and blank is None:
                home=self._pages.get('_agent_home')
                if home is not None and not home.is_closed() and home.url=='about:blank' and not any(home is x for x in self._manual_blockers.values()):
                    blank=self._pages.pop('_agent_home')
            p=blank if blank is not None and not blank.is_closed() and blank.url=='about:blank' else ctx.new_page()
            self._pages[key] = p
            p.on("crash",lambda *_:self.log("Chrome: сбой вкладки "+key))
        return p

    def show_agent_page(self, name):
        return self._call(self._show_agent_page, name)

    def _show_agent_page(self, name):
        for p in reversed(list(self._manual_blockers.values())):
            if not p.is_closed():
                p.bring_to_front();return
        for key in ('_research','_source','_search'):
            p=self._pages.get(key)
            if p is not None and not p.is_closed():
                p.bring_to_front();return
        p=self._page_for('_agent_home')
        if p.url=='about:blank':
            p.evaluate("name => { document.title = 'LocalAgent — '+name; document.body.textContent = 'LocalAgent — '+name; }",name)
        p.bring_to_front()

    # ------------------------------------------------------------ HUD-статус в окне Chrome
    def set_hud(self, text, pct=None, eta=None, open_if_needed=False):
        if text:
            self.status(text + (f" · {pct:.1f}%" if pct is not None else "") + (f" · Осталось: {eta}" if eta else ""))

    def clear_hud(self):
        pass

    def _apply_hud(self, payload, open_if_needed=False):
        if payload:
            self.set_hud(payload.get("text"), payload.get("pct"), payload.get("eta"))

    def _reapply_hud(self, page):
        pass

    # ------------------------------------------------------------ вспомогательное
    @staticmethod
    def _body_text(page):
        try:
            return page.inner_text("body", timeout=5000)
        except Exception:
            return ""

    def _settle(self, page, extra=1.5):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=2500)
        except Exception:
            pass
        time.sleep(extra)
        self._cookie_dialog(page)
        self._reapply_hud(page)

    @staticmethod
    def _visible(page, sels):
        for s in sels or []:
            try:
                el = page.query_selector(s)
                if el and el.is_visible():
                    return el
            except Exception:
                pass
        return None

    def _find(self, page, sels, timeout_ms):
        end = time.time() + timeout_ms / 1000
        while time.time() < end:
            el = self._visible(page, sels)
            if el:
                return el
            time.sleep(0.5)
        return None

    def _clear_blockers(self, page, cfg, check_login=True):
        for _ in range(3):
            if self._cookie_dialog(page):
                self._settle(page, .2)
            reason = looks_blocked(page.title(), page.url, self._body_text(page),
                                   login_visible=bool(self._visible(page, cfg.get("login"))) if check_login else False,
                                   check_login=check_login)
            if not reason and self._consent_pending(page):reason="cookie-диалог не закрыт"
            if not reason:
                return True
            self.log(f"{cfg['name']}: {reason}")
            try:page.bring_to_front()
            except Exception:pass
            if not self.ask_human(f"{cfg['name']}: {reason}.\n\nРешите это в окне Chrome (войдите / пройдите проверку), "
                                  f"затем нажмите «Да».\n«Нет» — пропустить {cfg['name']}."):
                return False
            self._settle(page, 1.0)
        return False

    # ------------------------------------------------------------ вопрос веб-ИИ
    def ask_site(self, key, prompt, files=None, timeout=240, assistant_only=False, stop=None):
        return self._call_to(max(600, float(timeout)+300), self._ask_site, key, prompt, files, timeout, assistant_only, stop)

    def _ask_site(self, key, prompt, files, timeout, assistant_only=False, stop=None):
        if stop and stop():
            return None
        cfg = dict(self.sites[key])
        if assistant_only:
            # Generic containers may include the user's own message or the UI.
            broad = {"div.message-bubble", "div.markdown", ".prose", "div[data-is-streaming]"}
            cfg["answer"] = [x for x in cfg.get("answer", []) if x not in broad]
        page = self._page_for(key)
        page.bring_to_front()
        page.goto(cfg["url"], wait_until="domcontentloaded", timeout=60000)
        self._settle(page)
        if not self._clear_blockers(page, cfg) or (stop and stop()):
            return None
        inp = None
        for _ in range(3):
            if stop and stop():
                return None
            inp = self._find(page, cfg["input"], 15000)
            if inp:
                break
            if not self.ask_human(f"{cfg['name']}: не нахожу поле ввода.\n"
                                  f"Подготовьте чат в окне Chrome и нажмите «Да». «Нет» — пропустить {cfg['name']}."):
                return None
            self._settle(page, 1.0)
        if not inp or (stop and stop()):
            return None
        before = self._body_text(page)
        n_before = self._count_answers(page, cfg)
        previous_answer = self._read_answer(page, cfg, "", before, assistant_only)
        if files:
            self._upload(page, files)
        try:
            inp.click()
            inp.fill(prompt)
        except Exception:
            page.keyboard.insert_text(prompt)
        if stop and stop():
            return None
        page.keyboard.press("Enter")
        return self._wait_answer(page, cfg, prompt, before, n_before, timeout, previous_answer, assistant_only, stop)

    @staticmethod
    def _count_answers(page, cfg):
        for s in cfg.get("answer", []):
            try:
                n = len(page.query_selector_all(s))
                if n:
                    return n
            except Exception:
                pass
        return 0

    def _read_answer(self, page, cfg, prompt, before, assistant_only=False):
        echo = prompt.strip()[:40]
        for selector in cfg.get("answer", []):
            try:
                els = page.query_selector_all(selector)
                if els:
                    el = els[-1]
                    if assistant_only and not el.is_visible():
                        continue
                    t = el.inner_text().strip()
                    if assistant_only:
                        # Exact echo, not a prefix: a valid answer may repeat the question.
                        if t and (not prompt or " ".join(t.split()) != " ".join(prompt.split())):
                            return t
                    elif t and not (echo and t.startswith(echo)):
                        return t
            except Exception:
                pass
        if assistant_only:
            return ""  # Never confuse page body, input, or navigation with an AI answer.
        extra = new_lines(before, self._body_text(page))
        return extra if len(extra) > len(prompt) + 20 else ""

    def _with_answer_links(self, page, cfg, answer):
        urls = []
        for selector in cfg.get("answer", []):
            try:
                els = page.query_selector_all(selector)
                if not els or els[-1].inner_text().strip() != answer:
                    continue
                for anchor in els[-1].query_selector_all("a[href]"):
                    if not anchor.is_visible():
                        continue
                    href = anchor.get_attribute("href") or ""
                    url = urllib.parse.urljoin(page.url, href)
                    u = urllib.parse.urlsplit(url)
                    if u.scheme in ("http", "https") and u.netloc and url not in urls and url not in answer:
                        urls.append(url)
                    if len(urls) >= 20:
                        break
                break
            except Exception:
                continue
        if urls:
            answer += "\n\nСсылки из ответа (не проверены LocalAgent):\n- " + "\n- ".join(urls)
        return answer

    def _wait_answer(self, page, cfg, prompt, before, n_before, timeout, previous_answer="", assistant_only=False, stop=None):
        t0 = time.time()
        sent = t0
        last, last_change, last_check = "", t0, t0
        while time.time() - t0 < timeout:
            if stop and stop():
                return None
            time.sleep(1)
            if stop and stop():
                return None
            elapsed = time.time() - t0
            pct = min(95.0, (elapsed / max(timeout, 1)) * 100.0)
            rem = max(0, int(timeout - elapsed))
            label = "Независимый вопрос" if assistant_only else "Проверка фактов"
            self._apply_hud({"text": f"{label}: жду ответ от {cfg['name']}…", "pct": pct, "eta": f"до {rem}с"}, False)
            text = self._read_answer(page, cfg, prompt, before, assistant_only)
            if text == previous_answer and self._count_answers(page, cfg) <= n_before:
                text = ""
            if text != last:
                last, last_change = text, time.time()
            busy = bool(self._visible(page, cfg.get("stop")))
            if last and not busy and time.time() - last_change >= 5 and time.time() - sent >= 4:
                return self._with_answer_links(page, cfg, last) if assistant_only else last
            if time.time() - last_check > 6:
                last_check = time.time()
                reason = looks_blocked(page.title(), page.url, self._body_text(page), check_login=False)
                if reason:
                    if not self.ask_human(f"{cfg['name']}: {reason}.\nРешите в окне Chrome и нажмите «Да», «Нет» — пропустить."):
                        return None
                    t0 = time.time()
        if assistant_only:
            # An unfinished stream or a missing assistant selector is not a completed reply.
            self.log(f"{cfg['name']}: завершённый ответ не подтверждён за {timeout} с")
            return None
        if last:
            return last
        if hit_limit(self._body_text(page), cfg.get("limit_markers")):
            self.ask_human(f"{cfg['name']}: похоже, достигнут лимит подписки. {cfg['name']} будет пропущен в этой проверке.")
        else:
            self.ask_human(f"{cfg['name']}: ответ не получен за {timeout} с. {cfg['name']} будет пропущен.")
        return None

    @staticmethod
    def _upload(page, files):
        try:
            el = page.query_selector("input[type=file]")
            if el:
                el.set_input_files(files)
                time.sleep(3)
        except Exception:
            pass

    # ------------------------------------------------------------ интернет
    def begin_research(self):
        return self._call(self._begin_research)

    def _begin_research(self):
        self._manual_blockers={u:p for u,p in self._manual_blockers.items() if not p.is_closed()}
        self._search_rotation=0

    def _note_blocker(self,page,reason):
        url=page.url
        if url not in self._manual_blockers and len(self._manual_blockers)<2:
            self._manual_blockers[url]=page
            self.status(reason+" — "+url[:160]+". Вкладка сохранена для ручной проверки.")
        else:
            self.status(reason+" — "+url[:160]+". Продолжаю по другим источникам.")
        return reason

    def web_search(self, query, n=5):
        return self._call_to(180, self._multi_search, [query], n, None)

    def search_batch(self, queries, n, stop=None):
        return self._call_to(max(120, 25 * len(queries) * len(search_selection(self.search_engine, self.search_selected)) + 30), self._multi_search, queries, n, stop)

    def _navigate_batch(self, jobs, timeout, reader, stop):
        # One owned research tab; no closing the last tab on cleanup failure.
        results={};self._navigation_errors={}
        for key,url,meta in jobs:
            if stop and stop():break
            deadline=time.monotonic()+timeout
            self.status('Открываю: '+url[:160])
            page=None; retired_page=None; context_failure=False
            for retry in range(2):
                if stop and stop():break
                try:
                    page=self._page_for('_research')
                    if retired_page is not None and retired_page is not page and not any(retired_page is x for x in self._manual_blockers.values()):
                        try:
                            if not retired_page.is_closed():retired_page.close()
                        except Exception as e:self.log(f'Chrome: сбой закрытия старой рабочей вкладки: {e}')
                        retired_page=None
                    self._cookie_attempts.clear()
                    remaining=deadline-time.monotonic()
                    if remaining<=0:break
                    response=page.goto(url,wait_until='domcontentloaded',timeout=max(1,int(remaining*1000)))
                    if response is not None and response.status>=400:
                        reason=looks_blocked(page.title(),page.url,self._body_text(page))
                        message=reason or f'HTTP {response.status}'
                        self._navigation_errors[key]=message
                        if reason and reason.startswith('CAPTCHA'):self._note_blocker(page,reason)
                        self.log(f'{key}: {message}')
                        break
                    while time.monotonic()<deadline and not (stop and stop()):
                        data=reader(page,meta)
                        if data is not None:
                            results[key]=data;break
                        # Let Playwright dispatch navigation and crash events.
                        page.wait_for_timeout(150)
                    if key not in results and not (stop and stop()):
                        if self._consent_pending(page):
                            self._navigation_errors[key]='cookie-диалог не закрыт'
                            self._note_blocker(page,'Cookies: диалог не закрыт')
                        else:
                            self._navigation_errors.setdefault(key,'таймаут / содержимое не получено')
                    break
                except Exception as e:
                    self._navigation_errors[key]=f'{type(e).__name__}: {str(e)[:180]}'
                    self.log(f'Chrome {key}: {type(e).__name__}: {e}')
                    target_gone=(self._ctx is None or 'TargetClosed' in type(e).__name__ or 'has been closed' in str(e) or 'Page crashed' in str(e))
                    try:target_gone=target_gone or (page is not None and page.is_closed())
                    except Exception:target_gone=True
                    context_failure=page is None and (target_gone or isinstance(e,BrowserError))
                    if target_gone and retry==0 and time.monotonic()<deadline and not (stop and stop()):
                        self.status('Chrome: вкладка недоступна, одна попытка восстановления')
                        if page is not None and self._pages.get('_research') is page:
                            self._pages.pop('_research',None);retired_page=page
                        # If creation failed, keep the context reference so _ensure_ctx
                        # can probe and close it on the worker, instead of orphaning it.
                        # Retire a failed owned page only after creating its replacement.
                        # Never close a user tab or kill unrelated Chrome processes.
                        page=None
                        continue
                    break
            if page is not None and not any(page is x for x in self._manual_blockers.values()):
                try:
                    if not page.is_closed():page.goto('about:blank',wait_until='commit',timeout=2500)
                except Exception as e:
                    self.log(f'Chrome: не удалось очистить рабочую вкладку: {type(e).__name__}: {e}')
                    # No page.close(): closing the last tab can shut down persistent Chrome.
            if key in results and not (isinstance(results[key],dict) and results[key].get('error')):
                self.status('Страница обработана: '+url[:120])
            else:
                self.status('Страница недоступна: '+url[:120]+' — '+self._navigation_errors.get(key,'блокировка / нет результата')[:120])
            if context_failure and page is None:
                self.status('Chrome недоступен; останавливаю текущую группу страниц')
                break
        return results

    def _cookie_dialog(self, page):
        """Fast semantic/visual-bounds consent engine; legacy fallback for older interfaces."""
        result=browser_guard.consent_step(page,self.accept_cookies,self._cookie_attempts,self.status,self.log)
        if result is not None:return result
        reject=r"^\s*(?:reject all(?: cookies)?|decline all|only (?:use )?(?:necessary|essential)(?: cookies)?|necessary only|essential only|alle ablehnen|alles ablehnen|nur notwendige(?: cookies)?|nur erforderliche(?: cookies)?|nur essenzielle(?: cookies)?|отклонить (?:все|всё)|отказаться от всех|только необходимые(?: файлы cookie)?|noraidīt visas(?: sīkdatnes)?|noraidīt visu|tikai nepieciešamās(?: sīkdatnes)?)\s*[.!]?\s*$"
        accept=r"^\s*(?:accept(?: all)?(?: cookies)?|allow all(?: cookies)?|agree(?: to all)?|i agree|accept and continue|allow cookies|accept all and continue|alle akzeptieren|alle cookies akzeptieren|alles akzeptieren|akzeptieren|zustimmen|allen zustimmen|ich stimme zu|einverstanden|akzeptieren und weiter|принять(?: все| всё)?(?: файлы cookie)?|принять все cookie|разрешить все|согласиться(?: со всем)?|я согласен|я согласна|согласен|согласна|принять и продолжить|piekrist(?: visām| visam)?|pieņemt(?: visas| visus)?(?: sīkdatnes)?|atļaut visas(?: sīkdatnes)?|apstiprināt visas(?: sīkdatnes)?|piekrītu|piekrist visām sīkdatnēm|agree and continue)\s*[.!]?\s*$"
        known='#onetrust-banner-sdk, #CybotCookiebotDialog, #didomi-notice, #didomi-popup, #cookie-law-info-bar, #cookie-notice, #usercentrics-root, [class*="cookie-banner" i], [class*="cookie-consent" i]'
        generic='[role="dialog"], [aria-modal="true"], dialog, [class*="consent" i], [id*="consent" i], [class*="cookie" i], [id*="cookie" i]'
        cue=re.compile(r'cookie|sīkdatn|куки|файл[ыов ]+cookie|датеншутц|datenschutz|privacy preferences',re.I)
        try:
            consent_host=urllib.parse.urlsplit(page.url).hostname or ''
            google_consent=consent_host.startswith('consent.google.') or (consent_host in ('www.google.de','www.google.com') and '/consent' in page.url)
            for frame in page.frames:
                roots=[frame] if google_consent else [frame.locator(known)]
                if not google_consent:
                    try:roots.append(frame.locator(generic).filter(has_text=cue))
                    except Exception:pass
                for pattern in ([accept,reject] if self.accept_cookies else [reject]):
                    for root in roots:
                        for role in ('button','link'):
                            try:
                                buttons=root.get_by_role(role,name=re.compile(pattern,re.I))
                                for j in range(min(buttons.count(),12)):
                                    btn=buttons.nth(j)
                                    if not btn.is_visible():continue
                                    key=(id(page),page.url,frame.url,j,pattern)
                                    if key in self._cookie_attempts:continue
                                    try:btn.click(timeout=650)
                                    except Exception:continue
                                    self._cookie_attempts.add(key)
                                    self.status('Cookies: '+('согласие по настройке' if pattern==accept else 'только необходимые / отказ'))
                                    return True
                            except Exception:continue
        except Exception as e:self.log('Cookie dialog: '+str(e)[:160])
        return False

    def _consent_pending(self,page):
        """Detect known visible modal/banner blocking reading. Never bypass it."""
        result=browser_guard.consent_pending(page)
        if result is not None:return result
        if 'consent.google.' in (urllib.parse.urlsplit(page.url).hostname or ''):return True
        try:
            for frame in page.frames:
                for sel in ('#onetrust-banner-sdk','#CybotCookiebotDialog','#didomi-notice','#cookie-law-info-bar','#cookie-notice','[class*="cookie-banner" i]','[class*="cookie-consent" i]','[role="dialog"]','[aria-modal="true"]'):
                    loc=frame.locator(sel)
                    for i in range(min(loc.count(),4)):
                        item=loc.nth(i)
                        if item.is_visible() and re.search(r'cookie|sīkdatn|куки|datenschutz',item.inner_text(timeout=300)[:1200],re.I):return True
        except Exception:pass
        return False

    def _multi_search(self, queries, n, stop):
        names = search_selection(self.search_engine, self.search_selected)
        jobs = []
        chosen=queries[:3]
        for qi,q in enumerate(chosen):
            # For three multilingual queries, spread across engines rather than open 18 tabs.
            engines=names if len(chosen)==1 or len(names)<len(chosen) else [name for j,name in enumerate(names) if (j+self._search_rotation)%len(chosen)==qi]
            for name in engines:
                if name not in SEARCH_ENGINES: continue
                base,selector = SEARCH_ENGINES[name]
                jobs.append((f'_search_{qi}_{name}',base+urllib.parse.quote_plus(q),(name,selector)))
        if not jobs: return []
        self._search_rotation+=1
        self.status('Последовательный поиск: '+', '.join(names)+f' ({len(jobs)} запросов, одна рабочая вкладка)')
        def read(page, meta):
            name,sel = meta
            if page.url == 'about:blank': return None
            data = page.evaluate("""sel => ({title:document.title, text:(document.body?.innerText||'').slice(0,800), raw:[...document.querySelectorAll(sel)].map(e=>({title:(e.querySelector('h3')||e).innerText,href:e.href}))})""",sel)
            reason=looks_blocked(data['title'],page.url,data['text'],check_login=False)
            if reason:
                self._note_blocker(page,reason);return []
            if self._cookie_dialog(page) or self._consent_pending(page): return None
            if 'consent.google' in page.url:return None
            rows = normalize_results(data['raw'],name,n)
            return [dict(r,engine=name) for r in rows] if rows else None
        result = self._navigate_batch(jobs,12,read,stop)
        self.status('Поисковики с результатами: '+str(sum(bool(x) for x in result.values()))+'/'+str(len(jobs)))
        return merge_search_results([result.get(key,[]) for key,_,_ in jobs],n)

    def fetch_batch(self, urls, max_chars=8000, stop=None):
        return self._call_to(max(120, 30 * len(urls) + 30), self._fetch_batch, urls, max_chars, stop)

    def _fetch_batch(self, urls, max_chars, stop):
        jobs = [(f'_source_{i}',url,url) for i,url in enumerate(urls)]
        def read(page,url):
            if page.url == 'about:blank': return None
            data = page.evaluate("""() => ({title:document.title, text:(document.body?.innerText||'').slice(0,800),ready:document.readyState})""")
            initial_reason=looks_blocked(data['title'],page.url,data['text'],check_login=False)
            if initial_reason:return {'url':url,'error':self._note_blocker(page,initial_reason)}
            if self._cookie_dialog(page) or self._consent_pending(page): return None
            host=(urllib.parse.urlsplit(page.url).hostname or '').lower()
            social=host in ('facebook.com','instagram.com') or host.endswith(('.facebook.com','.instagram.com'))
            login_visible=False
            if social:
                try:login_visible=page.locator('input[type=password]').first.is_visible()
                except Exception:pass
            reason=looks_blocked(data['title'],page.url,data['text'],login_visible=login_visible)
            if reason:return {'url':url,'error':self._note_blocker(page,reason)}
            if data['ready']=='loading' or len(data['text'])<200:return None
            d=page.evaluate(_EXTRACT_JS)
            text=re.sub(r'\n{3,}', '\n\n',d.get('text','')).strip()
            if len(text)<200:return None
            return {'url':url,'title':d.get('title',''),'text':text[:max_chars],'date':parse_date(d.get('date')),'error':None}
        result=self._navigate_batch(jobs,15,read,stop)
        return [result.get(key,{'url':url,'error':getattr(self,'_navigation_errors',{}).get(key,'нет данных / таймаут')}) for key,url,_ in jobs]


    def _web_search(self, query, n):
        return self._multi_search([query],n,None)

    def fetch_page(self, url, max_chars=12000):
        return self._call(self._fetch_page, url, max_chars)

    def _fetch_page(self, url, max_chars):
        return self._fetch_batch([url],max_chars,None)[0]

    def open_sites(self, keys):
        return self._call_to(max(120, 80 * len(keys) + 30), self._open_sites, keys)

    def _open_sites(self, keys):
        for k in keys:
            p = self._page_for(k)
            try:
                p.goto(self.sites[k]["url"], wait_until="domcontentloaded", timeout=60000)
                self._cookie_dialog(p)
            except Exception:
                pass
        return True

    def probe(self, keys):
        return self._call_to(max(120, 80 * len(keys) + 30), self._probe, keys)

    def _probe(self, keys):
        res = {}
        total = max(len(keys), 1)
        for idx, k in enumerate(keys, 1):
            cfg = self.sites[k]
            self._apply_hud({"text": f"Диагностика входа: {cfg['name']} ({idx}/{total})",
                             "pct": 100.0 * idx / total, "eta": f"~{(total - idx + 1) * 4}с"}, False)
            try:
                p = self._page_for(k)
                p.goto(cfg["url"], wait_until="domcontentloaded", timeout=60000)
                self._settle(p)
                reason = looks_blocked(p.title(), p.url, self._body_text(p),
                                       login_visible=bool(self._visible(p, cfg.get("login"))))
                if reason:
                    res[k] = reason
                elif not self._find(p, cfg["input"], 8000):
                    res[k] = "поле ввода не найдено (вёрстка?) — поправьте sites.json"
                else:
                    res[k] = "ok"
            except Exception as e:
                res[k] = "ошибка: " + str(e)[:120]
        self._apply_hud(None, False)
        return res
