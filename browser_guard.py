"""Local semantic consent engine. No screenshot uploads, CAPTCHA bypass or forced clicks."""
import re
from urllib.parse import urlsplit

# Strict, whole-label matching; the surrounding element must also be a cookie dialog.
ACCEPT = re.compile(
    r'^(?:'
    r'accept(?: all)?(?: optional)?(?: cookies)?|allow all(?: cookies)?|allow all cookies on this browser|'
    r'allow essential and optional cookies|allow cookies|agree(?: to all)?|i agree|accept and continue|'
    r'accept all and continue|agree and continue|accept all cookies and continue|got it|ok,?\s*got it|'
    r'alle (?:cookies )?akzeptieren|alle cookies zulassen|alle cookies erlauben|cookies akzeptieren|'
    r'cookies zulassen|optionale cookies erlauben|erforderliche und optionale cookies erlauben|'
    r'alle cookies in diesem browser erlauben|alle cookies in diesem browser zulassen|alles akzeptieren|'
    r'akzeptieren|zustimmen|allen zustimmen|ich stimme zu|einverstanden|akzeptieren und weiter|'
    r'принять(?: все| всё)?(?: файлы cookie| cookie| куки)?|разрешить все(?: файлы cookie)?|'
    r'разрешить все файлы cookie в этом браузере|согласиться(?: со всем)?|я согласен|я согласна|'
    r'согласен|согласна|принять и продолжить|разрешить все cookie|принять все файлы cookie|'
    r'piekrist(?: visām| visam| visām sīkdatnēm)?|pieņemt(?: visas| visus)?(?: sīkdatnes)?|'
    r'atļaut visas(?: sīkdatnes)?|apstiprināt visas(?: sīkdatnes)?|piekrītu|'
    r'accepter tout|tout accepter|accepter et continuer|aceptar todas(?: las cookies)?|aceptar todo|'
    r'accetta tutti(?: i cookie)?|accetta tutto'
    r')[.!]?$',
    re.I,
)

REJECT = re.compile(
    r'^(?:'
    r'reject all(?: cookies)?|decline all|deny all|reject optional cookies|decline optional cookies|'
    r'only allow essential cookies|allow only essential cookies|decline optional|reject optional|'
    r'nur notwendige cookies zulassen|nur erforderliche cookies zulassen|optionale cookies ablehnen|'
    r'nur erforderliche cookies erlauben|nur notwendige cookies erlauben|'
    r'отклонить необязательные файлы cookie|отклонить необязательные cookie|'
    r'only (?:use )?(?:necessary|essential)(?: cookies)?|necessary only|essential only|'
    r'continue without accepting|alle ablehnen|alles ablehnen|'
    r'nur (?:notwendige|erforderliche|essenzielle)(?: cookies)?|'
    r'отклонить (?:все|всё)|отказаться от всех|только необходимые(?: файлы cookie)?|'
    r'noraidīt visas(?: sīkdatnes)?|noraidīt visu|tikai nepieciešamās(?: sīkdatnes)?|'
    r'tout refuser|refuser tout|continuer sans accepter|rechazar todas|rechazar todo|rifiuta tutti|rifiuta tutto'
    r')[.!]?$',
    re.I,
)

