"""Integration smoke against the actual bundled native webapp; no live search needed."""
import json
from searx_runtime import SearchService, WEB_ENGINES

def run(bundle=None, log=print):
    s=SearchService(bundle,logger=log)
    workers=[]
    try:
        base,token=s.start(); workers.append(s.proc)
        headers={'X-LocalAgent-Token':token}
        assert s.client.get(base+'/healthz').status_code==403, 'Loopback auth missing'
        assert s.client.get(base+'/search',params={'q':'random int','format':'json'}).status_code==403
        cfg=s.client.get(base+'/config',headers=headers); cfg.raise_for_status()
        names={e['name'] for e in cfg.json()['engines'] if e['enabled']}
        expected=set(WEB_ENGINES.split(','))|{'wolframalpha'}
        assert expected.issubset(names),f'Native engines missing: {expected-names}'
        status=s.client.get(base+'/localagent/status',headers=headers); status.raise_for_status()
        processors=set(status.json()['engines'])
        assert expected.issubset(processors), f'Engine initialization failed: {expected-processors}'
        for query in ('random int','random uuid'):
            data=s.search(query,engines='duckduckgo')
            assert data.get('answers'),f'Native JSON answerer returned no answer: {data}'
            assert isinstance(data.get('results'),list)
        first=s.proc
        first.terminate();first.wait(timeout=10)
        base2,token2=s.start(); workers.append(s.proc)
        assert token2!=token and s.proc is not first
        data=s.search('random color',engines='duckduckgo')
        assert data.get('answers'),f'Restart JSON failed: {data}'
        result={'ok':True,'engines':sorted(names),'json':True,'authenticated':True,'restart':True,'registered_engines':sorted(processors),'pids':[p.pid for p in workers]}
    finally:
        s.close()
    assert all(p.poll() is not None for p in workers),'Worker left running'
    log('Native SearXNG smoke OK: '+json.dumps(result,ensure_ascii=False))
    return result

if __name__=='__main__':
    import traceback
    from pathlib import Path
    messages=[]
    def log(msg):
        messages.append(str(msg));print(msg,flush=True)
    try:
        report=run(log=log)
    except Exception:
        report={'ok':False,'error':traceback.format_exc()}
        print(report['error'],flush=True)
    report['log']=messages
    Path('searx-native-smoke.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    raise SystemExit(0 if report.get('ok') else 1)
