"""Offline regression and integration checks. No external API or physical GPU."""
import io,json,tempfile,threading,unittest,zipfile,hashlib,time
from pathlib import Path
from unittest.mock import patch,Mock
from types import SimpleNamespace
import llm_server, llm_optimizer as opt, multi_engine as m, paths, strata_adapter as strata, tune_pro

class Final(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for name,value in [('DATA',tmp.name),('LLAMA_DIR',tmp.name),('SETTINGS',str(self.root/'settings.json'))]:
            p=patch.object(paths,name,value)
            p.start()
            self.addCleanup(p.stop)

    def test_journal(self):
        j=tune_pro.Journal(self.root,'abc',print)
        j.save('cache',{'seconds':1})
        self.assertEqual(tune_pro.Journal(self.root,'abc',print).get('cache','seconds'),{'seconds':1})
        self.assertIsNone(tune_pro.Journal(self.root,'def',print).get('cache','seconds'))
        j.path.write_text('{')
        self.assertIsNone(tune_pro.Journal(self.root,'abc',print).get('cache','seconds'))

    def test_pause_resume_stop(self):
        c=tune_pro.Control()
        c.command('pause')
        done=threading.Event()
        t=threading.Thread(target=lambda:(c.cancelled(),done.set()),daemon=True)
        t.start()
        self.assertFalse(done.wait(.04))
        c.command('resume')
        self.assertTrue(done.wait(2))
        c.command('stop')
        self.assertTrue(c.cancelled())

    def test_driver_filter(self):
        self.assertEqual(m.strata_kinds('AMD Radeon VII'),[])
        self.assertEqual(m.strata_kinds('AMD Radeon RX 9070 XT'),['strata-hip'])
        self.assertEqual(m.strata_kinds('NVIDIA GeForce RTX'),['strata-cuda'])
        with patch.object(opt,'gpu_identity',return_value='AMD Radeon VII'):
            from test_moe_optimizer import HELP
            trials=opt.candidates(paths.DEFAULTS,HELP,'text')
            self.assertEqual([x for x,c in trials if x.startswith('cache')],['cache12288_0','cache10240_0'])

    def test_strata_control(self):
        args=strata.arguments(self.root/'model.gguf',8192,9000,self.root)
        self.assertIn('8k',args)
        self.assertEqual(args[args.index('--access')+1],'local')
        with self.assertRaises(RuntimeError):strata.asset({'assets':[]},'strata-hip')
        z=self.root/'control.zip'
        with zipfile.ZipFile(z,'w') as archive:archive.writestr('strata_control/__main__.py','')
        name='strata-control-0.1.79-windows-x86_64.zip'
        asset=dict(name=name,digest='sha256:'+m.sha(z),size=z.stat().st_size,
                   browser_download_url='https://github.com/'+strata.REPO+'/releases/download/v1/'+name)
        with patch.object(m,'release',return_value=dict(tag_name='v1',assets=[asset])),patch('urllib.request.urlopen',return_value=io.BytesIO(z.read_bytes())):
            entry=m.acquire(self.root,'strata-cuda',print,print)
            self.assertEqual(entry,m.acquire(self.root,'strata-cuda',print,print))
        with patch('subprocess.run',return_value=SimpleNamespace(stdout=b'{"backend":"cuda","model":"Qwen4"}',returncode=0)):
            cmd,env=strata.command(entry,'strata-cuda',self.root/'m.gguf',8192,9000,'abcd')
            self.assertIn('launch',cmd)
            self.assertNotIn(env['LOCALAGENT_STRATA_KEY'],cmd)

    def test_protect_user_file(self):
        d=self.root/m.MANAGED/'llama-cuda'
        d.mkdir(parents=True)
        (d/m.MARKER).write_text(json.dumps(dict(kind='llama-cuda',repo=m.LLAMA_REPO,files={})))
        for name in ['mine.txt','a.gguf']:
            (d/name).write_text('mine')
        m.cleanup(self.root,None)
        self.assertEqual((d/'mine.txt').read_text(),'mine')

    def test_variants(self):
        args=['-t','12','-tb','24','-b','1024','-ub','512','-fa','auto']
        for k,v in [('threads','8'),('batch','256'),('fa','on'),('f16','f16'),('nommap','--no-mmap')]:
            self.assertIn(v,tune_pro.apply(args,k))
        self.assertIn('1024',args)
        p=self.root/'p.json'
        profile=('auto+batch',8192)
        opt.save_profile(p,'key',profile,{profile:{'seconds':1}})
        self.assertEqual(opt.load_profile(p,'key',[('auto',8192)],8192,'',{}),profile)

    def test_resume_and_failed_winner(self):
        llm=llm_server.LLM(paths.DEFAULTS.copy())
        data=self.root/'choice.json'
        calls=[]
        def start(kind,*args):
            llm.engine_kind=kind
        def bench(llm,n,r,phase):
            calls.append(phase)
            if phase=='stability' and llm.engine_kind=='llama-cuda':
                raise RuntimeError('unstable')
            return {'e2e_tps':10 if llm.engine_kind=='llama-vulkan' else 20}
        with patch.object(m,'candidates',return_value=['llama-cuda']),patch.object(m,'benchmark_chat',side_effect=bench),patch.object(llm,'healthy',return_value=True),patch.object(llm,'_start_candidate',side_effect=start),patch.object(m,'cleanup') as cleanup:
            for i in range(2):
                calls.clear()
                llm.journal=tune_pro.Journal(self.root,'key',print)
                llm._compare_engines('exe','model',('auto',8192),'key',data,lambda _:None)
                self.assertEqual(m.read_choice(data,'key')['engine'],'llama-vulkan')
                self.assertEqual(calls.count('final'),2 if i==0 else 0)
                self.assertEqual(calls.count('stability'),2)
            self.assertEqual(cleanup.call_count,2)

    def test_preserve_settings(self):
        settings=dict(threads=8,ctx=12288,n_cpu_moe=4,custom='abc')
        Path(paths.SETTINGS).write_text(json.dumps(settings))
        loaded=paths.load_settings()
        for k,v in settings.items():self.assertEqual(v,loaded[k])

    def test_local_diag(self):
        import app
        fake=SimpleNamespace(llm=Mock(),browser=Mock(),mem=Mock(),S=paths.DEFAULTS)
        fake.mem.stats.side_effect=OSError('offline')
        app.App.job_diag(fake)
        for i in range(100):
            if hasattr(fake,'local_diagnostic'):break
            time.sleep(.02)
        self.assertIn('offline',fake.local_diagnostic)
        self.assertTrue((self.root/'diagnostic-fix10.txt').is_file())
        fake.browser.probe.assert_not_called()

    def test_http_benchmark(self):
        from http.server import BaseHTTPRequestHandler,HTTPServer
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'choices':[{'finish_reason':'length','message':{'content':'ok'}}],
                    'usage':{'completion_tokens':body['max_tokens']}}).encode())
        with HTTPServer(('127.0.0.1',0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                llm=llm_server.LLM(paths.DEFAULTS,base_url='http://127.0.0.1:'+str(server.server_port))
                llm.engine_kind='strata-cuda'
                row=m.benchmark_chat(llm,512,2,'final')
                self.assertEqual(len(row['runs']),2)
                self.assertEqual(len(requests),2)
                self.assertTrue(all(run['wall_s']>0 for run in row['runs']))
                self.assertTrue(all(b['seed']==42 and b['temperature']==0 and b['max_tokens']==512 for b in requests))
            finally:
                server.shutdown()
                thread.join()

    def _bench_response(self, count=128, content='ok', finish='length', elapsed=50000):
        llm=llm_server.LLM(paths.DEFAULTS)
        llm.engine_kind='strata-cuda'
        payload={'choices':[{'finish_reason':finish,'message':{'content':content}}],
                 'usage':{'completion_tokens':count} if count is not None else {}}
        clock=Mock()
        clock.monotonic.return_value=17.0
        clock.perf_counter_ns.side_effect=[1000000000,1000000000+elapsed]
        with patch.object(m,'time',clock),patch.object(llm,'_open_chat',return_value=io.BytesIO(json.dumps(payload).encode())):
            return m.benchmark_chat(llm)

    def test_sub_tick_benchmark(self):
        row=self._bench_response()
        self.assertEqual(row['runs'][0]['wall_s'],0.00005)
        self.assertEqual(row['e2e_tps'],2560000.0)

    def test_bad_clock(self):
        for elapsed in (0,-1):
            with self.subTest(ns=elapsed),self.assertRaisesRegex(RuntimeError,'время генерации'):
                self._bench_response(elapsed=elapsed)

    def test_reject_invalid_generation(self):
        for args,why in [({'count':None},'completion_tokens'),({'count':True},'completion_tokens'),
                         ({'count':20},'длина'),({'count':160},'длина'),
                         ({'content':'   '},'Пустой'),({'finish':None},'finish_reason')]:
            with self.subTest(args=args),self.assertRaisesRegex(RuntimeError,why):
                self._bench_response(**args)

    def test_percent_time(self):
        value=tune_pro.progress(dict(done=3,total=8,running=True,eta=30,sample_at=15),10,20)
        self.assertEqual((value['percent'],value['remaining'],value['elapsed'],value['eta']),(37.5,62.5,10,25))

    def test_rtx_move(self):
        exe=self.root/'llama-server.exe'
        model=self.root/'Qwen4-35B-A3B.gguf'
        exe.touch()
        model.touch()
        with patch.object(opt,'gpu_identity',return_value='AMD Radeon VII'):
            amd=opt.identity(exe,model,paths.DEFAULTS)
        with patch.object(opt,'gpu_identity',return_value='NVIDIA GeForce RTX 5070 Ti'):
            rtx=opt.identity(exe,model,paths.DEFAULTS)
        self.assertTrue(amd and rtx and amd!=rtx)
        with patch.object(m,'os',SimpleNamespace(name='nt')):
            kinds=m.candidates('NVIDIA GeForce RTX 5070 Ti',model)
            self.assertTrue({'llama-cuda','strata-cuda','colibri-cuda'}<=set(kinds))

    def test_free_vram(self):
        llm=llm_server.LLM(paths.DEFAULTS)
        with patch.object(tune_pro,'video_memory',return_value=dict(free_mib=11000,total_mib=16384)):
            with self.assertRaisesRegex(llm_server.LLMError,'VRAM'):
                llm._launch('exe','model',('cache12288_0',8192))

    def test_backup_order(self):
        p=self.root/'profile.json'
        profiles=[('auto',8192),('cache10240_0',8192),('auto+batch',8192)]
        opt.save_profile(p,'key',profiles[0],{x:dict(seconds=n) for x,n in zip(profiles,[1,3,2])})
        self.assertEqual(opt.backups(p,'key',profiles[:2],8192,''),profiles[1:][::-1])
        self.assertFalse(opt.backups(p,'key',profiles,12288,''))

    def test_pruning(self):
        trials=[('cache'+str(n)+'_0',8192) for n in (14336,12288,10240,8192,7168,6144,4096)]
        result=tune_pro.promising(trials,opt.cache_variant,'RTX 5070 Ti')
        self.assertNotIn(trials[-1],result)
        self.assertIn(trials[1],result)

    def test_frozen_single_copy(self):
        import engine_bundle as e
        bundle=self.root/'bundle'
        bundle.mkdir()
        for name in e.REQUIRED:(bundle/name).write_bytes(b'test')
        e.make_manifest(bundle)
        root=self.root/'llama'
        duplicate=e.install_current(root,lambda x:None,source=bundle)
        with patch.object(e,'_runtime',None),patch.object(e.sys,'frozen',True,create=True),patch.object(e,'bundle_path',return_value=bundle):
            self.assertEqual(e.runtime(root),bundle/'llama-server.exe')
            self.assertFalse(duplicate.exists())
            self.assertIsNotNone(e.verify(bundle))

    def test_full_tune_resume(self):
        from test_moe_optimizer import HELP
        llm=llm_server.LLM(paths.DEFAULTS.copy(),log=lambda _:None)
        trials=[]
        def launch(exe,model,p,**kwargs):
            trials.append(p)
            llm.base='http://127.0.0.1:1'
        def measure(base):
            if len(trials)==2:llm.control.command('stop')
            score=1 if trials[-1][0].endswith('+threads') else 5
            return dict(seconds=score,generation_tps=12,prompt_tps=24,draft_n=12)
        with patch.object(m,'supported_os',return_value=True),patch.object(m,'candidates',return_value=[]), \
                patch.object(opt,'gpu_identity',return_value='AMD Radeon VII'),patch.object(opt,'help_text',return_value=HELP), \
                patch.object(opt,'identity',return_value='id'),patch.object(llm_server.downloader,'find_llama_server',return_value='exe'), \
                patch.object(llm_server.downloader,'model_ready',return_value=True),patch.object(llm_server.downloader,'model_matches',return_value=True), \
                patch.object(llm_server.downloader,'model_path',return_value='model'),patch.object(llm,'_launch',side_effect=launch), \
                patch.object(llm,'_wait',return_value=None),patch.object(opt,'benchmark',side_effect=measure) as bm:
            llm.start()
            self.assertTrue(llm.control.stopped)
            self.assertEqual(bm.call_count,2)
            llm.control.command('resume')
            llm.stop()
            llm.start()
            self.assertEqual(bm.call_count,7)
            self.assertTrue(llm.n_cpu_moe.endswith('+threads'))
            llm.stop()
            llm.start()
            self.assertTrue(llm.optimization['reused'])
            self.assertEqual(bm.call_count,7)

    def test_bad_digest(self):
        a=dict(name='a.zip',browser_download_url='https://github.com/'+m.LLAMA_REPO+'/releases/download/test/a.zip',size=3,digest='sha256:'+'0'*64)
        with patch('urllib.request.urlopen',return_value=io.BytesIO(b'123')),self.assertRaises(ValueError):
            m._download(a,m.LLAMA_REPO,self.root,print)

if __name__=='__main__':unittest.main(verbosity=2)
