"""Private SearXNG worker. Runs in the bundled, independent CPython runtime."""
import argparse
import asyncio
import hmac
import json
import os
from pathlib import Path
import sys
import threading
import time
import traceback


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--ready', required=True)
    p.add_argument('--config', required=True)
    args = p.parse_args()
    token = os.environ.pop('LOCALAGENT_SEARCH_TOKEN')
    os.environ['SEARXNG_SETTINGS_PATH'] = str(Path(args.config).resolve())
    os.environ['SEARXNG_SECRET'] = token
    os.environ['SEARXNG_BIND_ADDRESS'] = '127.0.0.1'
    os.environ['SEARXNG_LIMITER'] = 'false'
    os.environ['SEARXNG_PUBLIC_INSTANCE'] = 'false'
    # The source tree is copied beside this file; no system Python paths needed.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    # Compatibility with native Windows libraries using add_reader.
    if sys.platform == 'win32' and hasattr(asyncio, 'WindowsSelectorEventLoopPolicy'):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    # EOF if the parent exits, even without normal cleanup. No keyboard input.
    stdin_fd = sys.stdin.fileno()
    def monitor_parent():
        try:
            os.read(stdin_fd, 1)
        finally:
            os._exit(0)
    threading.Thread(target=monitor_parent, daemon=True).start()
    from searx.webapp import app
    from waitress import create_server
    from searx import settings
    from searx.search.processors import PROCESSORS
    expected = {e['name'] for e in settings['engines'] if not e.get('disabled') and not e.get('inactive')}
    # SearXNG registers engines with init() asynchronously. Do not mark the
    # worker ready before the bounded initialization period has elapsed.
    deadline = time.monotonic() + 8
    while not expected.issubset(PROCESSORS.keys()) and time.monotonic() < deadline:
        time.sleep(.05)
    missing = expected - set(PROCESSORS)
    if missing:
        print('Native SearXNG: processors unavailable: '+', '.join(sorted(missing)), file=sys.stderr, flush=True)
    if not set(PROCESSORS):
        raise RuntimeError('No search engine processor initialized')
    def private_app(env, start_response):
        if not hmac.compare_digest(env.get('HTTP_X_LOCALAGENT_TOKEN', ''), token):
            start_response('403 Forbidden', [('Content-Type', 'text/plain'), ('Content-Length','9')])
            return [b'Forbidden']
        if env.get('PATH_INFO') == '/localagent/status':
            body = json.dumps({'engines': sorted(PROCESSORS), 'missing': sorted(expected-set(PROCESSORS))}).encode('utf-8')
            start_response('200 OK', [('Content-Type','application/json'),('Content-Length',str(len(body)))])
            return [body]
        return app(env, start_response)
    server = create_server(private_app, host='127.0.0.1', port=0, threads=6,
                           expose_tracebacks=False, clear_untrusted_proxy_headers=True)
    ready = Path(args.ready)
    tmp = ready.with_suffix('.tmp')
    tmp.write_text(json.dumps({'port': int(server.effective_port)}), encoding='utf-8')
    os.replace(tmp, ready)
    try:
        server.run()
    finally:
        server.close()


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        # Avoid interpreter shutdown races in native SearXNG background threads.
        os._exit(1)
