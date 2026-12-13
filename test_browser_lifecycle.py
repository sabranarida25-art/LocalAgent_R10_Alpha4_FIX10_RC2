import queue, sys, threading, time, types
from unittest import mock
import pytest
from browser import Browser, BrowserError, BrowserTimeout


def make():
    b = Browser.__new__(Browser)             # без тяжёлого __init__
    b._q = queue.Queue(); b._thread = None; b._start_lock = threading.Lock()
    b._ctx = b._pw = b._initial_blank = None; b._pages = {}; b._manual_blockers = {}
    b.profile_dir = r"C:\tmp\agent-profile"; b.logs = []; b.log = b.logs.append
    b.CLOSE_JOIN = 1.0
    return b


def workers():
    return [t for t in threading.enumerate() if t.name == "browser-worker"]


@pytest.fixture(autouse=True)
def _no_leaks():
    yield
    deadline = time.time() + 3
    while workers() and time.time() < deadline:
        time.sleep(0.05)
    assert not workers(), "утёк рабочий поток"


def test_basic_roundtrip_and_error_propagation():
    b = make()
    assert b._call(lambda x: x * 2, 21) == 42
    with pytest.raises(ZeroDivisionError):
        b._call(lambda: 1 / 0)
    b.close()


def test_reentrant_call_from_worker_does_not_deadlock():
    b = make()
    assert b._call(lambda: b._call(lambda: "in")) == "in"
    b.close()


def test_timeout_on_running_job_is_not_retried_and_fast_fails_followers():
    b = make(); gate = threading.Event(); runs = []
    def irreversible():
        runs.append(1); gate.wait(10); return "late"
    with pytest.raises(BrowserTimeout) as ei:
        b._call_to(0.3, irreversible)
    assert ei.value.maybe_executed is True
    t0 = time.time()
    with pytest.raises(BrowserError):               # не встаёт в очередь за зависшим
        b._call_to(5, lambda: "x")
    assert time.time() - t0 < 1
    gate.set()                                      # «Chrome ожил»
    time.sleep(0.5)
    assert b._call(lambda: "ok") == "ok"            # поток тот же, жив, принял новое
    assert runs == [1]                              # irreversible() выполнена ровно один раз
    assert any("отброшен" in m for m in b.logs)
    b.close()


def test_timeout_on_queued_job_cancels_it_without_execution():
    b = make(); gate = threading.Event(); ran = []
    t = threading.Thread(target=lambda: b._call_to(None, lambda: gate.wait(10)), daemon=True)
    t.start(); time.sleep(0.2)                      # поток занят
    with pytest.raises(BrowserTimeout) as ei:
        b._call_to(0.3, lambda: ran.append(1))
    assert ei.value.maybe_executed is False
    gate.set(); t.join(3)
    assert b._call(lambda: "next") == "next"
    assert ran == []                                # отменённое задание не выполнилось
    b.close()


def test_close_vs_submit_race_never_hangs():
    for _ in range(30):
        b = make(); results, start = [], threading.Barrier(9)
        def client():
            start.wait()
            try:
                results.append(b._call_to(5, lambda: "r"))
            except BrowserError as e:
                results.append(type(e).__name__)
        ts = [threading.Thread(target=client) for _ in range(8)]
        for t in ts: t.start()
        start.wait(); b.close()
        for t in ts:
            t.join(6); assert not t.is_alive(), "ev.wait завис"
        assert len(results) == 8
        b.close()


def test_no_second_thread_while_old_one_is_cleaning_up():
    b = make(); gate = threading.Event()
    ctx = mock.Mock(); ctx.close.side_effect = lambda: gate.wait(10)
    b._call(lambda: setattr(b, "_ctx", ctx))
    threading.Thread(target=b.close, daemon=True).start()
    time.sleep(0.3)                                 # поток внутри ctx.close()
    with pytest.raises(BrowserError):
        b._call(lambda: "x")
    assert len(workers()) == 1
    gate.set(); time.sleep(0.5)
    assert b._call(lambda: "again") == "again"      # после смерти старого — новое поколение
    b.close()


def test_close_kills_agent_chrome_when_worker_is_stuck():
    b = make(); gate = threading.Event()
    b._kill_agent_chrome = mock.Mock(side_effect=lambda: gate.set())   # «убитый Chrome» будит поток
    threading.Thread(target=lambda: _swallow(b._call_to, None, lambda: gate.wait(30)), daemon=True).start()
    time.sleep(0.2)
    b.close()
    b._kill_agent_chrome.assert_called_once()


def test_drain_fails_pending_jobs():
    from browser import _Job
    b = make(); q = queue.Queue(); j = _Job(lambda: 1, ())
    q.put(j); q.put(None)
    b._drain(q, "stopped")
    assert j.ev.is_set() and isinstance(j.e, BrowserError)


def _swallow(f, *a):
    try: f(*a)
    except Exception: pass


def _fake_playwright(monkeypatch, launch):
    pw = types.SimpleNamespace(chromium=types.SimpleNamespace(launch_persistent_context=launch),
                               stop=mock.Mock())
    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: types.SimpleNamespace(start=lambda: pw)
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)
    return pw


def _ctx(alive=True):
    c = mock.Mock(); c.pages = []
    if not alive:
        c.cookies.side_effect = RuntimeError("Target closed")
    return c


def test_ensure_ctx_detects_dead_chrome_and_relaunches(monkeypatch):
    b = make(); dead, fresh = _ctx(False), _ctx()
    _fake_playwright(monkeypatch, mock.Mock(return_value=fresh))
    b._ctx = dead
    assert b._ensure_ctx() is fresh


