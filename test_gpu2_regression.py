import unittest
from unittest.mock import Mock, patch
import agent, hybrid_search as h, llm_server

class Regression(unittest.TestCase):
    def make(self):
        b=Mock(); b.supports_visual_research=True; b.search_engine='auto'
        l=Mock();l.active_context=8192;l.last_finish_reason='stop';l.chat_stream.side_effect=lambda *a,**k:iter(['Ответ']);l.estimate_prompt_tokens.return_value=300
        m=Mock();m.search.return_value=[]
        return agent.Agent(l,b,m,{'web_pages':3,'system':'test','model_switch_mode':'text','web_mode':'auto','max_new':512},log=Mock(),status=Mock())
    def test_numeric_query(self):
        a=self.make();q='Глубокий анализ производительности AMD Radeon VII 16GB GGUF 14B 32B 35B llama.cpp Vulkan Windows 11'
        for term in ('16GB','14B','32B','35B','11'):
            self.assertIn(term,a.initial_queries(q)[0])
    def test_subject_filter(self):
        self.assertFalse(h.relevant_page('Последняя версия llama.cpp','Google Translate'))
        self.assertTrue(h.relevant_page('Последняя версия llama.cpp','llama.cpp releases'))
    def test_previous_history(self):
        a=self.make(); history=[{'role':'user','content':'Radeon VII benchmark'},{'role':'assistant','content':'Previous evidence 123'}]
        list(a.answer(history,'Сравни результаты своего предыдущего исследования',use_web=False))
        self.assertIn('Previous evidence 123',str(a.llm.chat_stream.call_args.args[0]))
    def test_partial_sources_no_vl(self):
        a=self.make();rows=[dict(url='https://example.org/a',title='Evidence',excerpt='Facts',facts=[])]
        with patch('hybrid_search.collect',return_value=rows),patch('browser_research.VisualResearch.run') as visual:
            list(a.answer([],'Найди сведения в интернете',use_web=True));visual.assert_not_called();self.assertEqual(a.last_sources,rows)
    def test_empty_sources_dom(self):
        a=self.make();a.gather_web=Mock(return_value=[])
        with patch('hybrid_search.collect',return_value=[]),patch('browser_research.VisualResearch.run') as visual:
            list(a.answer([],'Найди сведения в интернете',use_web=True));visual.assert_not_called();a.gather_web.assert_called_once()
    def test_release(self):
        r=Mock();r.json.return_value={'tag_name':'b123','html_url':'https://github.com/ggml-org/llama.cpp/releases/tag/b123','published_at':'2026-01-01T00:00:00Z','assets':[{'name':'llama-b123-bin-win-vulkan-x64.zip'}]}
        with patch('httpx.Client') as client:
            client.return_value.__enter__.return_value.get.return_value=r
            self.assertIn('win-vulkan-x64',h.official_release('latest')['excerpt'])
    def test_cache(self):
        l=llm_server.LLM({'max_new':200,'temperature':.3,'thinking':False});self.assertTrue(l._body([],None,None,False,False)['cache_prompt'])
if __name__=='__main__':unittest.main()
