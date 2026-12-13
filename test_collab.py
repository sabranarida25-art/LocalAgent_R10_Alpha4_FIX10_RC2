"""R9.11: exact saved mode, model manifest/routing, search UI + isolated Chrome recovery."""
import json, os, shutil, tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
import agent, browser, downloader, paths, model_catalog, model_status
from build_info import BUILD_ID

# Old settings could persist thinking=True while the UI always showed Normal.
with tempfile.TemporaryDirectory() as d:
    settings=Path(d)/'settings.json'
    settings.write_text(json.dumps({'thinking':True,'multi_search_migrated':True,'qwen4_migrated':True}))
    with patch.object(paths,'SETTINGS',str(settings)):
        s=paths.load_settings();assert s['work_mode']=='Обычный режим' and not s['thinking']
        s['work_mode']='Глубокий анализ';paths.save_settings(s);assert paths.load_settings()['thinking']
    _,repo,quant=model_catalog.MODELS['deep'];folder=Path(model_catalog.folder(d,'deep'));folder.mkdir(parents=True)
    (folder/'weights.gguf').write_bytes(b'GGUF')
    def manifest(r,q):
        (folder/'model.json').write_text(json.dumps({'repo':r,'quant':q,'files':[{'name':'weights.gguf','size':4}]}))
    manifest(repo.upper(),quant.lower());assert downloader.model_matches(folder,repo,quant)
    assert model_status.specialist_status(SimpleNamespace(DATA=d),'deep')[0]
    manifest('different/repo',quant);match,detail,ready=model_status.specialist_status(SimpleNamespace(DATA=d),'deep')
    assert ready and not match and 'different/repo' in detail and repo in detail

def run(q, status, mode='Обычный режим', selected='auto', failure=False):
    llm=Mock();llm.active_role='text';llm.active_context=8192;llm.last_finish_reason='stop';llm.chat_stream.return_value=iter(['1687'])
    if failure:llm.ensure_role.side_effect=[RuntimeError('test launch failure'),None]
    mem=Mock();mem.search.return_value=[]
    a=agent.Agent(llm,Mock(),mem,{'system':'test','model_switch_mode':selected,'thinking':True,'work_mode':mode},log=Mock(),status=Mock())
    with patch('model_status.specialist_status',return_value=status):
        assert ''.join(a.answer([],q,use_web=False))=='1687'
    return a,llm
q='Завод производит 120 деталей за 40 минут. Сколько деталей за смену?'
a,l=run(q,(True,'installed fixture',True));assert l.ensure_role.call_args.args[0]=='text' and l.chat_stream.call_args.kwargs['thinking'] is False and 'основная текстовая модель' in a.last_model_reason
# Missing identity is not silently treated as a missing download, and a manual model choice is respected.
a,l=run(q,(False,'actual repo / actual quant',True));assert l.ensure_role.call_args.args[0]=='text' and 'основная текстовая модель' in a.last_model_reason
a,l=run(q,(True,'installed',True),mode='Глубокий анализ');assert l.ensure_role.call_args.args[0]=='text' and l.chat_stream.call_args.kwargs['thinking'] is True
a,l=run(q,(True,'installed',True),selected='text');assert l.ensure_role.call_args.args[0]=='text' and a.last_model_reason.startswith('Ручной')
try:
    run(q,(True,'installed',True),failure=True)
except RuntimeError as e:
    assert 'test launch failure' in str(e)
else:
    raise AssertionError('main model failure must not silently switch to another model')
assert browser.looks_blocked('Facebook','https://www.facebook.com/login.php?next=x','Log in')=='нужно войти в аккаунт'
assert browser.looks_blocked('Instagram','https://www.instagram.com/accounts/login/','')=='нужно войти в аккаунт'
assert browser.looks_blocked('article','https://example.org/news?next=/login','article') is None
assert browser.looks_blocked('Access Denied','https://example.org/news','')=='страница ошибки сайта'
assert browser.looks_blocked('Article','https://example.org/faq','CAPTCHA is an acronym') is None
print('OK: persisted work mode, model identity, real route reason, installed/mismatch/manual/deep/start failure, auth/error classification')
# Preserve results if the second batch fails entirely.
b=Mock();b.search_engine='manual';b.search_batch.return_value=[{'url':f'https://example.org/{i}'} for i in range(8)]
b.fetch_batch.side_effect=[[{'url':f'https://example.org/{i}','title':'GPU','text':'GPU evidence. '*100+str(i)} for i in range(4)],RuntimeError('Chrome closed')]
a=agent.Agent(Mock(),b,Mock(),{'web_pages':8},log=Mock(),status=Mock());rows=a.gather_web(['GPU'],'GPU evidence')
assert len(rows)==4 and a.research_incomplete and a.last_sources==rows
print('OK: previously read sources survive a later browser failure')

