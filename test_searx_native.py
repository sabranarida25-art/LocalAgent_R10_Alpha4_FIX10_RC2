"""Offline process lifecycle regression using real loopback HTTP and a fixture worker.
This tests the launcher, not SearXNG's external engines. searx_smoke.py is the native test.
"""
import http.server
import json
import os
from pathlib import Path
import sys
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import httpx
from unittest.mock import patch

from searx_runtime import SearchService, SearchError


def fixture(ready):
    token=os.environ['LOCALAGENT_SEARCH_TOKEN']
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_GET(self):
            if self.headers.get('X-LocalAgent-Token')!=token:
                self.send_response(403);self.end_headers();return
            url=urllib.parse.urlsplit(self.path)
            if url.path=='/healthz':obj={'ok':True}
            else:
                p=urllib.parse.parse_qs(url.query)
                obj={'results':[{'url':'https://example.org','title':p.get('q',[''])[0],'content':p.get('engines',[''])[0]}],'answers':[],'pid':os.getpid()}
            body=json.dumps(obj,ensure_ascii=False).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    def monitor():
        os.read(sys.stdin.fileno(),1);os._exit(0)
    threading.Thread(target=monitor,daemon=True).start()
    r=Path(ready);t=r.with_suffix('.tmp');t.write_text(json.dumps({'port':server.server_port}));t.replace(r)
    server.serve_forever()


class FixtureService(SearchService):
    def _command(self,ready,config):
        return [sys.executable,str(Path(__file__).resolve()),'--fixture',str(ready)]


class Tests(unittest.TestCase):
    def test_real_process_lifecycle_json_and_restart(self):
        with tempfile.TemporaryDirectory() as d:
            s=FixtureService(d)
            try:
                self.assertIsNone(s.proc) # no unnecessary process
                base,token=s.start();p=s.proc
                self.assertTrue(base.startswith('http://127.0.0.1:'))
                self.assertEqual(s.client.get(base+'/healthz').status_code,403)
                data=s.search('Проверка + 2',engines='wolframalpha')
                self.assertEqual(data['results'][0]['title'],'Проверка + 2')
                self.assertEqual(data['results'][0]['content'],'wolframalpha')
                with patch.object(s.client,'get',side_effect=AssertionError('cache should avoid HTTP')):
                    self.assertEqual(s.search('Проверка + 2',engines='wolframalpha'),data)
                p.terminate();p.wait(timeout=5)
                data2=s.search('new query');p2=s.proc
                self.assertNotEqual(data['pid'],data2['pid']);self.assertIsNot(p,p2)
            finally:s.close()
            self.assertIsNotNone(p2.poll());self.assertIsNone(s.proc)
            with self.assertRaises(SearchError):s.start()
    def test_readiness_probe_is_retried_and_cache_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            s=FixtureService(d, startup_timeout=5)
            original=s.client.get
            count=[0]
            def flaky(url,*args,**kwargs):
                if url.endswith('/healthz') and count[0]==0:
                    count[0]+=1
                    raise httpx.ConnectError('test startup race')
                return original(url,*args,**kwargs)
            try:
                with patch.object(s.client,'get',side_effect=flaky):
                    s.start()
                self.assertEqual(count[0],1)
                original_data=s.search('cached')
                original_data['results'][0]['title']='mutated'
                self.assertEqual(s.search('cached')['results'][0]['title'],'cached')
            finally:s.close()
            with self.assertRaises(SearchError):s.search('cached')

    def test_startup_error_preserves_child_traceback(self):
        class BadService(SearchService):
            def _command(self, ready, config):
                return [sys.executable,'-c','raise RuntimeError("actual-child-diagnostic")']
        with tempfile.TemporaryDirectory() as d:
            s=BadService(d, startup_timeout=5)
            try:
                with self.assertRaisesRegex(SearchError,'actual-child-diagnostic'):
                    s.start()
                self.assertIsNone(s.proc);self.assertIsNone(s.tmp)
            finally:s.close()

    def test_missing_bundle_and_cooldown(self):
        with tempfile.TemporaryDirectory() as d:
            s=SearchService(d)
            try:
                with self.assertRaises(SearchError):s.start()
                self.assertGreater(s.retry_after,time.monotonic())
                self.assertIsNone(s.proc);self.assertIsNone(s.tmp)
                with self.assertRaises(SearchError):s.start()
            finally:s.close()
    def test_worker_startup_failure_has_clean_exit(self):
        # Import failure while parent's stdin pipe stays open must not trigger
        # CPython buffered-reader shutdown abort or hang.
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            shutil.copy2(Path(__file__).with_name('searx_worker.py'),root/'searx_worker.py')
            (root/'searx').mkdir()
            (root/'searx'/'__init__.py').write_text('',encoding='utf-8')
            (root/'searx'/'webapp.py').write_text('raise RuntimeError("intentional startup failure")',encoding='utf-8')
            env=dict(os.environ,LOCALAGENT_SEARCH_TOKEN='test')
            cmd=[sys.executable,str(root/'searx_worker.py'),'--ready',str(root/'ready.json'),'--config',str(root/'settings.yml')]
            with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) as proc:
                try:
                    self.assertEqual(proc.wait(timeout=10),1)
                    err=proc.stderr.read().decode('utf-8','replace')
                    self.assertIn('intentional startup failure',err)
                    self.assertNotIn('Fatal Python error',err)
                    self.assertFalse((root/'ready.json').exists())
                finally:
                    if proc.poll() is None: proc.kill();proc.wait(timeout=5)

    def test_config(self):
        import yaml
        import tomllib
        root=Path(__file__).resolve().parent/'vendor'/'searxng_native'
        for path in root.rglob('*.toml'):
            with path.open('rb') as f: tomllib.load(f)
        with (root/'limiter.toml').open('rb') as f: limiter=tomllib.load(f)
        self.assertEqual(limiter['botdetection']['ip_lists']['pass_ip'],['127.0.0.1','::1'])
        cfg=yaml.safe_load((root/'settings.yml').read_text(encoding='utf-8'))
        self.assertIn('json',cfg['search']['formats']);self.assertFalse(cfg['server']['limiter']);self.assertFalse(cfg['valkey']['url'])
        wa=next(x for x in cfg['engines'] if x['name']=='wolframalpha');self.assertFalse(wa['disabled'])
        self.assertIn('CACHE.set(key="token"',(root/'searx'/'engines'/'wolframalpha_noapi.py').read_text(encoding='utf-8'))

if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--fixture':fixture(sys.argv[2])
    else:unittest.main()
