"""R9.7 regression tests, no network/LLM downloads. Browser fixture test is separate."""
import base64, json, threading
from unittest.mock import Mock,patch
from agent import Agent,select_excerpt
from browser import Browser,normalize_results
from web_ui import WebUI
Q='Какие мероприятия пройдут в Риге 31 декабря 2026 года и 1 января 2027 года? Самостоятельно изучи минимум пять релевантных источников на русском, латышском и английском языках. Укажи время, адреса, стоимость и прямые ссылки. При недостатке информации продолжай поиск.'
llm=Mock();llm.active_role='text';llm.active_context=8192;llm.estimate_prompt_tokens.return_value=2000
llm.last_finish_reason='length';llm.chat_stream.return_value=iter(['Короткий ответ'])
b=Mock();b.search_engine='auto';m=Mock();m.search.return_value=[]
a=Agent(llm,b,m,{'web_pages':3,'system':'test','model_switch_mode':'text','web_mode':'auto','max_new':4096})
assert a.required_sources(Q)==5
qs=a.initial_queries(Q);assert len(qs)>=3 and 'Rīga' in qs[0] and 'Riga' in qs[1] and 'Рига' in qs[2]
assert '2026' in qs[0] and '2027' in qs[0] and all(len(q)<180 for q in qs)
assert 'самостоятельно' not in qs[2].casefold()
assert '31 decembris 2027' not in qs[0]
old='Riga New Year celebration. Welcome 2026. December 31 2025. '*20
records={f'https://example.org/{i}': ('Old',old) if i==0 else (f'Event {i}',f'Riga New Year {2026}/{2027}. 31 December 2026, event {i}. 20:00. '+('Details about programme. '*50)) for i in range(7)}
records['https://example.org/mirror']=records['https://example.org/1']
urls=list(records)
b.search_batch.side_effect=[[{'url':u,'title':records[u][0]} for u in [urls[0],urls[1],urls[-1]]],[{'url':u,'title':records[u][0]} for u in urls[2:7]],[]]
order=[]
def fetch(urls,*args):
 order.append('fetch');return [{'url':u,'title':records[u][0],'text':records[u][1],'error':None} for u in urls]
b.fetch_batch.side_effect=fetch
llm.ensure_role.side_effect=lambda *a,**k:order.append('ensure')
result=a.answer([],Q,use_web=True)
first=next(result);assert 'реально прочитанные' in first and 'https://example.org/1' in first and 'mirror' not in first and 'https://example.org/0\n' not in first
assert order and all(x=='fetch' for x in order)
out=first+''.join(result)
assert order[-1]=='ensure' and 'Прочитанные фрагменты' in out and a.research_incomplete
assert len(a.last_sources)>=5 and not any(x['url']==urls[0] for x in a.last_sources)
assert llm.complete.call_count==0 and llm.chat_stream.call_count==1 and llm.chat_stream.call_args.kwargs['thinking'] is False
assert llm.chat_stream.call_args.kwargs['max_tokens']<=4096
m.search.assert_not_called()
# Old material must not contaminate a self-contained offline calculation.
llm.last_finish_reason='stop';llm.chat_stream.return_value=iter(['1687']);m.search.return_value=[{'text':'Рига Новый год программа','source':'','status':'verified'}]
assert ''.join(a.answer([{'role':'user','content':'Какие мероприятия в Риге?'},{'role':'assistant','content':'Рига Новый год'}],'Завод производит 120 деталей за 40 минут. Сколько деталей за 450 минут?',use_web=False))=='1687'
assert 'Рига' not in str(llm.chat_stream.call_args.args[0])
long='Advent concerts and holiday programme. '*250+'\n31 December 2026\nRiga New Year 2027. Free celebration at 21:00.\n'
assert '21:00' in select_excerpt(long,{'riga','new'},1000,True,'2027')
url='https://example.org/article';u=base64.urlsafe_b64encode(url.encode()).decode().rstrip('=')
assert normalize_results([{'href':'https://www.bing.com/ck/a?u=a1'+u,'title':'T'}],'bing',1)[0]['url']==url
w=object.__new__(WebUI);w.lock=threading.Lock();w.messages=[];w.append('\n','bot');assert not w.messages;w.append('Ответ','bot');w.append('\n','bot');assert len(w.messages)==1
print('OK: exact Riga test prompt, minimum relevant sources, multilingual queries, stale pages, content dedup, collect before model, visible sources, truncation fallback, offline context isolation, late calendar section, Bing redirect, blank messages')