from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    exe=shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
    try:
        chrome=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
    except Exception as e:
        if os.getenv('REQUIRE_BROWSER_TEST')=='1':raise
        print('SKIP: Chrome unavailable: '+str(e)[:160]);raise SystemExit(0)
    try:
        ctx=chrome.new_context();p=ctx.new_page()
        html=Path('local-agent-pro.html').read_text(encoding='utf-8')
        state={'ready':True,'busy':False,'recording':False,'build':BUILD_ID,'sensor_mode':'fixture','search':'auto','search_selected':['bing'],'models':model_catalog.LABELS,'model':'auto','mode':'Обычный режим','model_reason':'Авто: test fixture','web':True,'verify':False,'cards':{},'messages':[],'agents':[]}
        errors=[];p.on('pageerror',lambda e:errors.append(str(e)))
        # Offline fixture: the browser executes the full real UI; only the HTTP transport is stubbed.
        fixture="<script>window.__fixtureState="+json.dumps(state,ensure_ascii=False)+"; window.__fixtureRequests=[]; window.fetch=async (url,opts={})=>{if(url==='state')return {ok:true,json:async()=>window.__fixtureState}; if(url==='action'){const obj=JSON.parse(opts.body);window.__fixtureRequests.push(obj);if(obj.action==='search'){window.__fixtureState.search=obj.value.mode;window.__fixtureState.search_selected=obj.value.selected;}return {ok:true,status:202};}return {ok:false,status:404};};</script>"
        p.set_content(html.replace('<head>','<head>'+fixture,1))
        p.wait_for_function("document.querySelector('#searchSummary').textContent.includes('Авто (6)')")
        assert p.locator('#searchChecks input:checked').count()==6
        p.locator('#searchSummary').click()
        for el in p.locator('#searchChecks input').all():
            if el.get_attribute('value')!='bing':el.uncheck()
        assert p.locator('#searchSelect').input_value()=='manual' and p.locator('#searchChecks input:checked').count()==1
        p.locator('#searchApply').click();p.wait_for_function("document.querySelector('#searchSummary').textContent.includes('Bing') && !document.querySelector('#searchSummary').textContent.includes('*')")
        assert p.evaluate('window.__fixtureRequests.at(-1)')=={'action':'search','value':{'mode':'manual','selected':['bing']}}
        p.locator('#searchSummary').click();p.locator('#searchSelect').select_option('auto');assert p.locator('#searchChecks input:checked').count()==6
        # Clicking send with an unapplied draft commits settings first, then queues the request.
        for el in p.locator('#searchChecks input').all():
            if el.get_attribute('value')!='bing':el.uncheck()
        p.locator('#inp').fill('fixture question');p.locator('#send').click()
        p.wait_for_function("document.querySelector('#inp').value === ''")
        assert p.evaluate('window.__fixtureRequests.slice(-2)')==[{'action':'search','value':{'mode':'manual','selected':['bing']}},{'action':'send','value':'fixture question'}]
        assert not errors,errors
        print('OK: real Chromium UI: stale Auto subset normalized, changing checkboxes switches Manual, Bing-only payload, Auto restores all, pending search applied before Send')
        # Work tab is lost mid-operation, but a different user-owned tab survives.
        b=browser.Browser(lambda _:False,log=lambda _:None);b._ctx=ctx;b._ensure_ctx=lambda:ctx
        user=p;visited=[]
        def reader(page,meta):
            visited.append((meta,id(page)))
            if meta=='crash' and len([m for m,_ in visited if m=='crash'])==1:
                page.close();raise RuntimeError('Target page has been closed')
            return meta
        result=b._navigate_batch([('1','about:blank#one','one'),('2','about:blank#two','crash'),('3','about:blank#three','three')],3,reader,None)
        assert result=={'1':'one','2':'crash','3':'three'} and not user.is_closed() and len(ctx.pages)==2
        assert visited[1][1]!=visited[2][1] and visited[2][1]==visited[3][1]
        # Failure to clean a working tab must not close it or the browser.
        work=b._pages['_research'];real_goto=work.goto
        def fail_blank(url,**kwargs):
            if url=='about:blank':raise RuntimeError('cleanup failed')
            return real_goto(url,**kwargs)
        with patch.object(work,'goto',side_effect=fail_blank):
            assert b._navigate_batch([('x','about:blank#next','next')],3,lambda *_:'ok',None)=={'x':'ok'}
            assert not work.is_closed() and not user.is_closed()
        print('OK: real Chromium: closed research tab recovered once, prior result and user tab preserved, cleanup failure does not close work tab')
    finally:chrome.close()
