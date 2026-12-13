from unittest.mock import patch, Mock
from desktop_control import direct_action, validate, decode, execute, run
from multiagent import normalize

expected={'action':'open','app':'opera','url':'https://google.com'}
assert direct_action('открыть оперу и набрать в ней google.com')==expected
assert direct_action('Открой Opera и введи https://example.com/AbC')['url']=='https://example.com/AbC'
assert direct_action('Открой блокнот')['app']=='notepad'
assert direct_action('Объясни, как открыть оперу') is None
assert direct_action('открой оперу и удали файлы') is None
for bad in ({'action':'shell','cmd':'whoami'}, {'action':'open','app':'cmd','url':''}, {'action':'open','app':'opera','url':'file:///abc'}, {'action':'click','x':1001,'y':0}, {'action':'key','key':'win+r'}, {'action':'type','text':'x\n'}, {'action':'open','app':'opera','url':'https://user:pass@example.com'}):
    try:validate(bad);raise AssertionError(bad)
    except ValueError:pass
assert decode('```json\n{"action":"done","message":"ok"}\n```')['message']=='ok'
cfg=normalize({'name':'test','task':'test','control':True,'web':True,'verify':True,'all_screens':True})
assert cfg['control'] and cfg['screen'] and cfg['model']=='auto' and not cfg['web'] and not cfg['verify'] and not cfg['all_screens']
with patch('desktop_control.os.name','nt'),patch('desktop_control.find_app',return_value=r'C:\Opera\launcher.exe'),patch('desktop_control.subprocess.Popen') as pop:
    report=Mock();llm=Mock();screen=Mock();approve=Mock()
    assert run(llm,'открыть оперу и набрать в ней google.com',screen,lambda:False,approve,report)
    pop.assert_called_once_with([r'C:\Opera\launcher.exe','https://google.com'],shell=False)
    screen.assert_not_called();llm.chat_stream.assert_not_called()
    pop.reset_mock()
    try:execute(expected,lambda:True);raise AssertionError('stop ignored')
    except InterruptedError:pass
    pop.assert_not_called()
    try:execute(expected,lambda:False,lambda msg:False);raise AssertionError('approval ignored')
    except InterruptedError:pass
    pop.assert_not_called()
llm=Mock();llm.chat_stream.side_effect=[iter(['{"action":"click","x":500,"y":500}']),iter(['{"action":"done","message":"готово"}'])]
with patch('desktop_control.execute',return_value='clicked') as ex,patch('desktop_control.time.sleep'):
    # monotonic jumps to avoid real time delay in this mock test
    with patch('desktop_control.time.monotonic',side_effect=[0,2]):
        screen=Mock(return_value='data:image/png;base64,abc');approve=Mock();report=Mock()
        assert run(llm,'Нажми кнопку',screen,lambda:False,approve,report)
        assert screen.call_count==2 and ex.call_args.args[2] is approve
        assert llm.chat_stream.call_count==2
print('OK: direct Opera launch, action validation, local-only control, stop, approval, model action loop (mocked)')
# Real Manager routing: a direct request must not load a vision model or capture the screen.
import tempfile, queue
from types import SimpleNamespace
from multiagent import Manager
with tempfile.TemporaryDirectory() as tmp:
    app=SimpleNamespace(S={'system':'test'},llm=Mock(),set_status=Mock(),ask_human=Mock(),stop_flag=False,q=queue.Queue())
    m=Manager(app,tmp);m.command('agent_save',{'name':'Opera','task':'открыть оперу и набрать в ней google.com','control':True});i=m.snapshot()[0]['id']
    with patch('desktop_control.execute',return_value='Команда запуска передана Windows') as exe,patch('multiagent.desktop_data_url') as capture:
        m.run(m.get(i));exe.assert_called_once();capture.assert_not_called();app.llm.ensure_role.assert_not_called()
    assert m.get(i)['state']=='Команда передана (результат не проверен)' and 'передана Windows' in m.get(i)['result']
print('OK: Manager direct app launch bypasses model loading and screenshot')
