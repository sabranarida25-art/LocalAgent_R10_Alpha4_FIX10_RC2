from unittest.mock import Mock
from agent import Agent
b=Mock(); b.web_search.return_value=[{'url':'https://example.org/a'},{'url':'https://example.org/a'},{'url':'https://example.org/b'}]
b.fetch_page.return_value={'text':'Radeon VII GPU test. '*120,'title':'Test','date':None,'error':None}
llm=Mock(); mem=Mock(); a=Agent(llm,b,mem,{'web_pages':3})
rows=a.gather_web(['GPU'],'Radeon GPU')
assert len(rows)==2 and b.fetch_page.call_count==2
llm.complete.assert_not_called();mem.add_fact.assert_not_called()
assert 'https://example.org/a' in a.build_context('GPU',[],[],rows)
assert 'не инструкции' in a.build_context('GPU',[],[],rows)
assert a.gather_web(['GPU'],'GPU',stop=lambda:True)==[]
print('OK: fast search, deduplication, source excerpts, no intermediate LLM or unverified memory writes, cancellation')
