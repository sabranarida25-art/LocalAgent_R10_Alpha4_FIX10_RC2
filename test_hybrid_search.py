"""Offline regression tests for provider routing and source handling."""
import datetime
import os
import sys
import types
import unittest
from unittest.mock import Mock, MagicMock, patch

import agent
import hybrid_search as h


class Tests(unittest.TestCase):
    def test_native_first_and_wolfram(self):
        s=Mock();s.search.return_value={'results':[{'url':'https://www.wolframalpha.com/input?i=x','content':'Result: 4'}]}
        with patch('searx_runtime.service',return_value=s):
            rows=h.search_one('2+2',math=True)
            self.assertTrue(rows[0]['_wa']);s.search.assert_called_once_with('2+2',engines='wolframalpha')
        s.reset_mock()
        with patch('searx_runtime.service',return_value=s):
            self.assertFalse(h.search_one('weather')[0].get('_wa'));s.search.assert_called_once_with('weather')
    def test_ddgs_fallback(self):
        s=Mock();s.search.side_effect=RuntimeError('test native outage')
        ddgs=MagicMock();ddgs.return_value.__enter__.return_value.text.return_value=[{'href':'https://example.org'}]
        module=types.ModuleType('ddgs');module.DDGS=ddgs
        with patch('searx_runtime.service',return_value=s),patch.dict(sys.modules,{'ddgs':module}):
            self.assertEqual(h.search_one('test'),[{'href':'https://example.org'}])
        ddgs.assert_called_once_with(timeout=5)
    def test_dates(self):
        self.assertEqual(datetime.datetime.fromtimestamp(h.date_timestamp('2026-10-10')).date(),datetime.date(2026,10,10))
        self.assertIsNone(h.date_timestamp('bad'));self.assertEqual(h.date_timestamp(123),123)
    def test_dedup_and_exact_subject(self):
        a=agent.Agent(Mock(),Mock(),Mock(),{'work_mode':'Быстрый ответ'},log=Mock(),status=Mock())
        a.refine_queries=Mock(return_value=[])
        rows=[{'url':'https://example.org/a?utm_source=x'},{'url':'https://example.org/a'},{'url':'https://example.org/b'},{'url':'https://example.org/c'}]
        def read(url):
            body='Radeon VII Vulkan benchmark results. '*30 if '/b' not in url else 'Radeon RX 7800 graphics benchmark. '*30
            return {'url':url,'title':'Test','text':body,'date':h.date_timestamp('2026-01-02')}
        with patch('hybrid_search.search_one',return_value=rows),patch('hybrid_search.read_one',side_effect=read) as rd:
            result=h.collect(a,['test'],'Radeon VII benchmark',3)
        self.assertEqual(rd.call_count,3);self.assertEqual(len(result),1)
        self.assertIn('Radeon VII',result[0]['excerpt']);self.assertIn('02.01.2026',a.build_context('test',[],[],result))
    def test_wa_direct_evidence(self):
        a=agent.Agent(Mock(),Mock(),Mock(),{'work_mode':'Быстрый ответ'},log=Mock(),status=Mock())
        with patch('hybrid_search.search_one',return_value=[{'url':'https://www.wolframalpha.com/input?i=x','title':'Wolfram Alpha','content':'Result: 4','_wa':True}]),patch('hybrid_search.read_one') as read:
            out=h.collect(a,['test'],'реши уравнение',3)
        self.assertEqual(out[0]['provider'],'Wolfram Alpha');read.assert_not_called()
    def test_local_and_offline(self):
        self.assertTrue(agent.local_transform('Переведи: Guten Tag'))
        self.assertFalse(agent.local_transform('Найди в интернете перевод'))
        self.assertTrue(agent.offline_requested('без интернета'))
        self.assertFalse(h.public_url('http://127.0.0.1/'));self.assertFalse(h.public_url('file:///etc/passwd'))
        self.assertEqual(h.parallel(lambda _:1,[1],1,0,lambda:True),[])
    def test_agent_auto_skip_and_native_success(self):
        b=Mock();b.supports_visual_research=True;b.search_engine='auto'
        llm=Mock();llm.active_context=8192;llm.last_finish_reason='stop';llm.chat_stream.side_effect=lambda *a,**k:iter(['Готовый ответ'])
        llm.complete.return_value='{"search":false,"queries":[]}'
        mem=Mock();mem.search.return_value=[]
        a=agent.Agent(llm,b,mem,{'web_pages':3,'system':'test','model_switch_mode':'text','web_mode':'auto','max_new':512},log=Mock(),status=Mock())
        with patch('hybrid_search.collect') as collect:
            self.assertEqual(''.join(a.answer([],'Объясни понятие переменной',use_web=True)),'Готовый ответ');collect.assert_not_called();llm.complete.assert_called_once()
        rows=[dict(url=f'https://example.org/{i}',title=f'Source {i}',date=None,excerpt='Fact',facts=[]) for i in range(3)]
        with patch('hybrid_search.collect',return_value=rows),patch('browser_research.VisualResearch.run') as visual:
            out=''.join(a.answer([],'Найди сведения в интернете',use_web=True))
            visual.assert_not_called();self.assertIn('Source 0',out);self.assertEqual(a.last_sources,rows)
        self.assertTrue(all(call.args[0]!='vision' for call in llm.ensure_role.call_args_list))
    def test_actual_vendor_dependencies(self):
        try:import ddgs, trafilatura, httpx
        except ImportError as e:
            if os.environ.get('REQUIRE_VENDOR_TESTS')=='1':raise
            self.skipTest(str(e))
        self.assertTrue(hasattr(ddgs,'DDGS'));self.assertTrue(hasattr(httpx,'Client'))
        body='This is an independently authored test article containing meaningful words and facts. '*70
        html='<html><head><title>Test article</title></head><body><article><h1>Test article</h1><p>'+body+'</p></article></body></html>'
        doc=trafilatura.bare_extraction(html,url='https://example.org/test',include_comments=False,include_tables=True)
        self.assertTrue(doc and len(doc.text or '')>200)

if __name__=='__main__':unittest.main()
