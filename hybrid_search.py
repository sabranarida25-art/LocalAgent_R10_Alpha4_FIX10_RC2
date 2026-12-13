"""Public web fast path. No browser cookies or authenticated sessions are used."""
import concurrent.futures as cf
import ipaddress, socket, time, urllib.parse, datetime, re, hashlib
import searx_runtime

MODES={'Быстрый ответ':(2,4,25),'Обычный режим':(6,8,50),'Глубокий анализ':(25,12,100),'Проверка источников':(25,12,100)}

def public_url(url):
    try:
        p=urllib.parse.urlsplit(url)
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password or p.port not in (None,80,443):return False
        addrs=socket.getaddrinfo(p.hostname,p.port or (443 if p.scheme=='https' else 80),type=socket.SOCK_STREAM)
        return bool(addrs) and all(ipaddress.ip_address(a[4][0]).is_global for a in addrs)
    except (ValueError,OSError):return False

def math_query(question):
    """Only explicit computational questions; never send arbitrary documents to WA."""
    return bool(re.search(r"wolfram\s*alpha|wolframalpha|\b(?:интеграл\w*|производн\w*|уравнени\w*|integral|derivative|equation|solve|gleichung)\b", question, re.I))


def search_one(query, math=False, log=None):
    log=log or (lambda _:None)
    if math:
        try:
            data=searx_runtime.service(log).search(query,engines='wolframalpha')
            rows=[dict(x,_wa=True) for x in data['results'] if isinstance(x,dict) and x.get('content')]
            if rows:
                log('Wolfram Alpha: получено результатов '+str(len(rows)))
                return rows
        except Exception as e:log('Wolfram Alpha недоступен: '+str(e)[:160])
    try:
        data=searx_runtime.service(log).search(query)
        rows=[x for x in data['results'] if isinstance(x,dict) and x.get('url')]
        if rows:return rows
        log('SearXNG: нет результатов; резерв DDGS')
    except Exception as e:log('SearXNG → DDGS: '+str(e)[:160])
    from ddgs import DDGS
    with DDGS(timeout=5) as d:
        return d.text(query,max_results=12)


def date_timestamp(value):
    if not value:return None
    if isinstance(value,(int,float)):return value
    try:return datetime.datetime.combine(datetime.date.fromisoformat(str(value)[:10]),datetime.time()).timestamp()
    except (ValueError,TypeError,OverflowError):return None

def read_one(url):
    import httpx, trafilatura
    from browser import looks_blocked
    deadline=time.monotonic()+10
    with httpx.Client(timeout=5,follow_redirects=False,trust_env=False) as client:
        for _ in range(4):
            if time.monotonic()>=deadline:return None
            if not public_url(url):return None
            with client.stream('GET',url,headers={'User-Agent':'LocalAgent/10 (public research)'}) as r:
                if r.is_redirect:
                    url=urllib.parse.urljoin(url,r.headers.get('location',''));continue
                if r.status_code!=200 or 'html' not in r.headers.get('content-type','').lower():return None
                buf=bytearray()
                for chunk in r.iter_bytes():
                    buf.extend(chunk)
                    if len(buf)>2_000_000 or time.monotonic()>=deadline:return None
                html=bytes(buf).decode(r.encoding or 'utf-8',errors='replace')
            doc=trafilatura.bare_extraction(html,url=url,include_comments=False,include_tables=True)
            if not doc:return None
            text=doc.text or ''; title=doc.title or url
            if len(text)<200 or looks_blocked(title,url,text[:1000]):return None
            return {'url':url,'title':title,'text':text[:32000],'date':date_timestamp(doc.date)}
    return None

def parallel(fn,items,width,deadline,stop):
    if stop() or time.monotonic()>=deadline:return []
    pool=cf.ThreadPoolExecutor(max_workers=width)
    futures={pool.submit(fn,x):x for x in items};out=[]
    try:
        while futures and not stop() and time.monotonic()<deadline:
            done,_=cf.wait(futures,timeout=.15,return_when=cf.FIRST_COMPLETED)
            for f in done:
                futures.pop(f)
                try:
                    v=f.result()
                    if v:out.append(v)
                except Exception:pass
    finally:pool.shutdown(wait=False,cancel_futures=True)
    return out