def test_ensure_ctx_launch_failure_resets_driver(monkeypatch):
    b = make()
    pw = _fake_playwright(monkeypatch, mock.Mock(side_effect=RuntimeError("boom")))
    with pytest.raises(BrowserError):
        b._ensure_ctx()
    pw.stop.assert_called_once(); assert b._pw is None


def test_ensure_ctx_closes_ctx_if_setup_fails(monkeypatch):
    b = make(); c = _ctx(); c.on.side_effect = RuntimeError("x")
    _fake_playwright(monkeypatch, mock.Mock(return_value=c))
    with pytest.raises(BrowserError):
        b._ensure_ctx()
    c.close.assert_called_once(); assert b._ctx is None


def test_queued_follower_after_unknown_outcome_is_not_run():
    b = make(); started = threading.Event(); release = threading.Event(); errors = []; ran = []
    def hung():
        started.set(); release.wait(5)
    def caller():
        try: b._call_to(.4, hung)
        except BrowserTimeout as e: errors.append(e)
    def follower():
        try: b._call_to(4, lambda: ran.append(1))
        except BrowserError as e: errors.append(e)
    t = threading.Thread(target=caller); t.start(); assert started.wait(1)
    f = threading.Thread(target=follower); f.start()
    deadline = time.monotonic() + 1
    while b._q.empty() and time.monotonic() < deadline: time.sleep(.005)
    assert not b._q.empty()
    t.join(2); assert not t.is_alive() and errors[0].maybe_executed
    release.set(); f.join(2); assert not f.is_alive()
    assert len(errors) == 2 and isinstance(errors[1], BrowserError) and not ran
    assert b._call(lambda: 'ok') == 'ok'; b.close()


def test_close_cannot_kill_new_generation(monkeypatch):
    b = make(); gate = threading.Event(); running = threading.Event(); killing = threading.Event(); finish = threading.Event()
    b.CLOSE_JOIN = .05
    def fn(): running.set(); gate.wait(5)
    def kill():
        killing.set(); gate.set(); finish.wait(5)
    monkeypatch.setattr(b, '_kill_agent_chrome', kill)
    client = threading.Thread(target=lambda: b._call(fn)); client.start(); assert running.wait(1)
    closer = threading.Thread(target=b.close); closer.start(); assert killing.wait(1)
    client.join(2); b._thread.join(2); assert not b._thread.is_alive()
    try:
        with pytest.raises(BrowserError): b._call(lambda: 'must not start')
    finally:
        finish.set(); closer.join(2)
    assert b._call(lambda: 'new generation') == 'new generation'; b.close()


def test_recovery_process_scope(monkeypatch, tmp_path):
    import psutil
    b = make(); b.profile_dir = str(tmp_path / 'agent-profile')
    def child(name, profile):
        c = mock.Mock(); c.name.return_value = name; c.cmdline.return_value = [name, '--user-data-dir=' + profile]; return c
    own = child('chrome.exe', b.profile_dir)
    personal = child('chrome.exe', str(tmp_path / 'personal'))
    other = child('other.exe', b.profile_dir)
    monkeypatch.setattr(psutil, 'Process', lambda: types.SimpleNamespace(children=lambda recursive: [own, personal, other]))
    assert b.recover_hung() == 1
    own.kill.assert_called_once(); personal.kill.assert_not_called(); other.kill.assert_not_called()


def test_external_ai_budget_preserves_configured_wait_and_manual_window():
    b = make(); b._call_to = mock.Mock(return_value='answer')
    assert b.ask_site('claude', 'test', timeout=240) == 'answer'
    assert b._call_to.call_args.args[0] >= 240 + 180
    b.ask_site('claude', 'test', timeout=900)
    assert b._call_to.call_args.args[0] >= 900 + 180


def test_real_persistent_context_recovery(monkeypatch, tmp_path):
    import os, shutil
    import playwright.sync_api as api
    real_factory = api.sync_playwright
    exe = shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
    class Factory:
        def start(self):
            pw = real_factory().start()
            def launch(profile, **kwargs):
                # Same persistent context and driver, only headless and system browser substituted.
                kwargs['headless'] = True
                assert kwargs.get('chromium_sandbox') is True
                # Linux root in CI cannot run Chromium sandbox; fixture only.
                if hasattr(os,'geteuid') and os.geteuid()==0: kwargs['chromium_sandbox']=False
                if exe:
                    kwargs.pop('channel', None); kwargs['executable_path'] = exe
                return pw.chromium.launch_persistent_context(profile, **kwargs)
            return types.SimpleNamespace(chromium=types.SimpleNamespace(launch_persistent_context=launch), stop=pw.stop)
    monkeypatch.setattr(api, 'sync_playwright', Factory)
    b = Browser(lambda _: False, profile_dir=str(tmp_path / 'profile'), log=lambda _: None)
    try:
        try: b._call(b._ensure_ctx)
        except BrowserError as e:
            if os.getenv('REQUIRE_BROWSER_TEST') == '1': raise
            pytest.skip('Browser unavailable: ' + str(e)[:160])
        def first():
            ctx = b._ensure_ctx(); page = ctx.new_page(); page.set_content('<title>first</title>')
            assert page.title() == 'first'
            ctx.close()
            # Emulate an event that did not invalidate our cached reference.
            b._ctx = ctx
        b._call(first)
        def second():
            ctx = b._ensure_ctx(); page = ctx.new_page(); page.set_content('<title>second</title>')
            return page.title()
        assert b._call(second) == 'second'
    finally: b.close()
