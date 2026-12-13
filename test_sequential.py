"""R9.9 regressions: one research tab, explicit model selection, continuation, cookie policy."""
import shutil, os
from unittest.mock import Mock, patch
from agent import Agent
from browser import Browser
from browser_guard import choose_candidate
from urllib.parse import quote

assert choose_candidate([{'label':'Allow all cookies on this browser','scope':True}],True)
assert not choose_candidate([{'label':'Allow all cookies on this browser','scope':True}],False)
assert choose_candidate([{'label':'Decline optional cookies','scope':True}],False)
assert not choose_candidate([{'label':'Allow all cookies on this browser','scope':False}],True)
llm=Mock();llm.active_role='text';llm.active_context=8192;llm.estimate_prompt_tokens.return_value=1000;llm.last_finish_reason='stop';llm.chat_stream.return_value=iter(['1687'])
m=Mock();m.search.return_value=[]
a=Agent(llm,Mock(),m,{'system':'test','model_switch_mode':'auto','thinking':False})
with patch('model_status.specialist_status',return_value=(True,'fixture',True)):
    assert ''.join(a.answer([], 'Сколько деталей за смену?',use_web=False))=='1687'
    assert llm.ensure_role.call_args.args[0]=='text'
    assert llm.chat_stream.call_args.kwargs['thinking'] is False
llm.chat_stream.return_value=iter(['Ответ'])
a.S['model_switch_mode']='text'
with patch('model_status.specialist_status',return_value=(True,'fixture',True)):
    assert ''.join(a.answer([], 'Сколько деталей?',use_web=False))=='Ответ'
    assert llm.ensure_role.call_args.args[0]=='text'
# Explicit limit does not silently cap the output at 2400; bounded continuation.
a.S.update(max_new=4096,web_mode='always',web_pages=5)
a.gather_web=Mock(return_value=[{'title':'Source','url':'https://example.org','excerpt':'Evidence','date':None,'facts':[]}])
a.initial_queries=Mock(return_value=['topic'])
def generate(*args,**kwargs):
    if len(args[0])>2:
        llm.last_finish_reason='stop';yield 'Продолжение завершено.'
    else:
        llm.last_finish_reason='length';yield 'Данные. '*60
llm.chat_stream.side_effect=generate
out=''.join(a.answer([], 'Составь подробный отчёт',use_web=True))
assert 'Продолжение завершено' in out and not a.research_incomplete
assert llm.chat_stream.call_args.kwargs['max_tokens']>2400
print('OK: consent labels and policy, primary text model, manual model, dynamic output budget and continuation')

from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    exe=shutil.which('chromium') or shutil.which('google-chrome')
    try:c=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
    except Exception:
        if os.getenv('REQUIRE_BROWSER_TEST')=='1':raise
        print('SKIP: no Chrome');raise SystemExit(0)
    try:
        ctx=c.new_context();b=Browser(lambda _:False);b._ctx=ctx;b._ensure_ctx=lambda:ctx
        user=ctx.new_page();user.goto('about:blank#user-tab')
        def url(body):return 'about:blank#'+quote(body)
        seen=[]
        def reader(page,meta):
            seen.append((id(page),len(ctx.pages)))
            page.set_content('<p>document '+str(meta)+'</p>');return page.locator('body').inner_text()
        jobs=[(str(i),url('document '+str(i)),i) for i in range(8)]
        result=b._navigate_batch(jobs,3,reader,None)
        assert len(result)==8 and len({x[0] for x in seen})==1
        assert max(x[1] for x in seen)==2 and len(ctx.pages)==2 and user.url.endswith('user-tab')
        assert b._pages['_research'].url=='about:blank'
        def blocked(page,meta):return b._note_blocker(page,'CAPTCHA: manual')
        b._navigate_batch(jobs[:4],3,blocked,None)
        assert len(b._manual_blockers)==2 and len(ctx.pages)<=4
        b._begin_research();assert len(b._manual_blockers)==2
        p=b._page_for('_research');b.accept_cookies=True
        p.set_content('<div id="bnp_container"><button id="bnp_btn_accept" onclick="this.parentElement.remove()">Accept</button></div>')
        assert b._cookie_dialog(p) and not p.locator('#bnp_container').count()
        p.set_content('<div role="dialog">Cookies on Instagram<button onclick="this.parentElement.remove()">Allow all cookies on this browser</button></div>')
        assert b._cookie_dialog(p) and not b._consent_pending(p)
    finally:c.close()
print('OK: real Chromium one research tab for 8 documents, user tab preserved, 2 retained blockers max, Bing/Instagram-style fixture clicks')