IDS = {'bnp_btn_accept':'accept','bnp_btn_reject':'reject','onetrust-accept-btn-handler':'accept','onetrust-reject-all-handler':'reject','CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll':'accept','CybotCookiebotDialogBodyButtonAccept':'accept','CybotCookiebotDialogBodyButtonDecline':'reject','didomi-notice-agree-button':'accept','didomi-notice-disagree-button':'reject','uc-accept-all-button':'accept','uc-deny-all-button':'reject'}
IDS.update({'bnp_hfly_cta2':'accept','bnp_hfly_cta1':'reject','cookie-policy-manage-dialog-accept-button':'accept','cookie-policy-dialog-accept-button':'accept'})
CONTROL = 'button, [role="button"], input[type="button"], input[type="submit"], a'
# Playwright CSS locators pierce open shadow roots. Evaluate the matching controls
# in one call per frame; include visual bounds, semantic container and accessible label.
_INSPECT = r'''(els) => {
 const cue=/(?:\bcookies?\b|sīkdatn|куки|cookie-файл|датеншутц|datenschutz|privacy preferences|конфиденциальност|traceurs|galletas)/i;
 const known=/^(?:onetrust-banner-sdk|CybotCookiebotDialog|didomi-notice|didomi-popup|cookie-law-info-bar|cookie-notice|usercentrics-root|cmplz-cookiebanner|bnp_container|bnp_cookie_banner|bnp_cookie_banner_container|bnp_ttc_div)$/i;
 const ancestor=e=>e.parentElement || (e.getRootNode()?.host ?? null);
 const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'&&s.opacity!=='0';};
 return els.map((e,i)=>{
  if(!visible(e)||e.disabled||e.getAttribute('aria-disabled')==='true')return null;
  const label=(e.innerText|| (e.tagName==='INPUT'?e.value:'') || e.getAttribute('aria-label')||e.textContent||e.title||'').trim().replace(/\s+/g,' ');
  if(!label||label.length>100)return null;
  let scope=false;
  for(let p=ancestor(e),j=0;p&&j<24&&p!==document.body&&p!==document.documentElement;p=ancestor(p),j++){
   const marker=[p.id,typeof p.className==='string'?p.className:'',p.getAttribute('role'),p.getAttribute('aria-label')].join(' ');
   const style=getComputedStyle(p), text=(p.innerText||p.textContent||'').slice(0,4000);
   if(/terms (?:of service|and conditions)|nutzungsbedingungen|vertrag|договор/i.test(text)&&/^(?:i agree|agree|accept|zustimmen|ich stimme zu|согласен|я согласен)$/i.test(label))break;
   if(known.test(p.id)||(cue.test(text)&&(/cookie|consent|cmp|privacy|dialog|modal|banner|overlay/i.test(marker)||p.tagName==='DIALOG'||style.position==='fixed'||style.position==='sticky'||p.getAttribute('aria-modal')==='true'))){scope=true;break;}
  }
  const r=e.getBoundingClientRect();return {i,label,id:e.id||e.getAttribute('data-testid')||'',scope,box:[r.x,r.y,r.width,r.height]};
 }).filter(Boolean);
}'''

# CAPTCHA detection is deliberately distinct from consent. A mention of CAPTCHA in
# a normal article or a reCAPTCHA badge is not a challenge.
_CHALLENGE = re.compile(r'verify (?:that )?you are human|verification required.{0,120}(?:complete the challenge|not a robot)|waiting for verification.{0,80}(?:altcha|not a robot)|prove (?:that )?you are human|confirm (?:that )?you are human|are you a robot|unusual traffic|checking your browser|bots use duckduckgo|подтвердите,? что вы (?:не робот|человек)|bestätigen sie,? dass sie (?:ein mensch|kein roboter)|sicherheitsüberprüfung|apstipriniet,? ka neesat robots|pārbaudiet,? vai esat cilvēks',re.I)
_TITLE = re.compile(r'^(?:just a moment(?:[.!…]+)?|attention required(?:!|\s*\|.*)?|security check|captcha|human verification|verify you are human|checking your browser|проверка безопасности|проверка на робота)$',re.I)
def challenge_reason(title,url,text):
    p=urlsplit(url or '')
    path=p.path.lower()
    if (p.hostname or '').endswith(('.google.com','.google.de')) and path.startswith('/sorry/'):
        return 'CAPTCHA: Google требует ручную проверку'
    if _TITLE.fullmatch((title or '').strip()) or _CHALLENGE.search((title or '')+'\n'+(text or '')[:800]):
        return 'CAPTCHA: требуется ручная проверка'
    return None

