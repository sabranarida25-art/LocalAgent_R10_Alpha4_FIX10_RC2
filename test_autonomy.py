"""R8 regressions. Real HTTP elsewhere; Windows actions and inference mocked here."""
from unittest.mock import Mock,patch
from desktop_control import run,validate,resolve_installed,direct_action,is_desktop_request
from agent import Agent,offline_requested
assert is_desktop_request('Открой программу Paint')
assert not is_desktop_request('Объясни, как открыть программу Paint')
assert direct_action('Открой программу Paint')=={'action':'open_installed','name':'Paint'}
assert validate({'action':'type','text':'Привет, Grüße, Rīga'})['text']=='Привет, Grüße, Rīga'
with patch('desktop_control.installed_entries',return_value={'paint':'C:/Paint.exe','word 365':'C:/Word.lnk'}):
    assert resolve_installed('Paint')=='C:/Paint.exe'
    assert resolve_installed('Word')=='C:/Word.lnk'
    try:resolve_installed('C:/Windows/cmd.exe');raise AssertionError('arbitrary path accepted')
    except ValueError:pass
llm=Mock();llm.chat_stream.side_effect=[iter(['wrong json']),iter(['{"action":"blocked","message":"не вижу"}']),iter(['{"action":"click","x":10,"y":10}']),iter(['{"action":"click","x":20,"y":20}']),iter(['{"action":"done","message":"проверено"}'])]
with patch('desktop_control.execute',side_effect=[RuntimeError('target not available'),'clicked']) as execute,patch('desktop_control.time.monotonic',side_effect=[0,2]),patch('desktop_control.observe_controls',return_value=[{'label':'Test button','x':20,'y':20}]):
    assert run(llm,'Нажми кнопку',lambda _: 'data:image/png;base64,abc',lambda:False,lambda _:True,Mock())
    assert execute.call_count==2 and llm.chat_stream.call_count==5
    assert 'Test button' in str(llm.chat_stream.call_args.args[0])
print('OK: R8 routing, installed app discovery, Unicode validation, invalid JSON/blocked/failed action recovery, UIA context')
llm=Mock();llm.active_role='fast';llm.chat_stream.side_effect=[iter(['Не знаю.']),iter(['Повторный ответ'])]
m=Mock();m.search.return_value=[]
a=Agent(llm,Mock(),m,{'system':'test','model_switch_mode':'auto','web_mode':'never'})
with patch('model_status.specialist_status',return_value=(True,'test fixture',True)):
    assert 'Повторный ответ' in ''.join(a.answer([], 'Переведи: test',use_web=False))
assert llm.ensure_role.call_args.args[0]=='text'
assert offline_requested('Ответь, не используй интернет')
assert a.plan_web('Найди цену, не используй интернет')==[]
assert a.post_verify('Без интернета','ответ')==[]
print('OK: R8 answer recovery with primary model and explicit offline override')
