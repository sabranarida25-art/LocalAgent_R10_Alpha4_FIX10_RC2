"""Regression tests for the actual Alpha4 MoE launcher and user settings."""
import io,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import llm_optimizer as o, llm_server, paths, model_catalog, agent, downloader, multiagent, web_ui

HELP='--moe-cache-mib --moe-cache-cpu-share --cpu-moe --override-tensor --fit --fit-target --fit-ctx --n-gpu-layers auto --lazy-mode --flash-attn --spec-type draft-mtp --spec-draft-n-max'
class Tests(unittest.TestCase):
    def test_removed_14b(self):
        self.assertNotIn('fast',model_catalog.MODELS);self.assertNotIn('code',model_catalog.MODELS)
        for q in ('Переведи на латышский','Напиши код Python','Глубокий анализ','Привет'):
            self.assertEqual(agent.choose_role('auto',q),'text')
        self.assertEqual(agent.choose_role('auto','Что это?',image_paths=['a.png']),'vision')
        self.assertEqual(multiagent.normalize({'name':'test','task':'test','model':'fast'})['model'],'text')
    def test_migration(self):
        with tempfile.TemporaryDirectory() as d,patch.object(paths,'SETTINGS',str(Path(d)/'settings.json')):
            Path(paths.SETTINGS).write_text(json.dumps({'model_switch_mode':'fast','qwen4_migrated':True,'model_quant':'UD-Q4_K_XL','keep':17}))
            s=paths.load_settings();self.assertEqual((s['model_switch_mode'],s['model_quant'],s['keep']),('auto','UD-Q5_K_XL',17))
            self.assertTrue(s['moe_cache']);self.assertEqual(s['auto_update_days'],0)
            s['model_quant']='UD-Q8_K_XL';paths.save_settings(s);self.assertEqual(paths.load_settings()['model_quant'],'UD-Q8_K_XL')
    def test_engine_args(self):
        s=paths.DEFAULTS.copy();profiles=o.candidates(s,HELP,'text')
        self.assertEqual(profiles[0],('auto',8192));self.assertIn(('auto',8192),profiles)
        self.assertFalse(any(o.cache_variant(p[0]) for p in o.candidates(s,'--fit --n-cpu-moe','text')))
        self.assertFalse(any(o.cache_variant(p[0]) for p in o.candidates({**s,'moe_cache':False},HELP,'text')))
        self.assertFalse(any(o.cache_variant(p[0]) for p in o.candidates(s,HELP,'vision')))
        args=o.engine_args(s,HELP,'cache8192_25_mtp',8192,'text')
        self.assertEqual(args[args.index('--moe-cache-mib')+1],'8192');self.assertEqual(args[args.index('--moe-cache-cpu-share')+1],'0.25')
        self.assertIn('--cpu-moe',args);self.assertIn('per_layer_token_embd=CPU',args);self.assertIn('draft-mtp',args)
        self.assertEqual(args[args.index('--fit')+1],'off')
        self.assertNotIn('--cpu-moe',o.engine_args(s,HELP,'auto',8192,'text'))
        with self.assertRaises(ValueError):o.engine_args(s,'','cache8192_0',8192,'text')
    def test_kv_cache_capability(self):
        s=paths.DEFAULTS.copy();h=HELP+' --cache-type-k --cache-type-v q8_0'
        args=o.engine_args(s,h,'auto',8192,'text')
        self.assertEqual(args[args.index('--cache-type-k')+1],'q8_0')
        self.assertEqual(args[args.index('--cache-type-v')+1],'q8_0')
        self.assertNotIn('--cache-type-k',o.engine_args(s,h,'fit_safe',4096,'text'))
        self.assertNotIn('--cache-type-k',o.engine_args(s,HELP,'auto',8192,'text'))
    def test_profile_save(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'profiles.json';s=paths.DEFAULTS.copy();profile=('cache6144_25',8192)
            o.save_profile(p,'key',profile,{profile:{'seconds':10.0,'generation_tps':25,'prompt_tps':100}})
            self.assertEqual(o.load_profile(p,'key',o.candidates(s,HELP,'text'),8192,HELP,s),profile)
            self.assertIsNone(o.load_profile(p,'different',o.candidates(s,HELP,'text'),8192,HELP,s))
            self.assertIsNone(o.load_profile(p,'key',o.candidates(s,'','text'),8192,'',s))
    def test_benchmark(self):
        obj={'timings':{'prompt_per_second':100,'predicted_per_second':50,'predicted_n':64}}
        with patch('llm_optimizer.urllib.request.urlopen',side_effect=lambda *a,**k:io.BytesIO(json.dumps(obj).encode())) as u:
            r=o.benchmark('http://127.0.0.1:1234');self.assertEqual(r['generation_tps'],50);self.assertEqual(r['seconds'],10.24);self.assertEqual(u.call_count,2)
            self.assertFalse(json.loads(u.call_args.args[0].data)['cache_prompt'])
    def test_cache_stats(self):
        x=o.cache_stats('hits = 12, misses = 3 (1 on the CPU), hit rate = 80%, uploaded = 7.5 MiB');self.assertEqual(x['hit_rate'],80);self.assertEqual(x['uploaded_mib'],7.5)
    def test_shards(self):
        def f(path):return {'type':'file','path':path,'size':1}
        fs=[f('UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00001-of-00002.gguf'),f('UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00002-of-00002.gguf'),f('MTP/Qwen4-UD-Q5_K_XL.gguf')]
        self.assertEqual(len(downloader.pick_model_files(fs,'UD-Q5_K_XL')),2)
        with self.assertRaises(RuntimeError):downloader.pick_model_files(fs[:1]+fs[2:],'UD-Q5_K_XL')
    @patch('llm_optimizer.gpu_identity',new=lambda:'')
    def test_launch_calibrates_and_reuses(self):
        with tempfile.TemporaryDirectory() as d,patch.object(paths,'DATA',d),patch.object(llm_server.downloader,'resolve_backend',return_value='vulkan'),patch.object(llm_server.downloader,'find_llama_server',return_value='server'),patch.object(llm_server.downloader,'model_ready',return_value=True),patch.object(llm_server.downloader,'model_matches',return_value=True),patch.object(llm_server.downloader,'model_path',return_value='model'),patch.object(o,'help_text',return_value=HELP),patch.object(o,'identity',return_value='key'):
            l=llm_server.LLM({**paths.DEFAULTS},log=lambda _:None)
            modes=[]
            def launch(exe,model,p,**kw):modes.append(p);l.base='http://127.0.0.1:1'
            def measure(_):
                mode=modes[-1][0]
                score={'auto':15,'cache16384_0':30,'cache14336_0':25,'cache12288_0':20,'cache10240_0':12,'cache8192_0':9,'cache7168_0':14,'cache6144_0':13,'cache4096_0':16,'auto_mtp':11,'cache8192_25':8,'cache8192_0_mtp':10}[mode]
                return {'seconds':score,'generation_tps':30,'prompt_tps':90,'draft_n':10 if 'mtp' in mode else 0}
            with patch('tune_pro.variants',return_value=[]),patch('multi_engine.candidates',return_value=[]),patch.object(l,'_launch',side_effect=launch),patch.object(l,'_wait',return_value=None),patch.object(o,'benchmark',side_effect=measure) as bm:
                l.start();self.assertEqual(l.n_cpu_moe,'cache8192_25');self.assertEqual(bm.call_count,12)
                self.assertTrue(Path(d,'llama-optimized-profiles.json').exists())
                l.stop();l.start();self.assertEqual(l.n_cpu_moe,'cache8192_25');self.assertEqual(bm.call_count,12);self.assertTrue(l.optimization['reused'])
    @patch('llm_optimizer.gpu_identity',new=lambda:'')
    def test_extended_cache_range(self):
        s=paths.DEFAULTS.copy()
        self.assertEqual(s['moe_cache_max_mib'],16384)
        profiles=o.candidates(s,HELP,'text')
        for size in (12288,14336,16384):
            mode=f'cache{size}_0'
            self.assertIn((mode,8192),profiles)
            self.assertIn((mode,8192),o.calibration_trials(s,HELP,profiles,('auto',8192)))
            self.assertEqual(web_ui.validate_settings({**web_ui.SETTING_DEFAULTS,'moe_cache_max_mib':size})['moe_cache_max_mib'],size)
            args=o.engine_args(s,HELP,mode,8192,'text')
            self.assertEqual(args[args.index('--moe-cache-mib')+1],str(size))
        self.assertFalse(any(o.cache_variant(m) and o.cache_variant(m)[0]>6144 for m,c in o.candidates({**s,'moe_cache_max_mib':6144},HELP,'text')))
        l=llm_server.LLM(s,log=lambda _:None)
        with patch('llm_server.subprocess.Popen') as spawn:
            with self.assertRaises(llm_server.LLMError):l._launch('server','model',('cache16384_0',8192))
            spawn.assert_not_called()
        with tempfile.TemporaryDirectory() as d,patch.object(paths,'SETTINGS',str(Path(d)/'settings.json')):
            for previous,expected in [(10240,16384),(6144,6144)]:
                Path(paths.SETTINGS).write_text(json.dumps({'moe_cache_max_mib':previous}))
                self.assertEqual(paths.load_settings()['moe_cache_max_mib'],expected)
            s=paths.load_settings();s['moe_cache_max_mib']=10240;paths.save_settings(s)
            self.assertEqual(paths.load_settings()['moe_cache_max_mib'],10240)
    def test_ui_fields(self):
        d=web_ui.SETTING_DEFAULTS.copy();self.assertEqual(web_ui.validate_settings(d),d)
        for k,v in [('moe_cache_max_mib',20000),('model_quant','bad'),('moe_cache',1)]:
            with self.assertRaises(ValueError):web_ui.validate_settings({**d,k:v})
if __name__=='__main__':unittest.main(verbosity=2)