def _google_consent(url):
    p=urlsplit(url or '');h=p.hostname or ''
    return h in ('consent.google.com','consent.google.de','consent.google.lv') or (h in ('www.google.com','www.google.de','www.google.lv') and p.path.startswith('/consent'))

def choose_candidate(items, allow_all, google=False):
    choices=[]
    for item in items:
        label=item['label']; known=IDS.get(item.get('id'))
        action=known or ('accept' if ACCEPT.fullmatch(label) else 'reject' if REJECT.fullmatch(label) else None)
        # A known identifier with contradictory wording must never be clicked.
        if known and ((known=='accept' and REJECT.fullmatch(label)) or (known=='reject' and ACCEPT.fullmatch(label))):continue
        if not action or (action=='accept' and not allow_all):continue
        if not (item.get('scope') or google):continue
        rank=(action==('accept' if allow_all else 'reject'),bool(known),len(label))
        choices.append((rank,item,action))
    return max(choices,key=lambda x:x[0])[1:] if choices else None

def inspect_frame(frame):
    return frame.locator(CONTROL).evaluate_all(_INSPECT)

def consent_step(page, allow_all, attempts, status, log):
    """Returns True (clicked), False (no safe action), or None (unsupported mock/old API)."""
    google=_google_consent(page.url)
    supported=False; candidates=[]
    for frame in getattr(page,"frames",[]):
        try:items=inspect_frame(frame);supported=True
        except Exception:continue
        # A known CMP button still needs scope; no arbitrary 'I agree' button.
        choice=choose_candidate(items,allow_all,google and frame==page.main_frame)
        if choice:
            item,action=choice;candidates.append((frame,item,action))
    if not supported:return None
    candidates.sort(key=lambda c:(c[2]==('accept' if allow_all else 'reject'),bool(IDS.get(c[1].get('id')))),reverse=True)
    for frame,item,action in candidates:
        key=(id(page),page.url,frame.url,item.get('id'),item['label'],action)
        if key in attempts:continue
        try:
            # Re-read before click: do not click a stale coordinate or force through overlays.
            again=inspect_frame(frame)
            match=next((x for x in again if x['i']==item['i'] and x['id']==item['id'] and x['label']==item['label'] and x['scope']==item['scope']),None)
            if not match or not choose_candidate([match],allow_all,google and frame==page.main_frame):continue
            btn=frame.locator(CONTROL).nth(item['i']);btn.click(timeout=550)
            attempts.add(key)
            status('Cookies: нажато «'+item['label']+'» ('+('согласие по настройке' if action=='accept' else 'отказ / необходимые')+'); проверяю закрытие')
            return True
        except Exception as e:log('Cookies: кнопка недоступна: '+str(e)[:100])
    return False

# For visible blockers without an actionable label, do not click generic pixels.
_PENDING=r'''els => els.some(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'&&s.opacity!=='0'&&/(?:cookies?|sīkdatn|куки|datenschutz|privacy preferences)/i.test((e.innerText||e.textContent||'').slice(0,1800));})'''
ROOTS='#bnp_container,#bnp_cookie_banner,#bnp_cookie_banner_container,#bnp_ttc_div,#onetrust-banner-sdk,#CybotCookiebotDialog,#didomi-notice,#didomi-popup,#cookie-law-info-bar,#cookie-notice,#usercentrics-root,[class*="cookie-banner" i],[class*="cookie-consent" i],[role="dialog"],[aria-modal="true"],dialog,[id*="cookie" i][class*="modal" i],[class*="cmp" i][class*="banner" i]'
def consent_pending(page):
    if _google_consent(page.url):return True
    supported=False
    for frame in getattr(page,"frames",[]):
        try:
            pending=frame.locator(ROOTS).evaluate_all(_PENDING);supported=True
            if pending:return True
        except Exception:continue
    return False if supported else None
