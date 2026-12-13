import tempfile, queue
from types import SimpleNamespace
from unittest.mock import Mock, patch
from multiagent import Manager,normalize
from pathlib import Path
import subprocess, shutil
cfg=normalize(dict(name='test',task='test',screen=True,web=True,all_screens=True,verify=True));assert cfg['screen'] and cfg['web'] and cfg['all_screens'] and not cfg['verify']
with tempfile.TemporaryDirectory() as tmp:
 a=SimpleNamespace(S={'system':'test','web_pages':6},llm=Mock(),stop_flag=False,set_status=Mock(),_update_active_badge=Mock(),q=queue.Queue())
 m=Manager(a,tmp);m.command('agent_save',dict(name='test',task='найди факты',model='vision',screen=True,web=True));p=m.snapshot()[0];i=p['id'];assert m.get(i)['web'];assert Manager(a,tmp).get(i)['web'];a.llm.chat_stream.return_value=iter(['ok']); b=Mock()
 with patch.object(m,'_wait_screen',return_value=True),patch.object(m,'capture',return_value='data:image/png;base64,private'),patch.object(m,'_browser',return_value=b),patch('agent.Agent.gather_web',return_value=[dict(title='Source',url='https://example.com',facts=[],excerpt='fact')]) as gather:
  m.run(m.get(i));assert gather.call_args.args==(['факты'],'найди факты');assert 'https://example.com' in a.llm.chat_stream.call_args.args[0][-1]['content'][0]['text'];assert m.get(i)['result']=='ok'
print('OK: combined screen/web persists and searches explicit task only; local multimodal answer')
html=Path('local-agent-pro.html').read_text();fn=html.split('function agentFlags(){',1)[1].split('\nfor(const id',1)[0];assert all(x+'State' in html for x in ['agentScreen','agentControl','agentAllScreens','agentWeb','agentVerify'])
if shutil.which('node'):
 js="const ids=['agentScreen','agentControl','agentAllScreens','agentWeb','agentVerify','agentModel'];const els={};for(const id of ids){els[id]={checked:false};els[id+'State']={classList:{toggle(){}}};}const $=id=>els[id];function agentFlags(){"+fn+"\n$('agentScreen').checked=true;agentFlags();$('agentWeb').checked=true;agentFlags();if(!$('agentScreen').checked||!$('agentWeb').checked||$('agentWebState').textContent!=='ВКЛ')throw Error('combination');$('agentAllScreens').checked=true;agentFlags();if(!$('agentAllScreens').checked)throw Error('all screens');"
 subprocess.run(['node','-e',js],check=True)
 print('OK: JavaScript checkbox combination and status')