def collect(agent,queries,question,budget,stop=None):
    from agent import select_excerpt,topic_terms
    stop=stop or (lambda:False)
    rounds,width,seconds=MODES.get(agent.S.get('work_mode'),MODES['Обычный режим'])
    deadline=time.monotonic()+seconds; seen=set(); texts=set(); tried=[]; sources=[]
    pending=list(queries); terms=topic_terms(question)
    anchors={x.casefold() for x in re.findall(r'\b[A-Z][A-Za-z0-9]+\s+(?:[IVX]{2,}|[0-9]{3,}[A-Za-z]*)\b',question)}
    wa=math_query(question)
    if re.search(r'llama\.cpp',question,re.I) and re.search(r'последн|latest|newest|current release|актуальн\w* верси',question,re.I):
        try:
            direct=official_release(question)
            if direct:
                agent.status('GitHub API: официальный релиз llama.cpp получен')
                return [direct]
        except Exception as e:agent.log('GitHub API: '+str(e)[:160])
    for i in range(rounds):
        if stop() or time.monotonic()>=deadline or not pending:break
        batch=pending[:3];pending=pending[3:];tried.extend(batch)
        agent.status(f'Hybrid: SearXNG / DDGS {i+1}/{rounds}, {len(batch)} запросов')
        groups=parallel(lambda q:search_one(q,wa,agent.log),batch,min(width,3),deadline,stop)
        urls=[]
        for row in [g[i] for i in range(max((len(g) for g in groups),default=0)) for g in groups if i<len(g)]:
            url=row.get('href') or row.get('url')
            if not isinstance(url,str):continue
            try:
                parsed=urllib.parse.urlsplit(url)
                if parsed.scheme not in ('http','https') or not parsed.hostname:continue
                key=(parsed.netloc.lower(),parsed.path.rstrip('/'),tuple(sorted((k,v) for k,v in urllib.parse.parse_qsl(parsed.query) if not k.startswith('utm_') and k not in ('gclid','fbclid'))))
            except ValueError:continue
            if key in seen:continue
            seen.add(key)
            if row.get('_wa') and urllib.parse.urlsplit(url).hostname in ('www.wolframalpha.com','wolframalpha.com'):
                excerpt=str(row.get('content','')).strip()[:2200]
                if excerpt:
                    sources.append(dict(url=url,title=str(row.get('title','Wolfram Alpha'))[:200],date=None,excerpt=excerpt,facts=[],provider='Wolfram Alpha'))
                    agent.status('Wolfram Alpha: результат получен')
                    if not agent.required_sources(question) or len(sources)>=budget:return sources
            else:urls.append(url)
        agent.status(f'Hybrid: HTTPX + Trafilatura, {len(urls[:width])} страниц параллельно')
        for page in parallel(read_one,urls[:width],width,deadline,stop):
            body=page['text']; hay=(page['title']+' '+body).casefold()
            if not relevant_page(question,hay,anchors):continue
            key=hashlib.sha256(' '.join(body.casefold().split()).encode()).digest()
            if key in texts:continue
            texts.add(key)
            excerpt=select_excerpt(body,terms,max(450,min(1200,3600//budget)))
            if excerpt:sources.append(dict(url=page['url'],title=page['title'],date=page['date'],excerpt=excerpt,facts=[]))
            if len(sources)>=budget:return sources
        if not pending:pending=agent.refine_queries(question,tried,sources)
    return sources


def relevant_page(question, hay, anchors=()):
    hay=hay.casefold()
    if anchors and not any(x in hay for x in anchors):return False
    for subject in ('llama.cpp','radeon vii','wolfram alpha'):
        if subject in question.casefold() and subject not in hay:return False
    return True

def official_release(question):
    import httpx
    url='https://api.github.com/repos/ggml-org/llama.cpp/releases/latest'
    with httpx.Client(timeout=8,follow_redirects=False,trust_env=False) as client:
        response=client.get(url,headers={'Accept':'application/vnd.github+json','User-Agent':'LocalAgent/10'})
        response.raise_for_status(); data=response.json()
    if not isinstance(data,dict) or not data.get('tag_name') or not data.get('html_url'):return None
    link=data['html_url']
    if not link.startswith('https://github.com/ggml-org/llama.cpp/releases/tag/'):return None
    assets=[str(a.get('name','')) for a in data.get('assets',[]) if isinstance(a,dict)]
    matching=[a for a in assets if 'vulkan' in a.lower() and ('win' in a.lower() or 'windows' in a.lower())]
    excerpt='Release: '+str(data['tag_name'])+'; published_at: '+str(data.get('published_at'))+'; prerelease: '+str(data.get('prerelease'))+'; Windows Vulkan assets: '+(', '.join(matching) or 'not found in release assets')
    return dict(url=link,title='llama.cpp official GitHub release',date=date_timestamp(data.get('published_at')),excerpt=excerpt,facts=[],provider='GitHub API')
