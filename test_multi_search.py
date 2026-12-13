from unittest.mock import Mock
from browser import Browser, SEARCH_ENGINES, search_selection, merge_search_results
from agent import Agent
assert len(search_selection('auto',[]))==6
assert search_selection('manual',['bing','brave','invalid'])==['bing','brave']
assert search_selection('manual',[])==[]
groups=[[{'url':'https://example.org/a?utm_source=x'},{'url':'https://example.org/b'}],[{'url':'https://example.org/a'},{'url':'https://example.net/c'}]]
assert len(merge_search_results(groups,10))==3
b=Browser(lambda _:False,search_engine='manual'); b.search_selected=['bing','brave']; b._navigate_batch=Mock(side_effect=lambda jobs,*args:{key:[{'url':'https://example.org/'+meta[0]}] for key,url,meta in jobs})
assert len(b._multi_search(['test'],10,None))==2
jobs=b._navigate_batch.call_args.args[0];assert len(jobs)==2 and all('google' not in job[1] for job in jobs)
b.search_engine='auto';b._multi_search(['test'],10,None);assert len(b._navigate_batch.call_args.args[0])==6
b=Mock(); b.search_engine='auto';b.search_batch.return_value=[{'url':f'https://example.org/{i}'} for i in range(10)]
b.fetch_batch.side_effect=lambda urls,*args:[{'url':u,'text':'Relevant GPU evidence. '*100+u,'error':None} for u in urls]
a=Agent(Mock(),b,Mock(),{'web_pages':3});rows=a.gather_web(['GPU'],'GPU evidence')
assert len(rows)==6 and b.fetch_batch.call_count==2
assert all(len(c.args[0])<=4 for c in b.fetch_batch.call_args_list)
a.llm.complete.assert_not_called(); a.mem.add_fact.assert_not_called()
assert a.gather_web(['GPU'],'GPU',stop=lambda:True)==[]
print('OK: six engines, manual exclusion, auto selection, URL deduplication, four-page batches, source collection before analysis, cancellation')
