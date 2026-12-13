from unittest.mock import Mock
from browser import Browser
from agent import Agent
from multiagent import normalize
from types import SimpleNamespace
assert normalize(dict(name='x',task='x',screen=True,web=True,model='auto'))['model']=='auto'
b=Browser(lambda _:False); b.status=Mock()
class Buttons:
    def __init__(self, pattern, button): self.pattern=pattern; self.button=button
    def count(self): return int(bool(self.pattern.fullmatch(self.button.label)))
    def nth(self,i): return self.button
class Button:
    def __init__(self,label): self.label=label;self.click=Mock()
    def is_visible(self): return True
class Frame:
    url='https://consent.google.de/'
    def __init__(self,button):self.button=button
    def locator(self,scope):return self
    def get_by_role(self,role,name):return Buttons(name,self.button)
btn=Button('Alle akzeptieren');page=SimpleNamespace(url=Frame.url,frames=[Frame(btn)])
assert not b._cookie_dialog(page);btn.click.assert_not_called()
b.accept_cookies=True;assert b._cookie_dialog(page);btn.click.assert_called_once();assert not b._cookie_dialog(page)
b.accept_cookies=False;btn=Button('Alle ablehnen');page=SimpleNamespace(url=Frame.url,frames=[Frame(btn)]);assert b._cookie_dialog(page)
btn=Button('Buy now');page=SimpleNamespace(url=Frame.url,frames=[Frame(btn)]);b.accept_cookies=True;assert not b._cookie_dialog(page)
b=Mock();b.search_engine='auto';b.search_batch.side_effect=[[{'url':'https://example.com/irrelevant'}],[{'url':f'https://example.com/{i}'} for i in range(5)],[]];b.fetch_batch.side_effect=lambda urls,*args:[{'url':u,'title':'Test','text':('Radeon RX 7800 Vulkan benchmark. ' if 'irrelevant' in u else 'Radeon VII Vulkan benchmark results. ')*20+u} for u in urls]
l=Mock();l.complete.return_value='{"queries":["Radeon VII Vulkan benchmark","Radeon VII llama-bench"]}'
a=Agent(l,b,Mock(),{'web_pages':3});q='Изучи минимум пять источников Radeon VII Vulkan';rows=a.gather_web(['Radeon VII'],q);assert len(rows)==5 and not a.research_incomplete;assert all('irrelevant' not in x['url'] for x in rows);assert b.search_batch.call_count>=2
b.search_batch.side_effect=None;b.search_batch.return_value=[];assert not a.gather_web(['test'],q) and a.research_incomplete
print('OK: independent Auto selection, cookie opt-in/reject/no unrelated click, exact subject filter, repeat research, requested minimum, incomplete status')
