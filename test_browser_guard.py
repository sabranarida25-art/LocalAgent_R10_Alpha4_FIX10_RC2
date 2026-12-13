import os, shutil
from playwright.sync_api import sync_playwright
from browser import Browser
from browser_guard import challenge_reason, choose_candidate
assert challenge_reason('Just a moment...','https://example.org','')
assert challenge_reason('Google','https://www.google.de/sorry/index','')
assert not challenge_reason('CAPTCHA explained','https://example.org/article','CAPTCHA technology explained in this article')
assert not choose_candidate([{'label':'I agree','scope':False}],True)
assert not choose_candidate([{'label':'Accept all cookies','scope':True}],False)
with sync_playwright() as pw:
    exe=shutil.which('chromium') or shutil.which('google-chrome')
    try: c=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
    except Exception:
        if os.getenv('REQUIRE_BROWSER_TEST')=='1':raise
        print('SKIP: no Chrome');raise SystemExit(0)
    try:
        p=c.new_page();b=Browser(lambda _:False);b.accept_cookies=True
        p.set_content('''<div id="host"></div><script>let r=document.querySelector('#host').attachShadow({mode:'open'});r.innerHTML='<div role="dialog" class="cookie-banner">We use cookies <button>Accept all cookies</button></div>';r.querySelector('button').onclick=()=>{r.querySelector('div').remove();window.accepted=true}</script>''')
        assert b._consent_pending(p)
        assert b._cookie_dialog(p) and p.evaluate('window.accepted===true')
        assert not b._consent_pending(p)
        p.set_content('<div role="dialog">Contract terms<button onclick="window.contract=true">I agree</button></div>')
        assert not b._cookie_dialog(p) and not p.evaluate('Boolean(window.contract)')
        b._note_blocker(p,'CAPTCHA: manual');assert p in b._manual_blockers.values()
        assert not p.is_closed()
    finally:c.close()
print('OK: semantic consent, real shadow DOM click, policy, unrelated contract, challenge detection and retained manual tab')
