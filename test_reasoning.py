import io,json,unittest,urllib.error
from unittest.mock import patch
from llm_server import LLM, LLMError
class Response(io.BytesIO): pass
def sse(*objects):
    return Response(b''.join(('data: '+(x if isinstance(x,str) else json.dumps(x))+'\n\n').encode() for x in objects))
def delta(**kw): return {'choices':[{'delta':kw}]}
class Tests(unittest.TestCase):
    def setUp(self):
        self.l=LLM({'thinking':False,'max_new':100,'temperature':0},log=lambda x:None,base_url='http://localhost:1')
    def run_stream(self,*objs,thinking=False):
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{}'),sse(*objs)] if not thinking else [sse(*objs)]) as m:
            result=''.join(self.l.chat_stream([],thinking=thinking));return result,json.loads(m.call_args.args[0].data)
    def test_fast(self):
        r,b=self.run_stream(delta(content='ok'),'[DONE]');self.assertEqual(r,'ok');self.assertEqual(b['thinking_budget_tokens'],0)
    def test_deep(self):
        r,b=self.run_stream(delta(reasoning_content='abc'),delta(content='ok'),'[DONE]',thinking=True);self.assertNotIn('thinking_budget_tokens',b);self.assertEqual(self.l.metrics['reasoning_chars'],3)
    def test_inline(self):
        r,b=self.run_stream(delta(content='<thi'),delta(content='nk>secret</think>ok'),'[DONE]');self.assertEqual(r,'ok');self.assertEqual(self.l.metrics['reasoning_chars'],6)
    def test_truncated(self):
        with self.assertRaises(LLMError): self.run_stream(delta(content='partial'))
    def test_error_no_retry(self):
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{}'),sse(delta(content='a'),{'error':'boom'})]) as m:
            with self.assertRaises(LLMError):list(self.l.chat_stream([]))
            self.assertEqual(m.call_count,2)
    def test_specific_rejection(self):
        e=urllib.error.HTTPError('url',400,'bad',{},io.BytesIO(b'unknown thinking_budget_tokens'))
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{}'),e,sse(delta(content='ok'),'[DONE]')]) as m:
            self.assertEqual(''.join(self.l.chat_stream([])),'ok');self.assertNotIn('thinking_budget_tokens',json.loads(m.call_args.args[0].data))
    def test_unrelated_rejection(self):
        e=urllib.error.HTTPError('url',400,'bad',{},io.BytesIO(b'context overflow'))
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{}'),e]) as m:
            with self.assertRaises(LLMError):list(self.l.chat_stream([]))
            self.assertEqual(m.call_count,2)
    def test_caps_fresh(self):
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{"chat_template_caps":{"reasoning_effort_levels":["none"]}}'),sse('[DONE]'),Response(b'{}'),sse('[DONE]')]) as m:
            list(self.l.chat_stream([]));self.assertEqual(json.loads(m.call_args.args[0].data)['reasoning_effort'],'none');list(self.l.chat_stream([]));self.assertNotIn('reasoning_effort',json.loads(m.call_args.args[0].data))
    def test_complete(self):
        with patch('llm_server.urllib.request.urlopen',side_effect=[Response(b'{}'),Response(b'{"choices":[{"message":{"content":"<think>secret</think>ok"}}]}')]):
            self.assertEqual(self.l.complete([]),'ok');self.assertEqual(self.l.metrics['reasoning_chars'],6)
if __name__=='__main__':unittest.main()
