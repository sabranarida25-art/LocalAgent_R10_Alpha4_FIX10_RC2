"""Lazy, authenticated loopback SearXNG process; no Docker, browser or console."""
import atexit
import copy
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

import httpx

WEB_ENGINES = 'google,bing,duckduckgo,brave,mojeek,startpage'


class SearchError(RuntimeError):
    pass


class SearchService:
    def __init__(self, bundle=None, logger=None, startup_timeout=45):
        self.bundle = Path(bundle) if bundle is not None else Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / 'searx_bundle'
        self.bundle = self.bundle.resolve()
        self.log = logger or (lambda msg: None)
        self.startup_timeout = max(1.0, float(startup_timeout))
        self.lock = threading.RLock()
        self.proc = None
        self.tmp = None
        self.base = None
        self.token = None
        self.retry_after = 0.0
        self.closed = False
        self.closing = threading.Event()
        self.client = httpx.Client(timeout=httpx.Timeout(10, connect=2), trust_env=False, follow_redirects=False)
        self.cache = {}

    def _command(self, ready, config):
        exe = self.bundle / 'python' / 'python.exe'
        worker = self.bundle / 'searx_worker.py'
        if not exe.is_file() or not worker.is_file():
            raise SearchError('Встроенный SearXNG не собран (prepare_searx.py)')
        return [str(exe), '-B', str(worker), '--ready', str(ready), '--config', str(config)]

    def _stop_locked(self):
        p, self.proc = self.proc, None
        self.base = None
        self.token = None
        if p is not None:
            if p.stdin and not p.stdin.closed:
                try: p.stdin.close()
                except OSError: pass
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.terminate()
                try: p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill(); p.wait(timeout=2)
        if self.tmp is not None:
            try:self.tmp.cleanup()
            except OSError as e:self.log("SearXNG temporary files: "+str(e)[:160])
            self.tmp = None

    def start(self):
        with self.lock:
            if self.closed or self.closing.is_set(): raise SearchError('SearXNG остановлен')
            if self.proc is not None and self.proc.poll() is None and self.base:
                return self.base, self.token
            if time.monotonic() < self.retry_after:
                raise SearchError('SearXNG временно недоступен, включён резерв DDGS')
            self._stop_locked()
            self.tmp = tempfile.TemporaryDirectory(prefix='localagent-searx-')
            root = Path(self.tmp.name)
            ready = root / 'ready.json'
            self.token = secrets.token_urlsafe(32)
            env = dict(os.environ)
            for k in list(env):
                if k.startswith('SEARXNG_') or k in ('PYTHONHOME','PYTHONPATH','VIRTUAL_ENV'):
                    env.pop(k, None)
            env.update(LOCALAGENT_SEARCH_TOKEN=self.token, TEMP=str(root), TMP=str(root), TMPDIR=str(root), PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
            try:
                cmd = self._command(ready, self.bundle / 'settings.yml')
                with (root / 'server.log').open('wb') as out:
                    # PyInstaller documents the inherited DLL search directory issue on Windows.
                    # Both runtimes are built from the same Python; restore the parent directory after spawn.
                    meipass = getattr(sys, '_MEIPASS', None)
                    dll = None
                    if sys.platform == 'win32' and meipass:
                        import ctypes
                        dll = ctypes.windll.kernel32.SetDllDirectoryW
                        dll.argtypes = [ctypes.c_wchar_p]
                        dll(None)
                    try:
                        self.proc = subprocess.Popen(cmd, cwd=str(self.bundle), env=env, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    finally:
                        if dll is not None:dll(str(meipass))
                try:
                    from winjob import contain
                    contain(self.proc)
                except Exception as e:self.log('SearXNG Job Object: '+str(e)[:160])
                end = time.monotonic() + self.startup_timeout
                last_probe = None
                while time.monotonic() < end:
                    if self.closing.is_set(): raise SearchError('Остановка SearXNG')
                    if self.proc.poll() is not None: raise SearchError(f'Дочерний сервер завершился (код {self.proc.returncode})')
                    if ready.exists():
                        port = int(json.loads(ready.read_text(encoding='utf-8'))['port'])
                        if not 1 <= port <= 65535: raise SearchError('Неверный порт SearXNG')
                        base = f'http://127.0.0.1:{port}'
                        try:
                            response = self.client.get(base+'/healthz', headers={'X-LocalAgent-Token':self.token}, timeout=min(2, max(.1, end-time.monotonic())))
                            response.raise_for_status()
                        except httpx.HTTPError as e:
                            last_probe = str(e)
                        else:
                            self.base = base
                            self.log('SearXNG Native: готов (скрытый локальный процесс)')
                            return self.base, self.token
                    time.sleep(.10)
                raise SearchError('Превышено время запуска SearXNG' + (': '+last_probe if last_probe else ''))
            except Exception as exc:
                tail = ''
                try: tail = (root / 'server.log').read_bytes()[-12000:].decode('utf-8','replace')
                except OSError: pass
                self.log(f'SearXNG Native: {exc}; {tail}')
                self._stop_locked()
                self.retry_after = time.monotonic() + 60
                raise SearchError(str(exc) + ('\n'+tail if tail else '')) from exc

    def search(self, query, engines=WEB_ENGINES, language='auto'):
        key = (query, engines, language)
        now = time.monotonic()
        with self.lock:
            if self.closed or self.closing.is_set(): raise SearchError('SearXNG остановлен')
            cached = self.cache.get(key)
            if cached and now-cached[0] < 180:
                return copy.deepcopy(cached[1])
        base, token = self.start()
        try:
            r = self.client.get(base+'/search', params={'q':query,'format':'json','engines':engines,'language':language}, headers={'X-LocalAgent-Token':token})
        except (httpx.ConnectError,httpx.RemoteProtocolError) as exc:
            with self.lock:
                if self.base==base:self._stop_locked();self.retry_after=time.monotonic()+2
            raise SearchError('Сбой соединения с SearXNG') from exc
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, dict) or not isinstance(data.get('results'), list):
            raise SearchError('Некорректный JSON SearXNG')
        if data.get('results') or data.get('answers'):
            with self.lock:
                if not self.closed:
                    self.cache[key] = (time.monotonic(), copy.deepcopy(data))
                if len(self.cache) > 128: self.cache.pop(next(iter(self.cache)))
        return data

    def close(self):
        self.closing.set()
        with self.lock:
            if self.closed: return
            self.closed = True
            self._stop_locked()
            self.cache.clear()
            self.client.close()


_default = None
_default_lock = threading.Lock()


def service(logger=None):
    global _default
    with _default_lock:
        if _default is None:
            _default = SearchService(logger=logger)
            atexit.register(_default.close)
        return _default


def shutdown():
    with _default_lock:
        if _default is not None: _default.close()
