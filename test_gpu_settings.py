"""Validate settings round trip and actual llama-server argv without GPU."""
import json, tempfile, unittest, os, shutil, queue, urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import web_ui, llm_server, paths

class GPUSettings(unittest.TestCase):
    def test_validation(self):
        defaults = web_ui.SETTING_DEFAULTS.copy()
        self.assertEqual(web_ui.validate_settings(defaults), defaults)
        for k, v in [('backend','invalid'),('ctx',0),('ctx',True),('threads',0),('n_cpu_moe',-1)]:
            with self.subTest(k=k):
                with self.assertRaises(ValueError): web_ui.validate_settings({**defaults,k:v})

    def test_save(self):
        a=SimpleNamespace(ready=True,busy=False,recorder=None,S={**paths.DEFAULTS,'keep_me':42},browser=SimpleNamespace())
        w=SimpleNamespace(app=a,action_notice='')
        new={**web_ui.SETTING_DEFAULTS,'ctx':12288,'threads':8,'n_cpu_moe':4}
        with tempfile.TemporaryDirectory() as d, patch.object(paths,'SETTINGS',str(Path(d)/'settings.json')):
            web_ui.WebUI._action(w,{'action':'save_settings','value':new})
            saved=json.loads(Path(paths.SETTINGS).read_text(encoding='utf8'))
            self.assertEqual(saved['keep_me'],42)
            self.assertEqual({k:saved[k] for k in new},new)
            self.assertEqual(a.S['ctx'],12288)
            self.assertIn('Перезапустите',w.action_notice)

    def test_profiles(self):
        for role, expected in [('text',('moe4',12288)),('vision',('vision_gpu',12288)),('text14',('special_auto',12288))]:
            if role=='text14' and role not in llm_server.model_catalog.MODELS:
                role=next(iter(llm_server.model_catalog.MODELS))
            with self.subTest(role=role), patch.object(llm_server.downloader,'resolve_backend',return_value='vulkan'), patch.object(llm_server.downloader,'find_llama_server',return_value='server'), patch.object(llm_server.downloader,'model_ready',return_value=True), patch.object(llm_server.downloader,'model_matches',return_value=True), patch.object(llm_server.downloader,'model_path',return_value='model'), patch.object(llm_server.downloader,'mmproj_path',return_value='mmproj'):
                l=llm_server.LLM({**paths.DEFAULTS,'ctx':12288,'threads':8,'n_cpu_moe':4},log=lambda _:None)
                with patch.object(l,'_launch') as launch, patch.object(l,'_wait',return_value=None):
                    l.start(role)
                    self.assertEqual(launch.call_args.args[2],expected)

    def test_argv(self):
        for role, profile in [('text',('auto',8192)),('text',('moe4',12288)),('vision',('vision_gpu',8192)),('other',('special_auto',8192))]:
            with self.subTest(role=role,profile=profile), tempfile.TemporaryDirectory() as d, patch.object(paths,'SERVER_LOG',str(Path(d)/'server.log')), patch.object(llm_server.subprocess,'Popen') as spawn, patch('winjob.contain'):
                l=llm_server.LLM({**paths.DEFAULTS,'threads':8},log=lambda _:None)
                l._launch(str(Path(d)/'server.exe'),'model',profile,role=role)
                args=spawn.call_args.args[0]
                self.assertEqual(args[args.index('-c')+1],str(profile[1]))
                self.assertEqual(args[args.index('-t')+1],'8')
                if profile[0]=='moe4':self.assertEqual(args[args.index('--n-cpu-moe')+1],'4')
                if profile[0] in ('auto','special_auto'):self.assertEqual(args[args.index('--fit')+1],'on')

    def test_browser_settings(self):
        from playwright.sync_api import sync_playwright
        a=SimpleNamespace(ready=True,busy=False,recorder=None,S={**paths.DEFAULTS},browser=SimpleNamespace(),q=queue.Queue())
        w=web_ui.WebUI(a)
        try:
            with sync_playwright() as pw:
                exe=shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
                try:
                    chrome=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
                except Exception as e:
                    if os.getenv('REQUIRE_BROWSER_TEST')=='1':raise
                    self.skipTest('No Chromium/Chrome: '+str(e)[:160])
                try:
                    w.state={'ready':True,'busy':False,'recording':False,'preferences':{k:a.S.get(k,d) for k,d in web_ui.SETTING_DEFAULTS.items()},'cards':{},'status':'Тест интерфейса','build':web_ui.BUILD_ID,'sensor_mode':web_ui.SENSOR_MODE}
                    page=chrome.new_page(viewport={'width':1360,'height':900})
                    # Render actual HTML without network navigation (sandbox browsers may block loopback).
                    fixture="<script>window.testPosts=[]; window.fetch=async (url,opt)=>{if(url==='state')return {ok:true,json:async()=> ("+json.dumps({**w.state,'messages':[]})+")};if(url==='action'){window.testPosts.push(JSON.parse(opt.body));return {ok:true};}throw Error(url);};</script>"
                    markup=Path(__file__).with_name('local-agent-pro.html').read_text(encoding='utf8')
                    page.set_content(markup.replace('<head>', '<head>'+fixture,1))
                    for width,height in [(1366,768),(1920,1080)]:
                        page.set_viewport_size(dict(width=width,height=height))
                        metrics=page.evaluate("""() => {
                            fitMonitor()
                            const box=document.querySelector('.live-history')
                            const old=box.cloneNode(true)
                            old.style.cssText='position:absolute;visibility:hidden;gap:12px;width:'+box.offsetWidth+'px'
                            for(const el of old.querySelectorAll('svg')){el.style.height='62px';el.style.marginTop='6px'}
                            box.parentElement.append(old)
                            const diff=old.offsetHeight-box.offsetHeight
                            old.remove()
                            fitMonitor()
                            return [diff,box.getBoundingClientRect().bottom,box.querySelectorAll('.live-chart').length]
                        }""")
                        self.assertTrue(75<=metrics[0]<=80,metrics)
                        self.assertLessEqual(metrics[1],height)
                        self.assertEqual(metrics[2],4)
                    page.locator('[data-v="settings"]').click()
                    page.wait_for_function("document.getElementById('prefCtx').value==='8192' && !document.getElementById('prefSave').disabled")
                    self.assertEqual(page.locator('#prefBackend').input_value(),'vulkan')
                    screenshot=os.getenv('GPU_SETTINGS_SCREENSHOT')
                    if screenshot: page.screenshot(path=screenshot,full_page=True)
                    page.locator('#prefCtx').fill('12288');page.locator('#prefThreads').fill('8');page.locator('#prefMoe').fill('4')
                    page.locator('#prefSave').click()
                    page.wait_for_function('window.testPosts.length===1')
                    body=json.dumps(page.evaluate('window.testPosts[0]')).encode()
                    req=urllib.request.Request(w.url+'action',data=body,headers={'Content-Type':'application/json','Origin':w.origin})
                    with urllib.request.urlopen(req,timeout=5) as r:self.assertEqual(r.status,202)
                    tag,msg=a.q.get(timeout=5)
                    self.assertEqual(tag,'web_action')
                    self.assertEqual(msg['action'],'save_settings')
                    with tempfile.TemporaryDirectory() as d,patch.object(paths,'SETTINGS',str(Path(d)/'settings.json')):
                        w._action(msg)
                        saved=json.loads(Path(paths.SETTINGS).read_text(encoding='utf8'))
                        self.assertEqual((saved['ctx'],saved['threads'],saved['n_cpu_moe']), (12288,8,4))
                    page.locator('#prefCtx').fill('0');page.locator('#prefSave').click()
                    self.assertEqual(page.evaluate('window.testPosts.length'),1,'invalid values were submitted')
                finally:chrome.close()
        finally:w.close()

if __name__=='__main__':unittest.main(verbosity=2)
