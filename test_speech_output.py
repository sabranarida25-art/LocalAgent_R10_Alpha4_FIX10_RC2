from speech_output import Speaker, clean_text
from unittest.mock import patch, Mock
import speech_output as m, time, json
assert clean_text('## Привет **мир**\n```py\nx=1\n```\n[сайт](https://example.com)')=='Привет мир Код пропущен. сайт'
s=Speaker()
for v in [None,{'text':'x','lang':'bad'},{'text':'x','rate':99}]:
 try:s.speak(v);raise AssertionError('invalid accepted')
 except ValueError:pass
p=Mock();p.communicate.return_value=(b'',b'');p.returncode=0;p.poll.return_value=0
with patch.object(m.os,'name','nt'),patch.object(m.subprocess,'Popen',return_value=p) as spawn:
 s.speak({'text':'Привет Welt','lang':'windows','rate':1,'volume':70})
 for _ in range(100):
  if not s.snapshot()['active']:break
  time.sleep(.01)
 assert s.snapshot()['status']=='Чтение завершено'
 assert json.loads(p.communicate.call_args.args[0])['text']=='Привет Welt'
 assert 'Привет' not in str(spawn.call_args)
s.stop();assert not s.snapshot()['active']
print('OK: speech text cleanup, validation, Unicode payload, completion, stop (mock Windows process)')

from neural_voice import detect,chunks
assert detect('Привет')=='ru' and detect('Šodien')=='lv' and detect('Das ist gut')=='de'
assert ''.join(chunks('a'*800))=='a'*800
with patch('audio_runtime.run_audio') as run:
 s._neural(s.seq,{'text':'Привет','lang':'auto','speaker':'aidar','rate':0,'volume':80})
 assert run.call_args.args[1]=='tts_ru' and run.call_args.kwargs['extra']['speaker']=='aidar'
 assert s.snapshot()['status']=='Чтение завершено'
print('OK: neural routing, chunking, voice selection (mock inference)')
