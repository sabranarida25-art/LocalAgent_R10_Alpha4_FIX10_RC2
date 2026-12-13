"""Real Chromium DOM fixtures on about:blank. No network or tracking cookies."""
import os, shutil, html, time, json
from playwright.sync_api import sync_playwright
from browser import Browser,_EXTRACT_JS
ARTICLE='<article id="article" style="display:none"><h1>Riga New Year 2027</h1><p>'+('31 December 2026: local fixture event at 21:00. '*40)+'</p><form id="keep">form</form></article>'
def banner(label,ident='cookie-notice'):
 return f'<div id="{ident}" role="dialog"><p>We use cookies / Mēs izmantojam sīkdatnes.</p><button onclick="this.parentElement.remove(); document.querySelector(\'#article\').style.display=\'block\'">{label}</button></div>'
with sync_playwright() as pw:
 exe=shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
 try:
  chrome=pw.chromium.launch(headless=True,executable_path=exe) if exe else pw.chromium.launch(channel='chrome',headless=True)
 except Exception as e:
  if os.getenv('REQUIRE_BROWSER_TEST')=='1':raise
  print('SKIP: no installed Chromium/Chrome: '+str(e)[:200]);raise SystemExit(0)
 try:
  ctx=chrome.new_context();b=Browser(lambda _:False);b.accept_cookies=True
  frame='<div role="dialog"><p>Cookie settings</p><button onclick="this.parentElement.remove(); parent.document.querySelector(\'#article\').style.display=\'block\'">Alle akzeptieren</button></div>'
  fixtures=[ARTICLE+banner('Accept all cookies'), ARTICLE+'<iframe srcdoc="'+html.escape(frame,quote=True)+'"></iframe>', ARTICLE+'<script>setTimeout(()=>{document.body.insertAdjacentHTML("beforeend",'+json.dumps(banner('Pieņemt visas sīkdatnes','my-consent'))+')},700)</script>']
  for i,fixture in enumerate(fixtures):
   p=ctx.new_page();p.set_content(fixture);b._cookie_attempts.clear()
   until=time.monotonic()+5
   while time.monotonic()<until and not p.locator('#article').is_visible():
    b._cookie_dialog(p);p.wait_for_timeout(100)
   assert p.locator('#article').is_visible(),f'fixture {i}: cookie consent did not reveal article'
   assert '21:00' in p.evaluate(_EXTRACT_JS)['text'];assert p.locator('#keep').count()==1
   p.close()
  print('OK: real Chromium DOM: cookie consent in normal page, iframe and delayed Latvian dialog; article read after click; original DOM preserved')
  p=ctx.new_page();p.set_content(ARTICLE+banner('Reject all'));b.accept_cookies=False;b._cookie_attempts.clear()
  assert b._cookie_dialog(p) and p.locator('#article').is_visible();p.close()
  p=ctx.new_page();p.set_content(ARTICLE+banner('Accept all cookies'));b._cookie_attempts.clear()
  assert not b._cookie_dialog(p) and not p.locator('#article').is_visible();p.close()
  print('OK: real rejection of optional cookies and no acceptance without opt-in')
  p=ctx.new_page();p.set_content('<div id="consent" role="dialog">Contract terms<button onclick="window.clicked=true">I agree</button></div><article><h1>Headline</h1><p>Text</p><form id="keep">form</form></article>')
  b.accept_cookies=True;assert not b._cookie_dialog(p) and not p.evaluate('Boolean(window.clicked)')
  p.evaluate(_EXTRACT_JS);assert p.locator('#keep').count()==1
  print('OK: unrelated contract button not clicked; page extraction does not modify DOM')
 finally:chrome.close()
