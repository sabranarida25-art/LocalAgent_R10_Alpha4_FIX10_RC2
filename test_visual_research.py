import json, tempfile, unittest, shutil
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace
from browser_research import VisualResearch, ResearchTabs, assess_14b, valid_url
from agent import Agent
import browser, paths

class Tests(unittest.TestCase):
    def test_pipeline_order_and_escalation(self):
        for deep in (False,True):
            b=Mock(); b.supports_visual_research=True; b.search_engine='manual'; b.search_selected=['bing']
            llm=Mock();llm.active_context=8192;llm.last_finish_reason='stop';llm.estimate_prompt_tokens.return_value=1000
            order=[]
            def ensure(role,**kw):order.append(role);llm.active_role=role
            llm.ensure_role.side_effect=ensure
            llm.complete.return_value=json.dumps({'needs_deep':deep,'reason':'test'})
            llm.chat_stream.side_effect=lambda *a,**k:iter(['Готовый ответ [1]'])
            a=Agent(llm,b,Mock(),{'web_pages':3,'system':'test','model_switch_mode':'auto','web_mode':'auto','max_new':2048,'visual_web_research':True})
            def run(v,*args):
                order.append('research');v.coverage_complete=True;v.sources=[dict(url='https://example.org/a',title='Page',excerpt='Evidence',facts=[])];return v.sources
            with patch('browser_research.VisualResearch.run',run),patch('model_status.specialist_status',return_value=(True,'test',True)):
                output=''.join(a.answer([],'Найди сведения',use_web=True))
            self.assertEqual(order,['vision','research','text']);self.assertIn('Evidence',output);self.assertIn('Готовый ответ',output)
    def test_order_and_local_record(self):
        b=Mock();b.search_engine='manual';b.search_selected=['google','bing'];b._call_to.side_effect=lambda timeout,fn,*args:fn(*args)
        llm=Mock();a=Agent(llm,b,Mock(),{'web_pages':2});v=VisualResearch(a);events=[];t=Mock();v.tabs=t
        t.open.side_effect=lambda key,url:events.append(('open',key,url));t.close.side_effect=lambda key:events.append(('close',key));t.submit.return_value=True
        t.inspect.return_value={'state':'ready','url':'https://example.org/'}
        t.links.side_effect=lambda key,e,*args:[{'url':'https://example.org/'+e,'title':e}]
        counter=iter(['google','bing']);t.read.side_effect=lambda key:{'url':'https://example.org/'+(e:=next(counter)),'title':e,'text':('Facts for '+e+'. ')*30,'date':None}
        llm.complete.side_effect=['{"queries":["test"]}','{"lines":[1],"relevant":true,"kind":"normal"}','{"lines":[1],"relevant":true,"kind":"normal"}','{"complete":true,"missing":[]}']
        with tempfile.TemporaryDirectory() as d,patch.object(paths,'DATA',d):
            self.assertEqual(len(v.run('test',['test'],2)),2);self.assertTrue(Path(v.record_path).exists());self.assertEqual(len(json.loads(Path(v.record_path).read_text())['sources']),2)
        self.assertEqual([x[:2] for x in events],[('open','_research'),('open','_vl_source'),('close','_vl_source'),('close','_research')]*2)
    def test_bad_preflight_escalates(self):
        l=Mock();l.complete.return_value='not json';self.assertTrue(assess_14b(l,'q','e')[0]);self.assertFalse(valid_url('http://127.0.0.1/a'));self.assertFalse(valid_url('file:///secret'))
    def test_real_browser_cookie_and_captcha(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            exe=shutil.which('chromium') or shutil.which('chromium-browser')
            try:c=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
            except Exception as e:self.skipTest(str(e))
            try:
                ctx=c.new_context();p=ctx.new_page();user=ctx.new_page();b=browser.Browser(lambda _:False);b.accept_cookies=True;b._ctx=ctx;b._ensure_ctx=lambda:ctx;b._pages['_research']=p;t=ResearchTabs(b)
                p.set_content('<title>Test</title><div role="dialog" id="cookie-notice">Cookies <button onclick="this.parentElement.remove()">Accept all cookies</button></div><main>Article</main>');self.assertEqual(t.inspect('_research')['state'],'changed');self.assertEqual(t.inspect('_research')['state'],'ready')
                p.set_content('<title>Captcha</title><main>Verification required. Please complete the challenge. <button onclick="window.clicked=true">I am not a robot</button></main>');self.assertEqual(t.inspect('_research')['state'],'manual');self.assertIsNone(p.evaluate('window.clicked'));t.close('_research');self.assertFalse(user.is_closed())
            finally:c.close()
if __name__=='__main__':unittest.main()
