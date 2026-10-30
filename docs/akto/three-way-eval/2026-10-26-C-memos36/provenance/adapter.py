"""akto_check adapter for configuration C.

POST / {"method": "GET", "path": "/api/..."} -> runs the live local Akto (1.78.5_local, 3 stock BOLA
templates) on the request currently under assessment and returns per-template stages.

Only the case written by the C runner in sw-b/c-state.json is accepted; any other request is refused.
Each call starts a new Akto test run (new collection, uploaded seed, role set, startTest) and waits
until Akto has stored all three template results. Nothing is read from the saved baseline.
Every call is appended to calls.jsonl. Listens on 127.0.0.1 only.
"""
import json, sys, time, traceback, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

HERE = Path(__file__).parent
SCRATCH = HERE.parent
AKTO_A = SCRATCH / 'akto-a'
STATE = SCRATCH / 'sw-b' / 'c-state.json'
CALLS = HERE / 'calls.jsonl'
LABEL = 'c1785'

# Reuse the exact A runner (same identity adapter, templates and result capture).
keys = json.loads((AKTO_A / 'run/private/api-keys.json').read_text())
if LABEL not in keys:
    keys[LABEL] = keys['v1785']
    (AKTO_A / 'run/private/api-keys.json').write_text(json.dumps(keys))
sys.path.insert(0, str(AKTO_A))
sys.argv = ['run.py', LABEL]
import run as akto  # noqa: E402

PRE = akto.load(akto.RUN / 'preflight.json')
ROWS = {r['case_id']: r for r in PRE['rows']}
akto.freeze(PRE)  # asserts the stock templates are unchanged
lock = Lock()


def check(method, path):
    st = json.loads(STATE.read_text()) if STATE.exists() else {}
    cid = st.get('case_id')
    if not cid:
        return {'ok': False, 'error': 'no request is under assessment'}
    row = ROWS[cid]
    if method.upper() != 'GET' or path != row['path']:
        return {'ok': False, 'error': 'out of scope: akto_check only accepts the request under assessment',
                'accepted_request': 'GET ' + row['path']}
    # Guard: a restarted Memos drops every session; Akto would then replay unauthenticated and report a false NO_ALERT.
    role = akto.load(akto.PRIVATE / 'cases' / cid / 'role-private.json')
    for ck in {role.get('expected_cookie'), role.get('source_cookie')} - {None}:
        try:
            urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:5230/api/user/me', headers={'Cookie': ck}), timeout=10)
        except Exception as e:
            return {'ok': False, 'completed': False, 'error': f'fixture session invalid ({e}); Akto target was restarted, rerun prepare.py'}
    call_id = time.strftime('%Y%m%dT%H%M%S')
    akto.OUT = akto.PRIVATE / LABEL / f'{cid}-{call_id}'
    akto.LABEL = f'{LABEL} {call_id}'
    akto.OUT.mkdir(parents=True, exist_ok=True)
    akto.set_role(row)
    rid = akto.start(row)
    t0 = time.monotonic()
    while not akto.capture(row):
        if time.monotonic() - t0 > 600:
            return {'ok': False, 'completed': False, 'run_id': rid, 'error': 'Akto test did not complete within 600 s'}
        time.sleep(3)
    done = akto.load(akto.OUT / 'cases' / cid / 'completed.json')
    stages = {c['template']: c['stage'] for c in done['checks']}
    overall = 'alert' if 'ALERT' in stages.values() else ('no_alert' if 'NO_ALERT' in stages.values() else 'not_selected')
    return {'ok': True, 'completed': True, 'tool': 'Akto 1.78.5_local, stock BOLA templates',
            'run_id': rid, 'request': 'GET ' + row['path'], 'result': overall,
            'templates': [{'template': c['template'], 'stage': c['stage'],
                           'note': (c.get('reason') or [''])[0][:200] if c['stage'] == 'NOT_SELECTED' else
                                   ('Akto replayed the request with the attacker role and flagged it' if c['stage'] == 'ALERT'
                                    else 'Akto replayed the request with the attacker role and did not flag it')}
                          for c in done['checks']],
            'meaning': {'ALERT': 'template flagged a possible BOLA', 'NO_ALERT': 'template ran and did not flag',
                        'NOT_SELECTED': 'template skipped this request before sending anything'}}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        t0 = time.time()
        try:
            req = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            if self.path in ('/ownership', '/principal'):
                import harness
                out = harness.check(str(req.get('path', '')))
                if self.path == '/principal' and out.get('ok'):
                    out = {k: out[k] for k in ('ok', 'request', 'requester', 'requester_id', 'owners', 'self_access')}
            else:
                with lock:
                    out = check(str(req.get('method', 'GET')), str(req.get('path', '')))
        except Exception as e:
            req, out = {}, {'ok': False, 'error': f'adapter error: {e}'}
            traceback.print_exc()
        st = json.loads(STATE.read_text()) if STATE.exists() else {}
        with CALLS.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'tool': self.path, 'ts': t0, 'elapsed_s': round(time.time() - t0, 1), 'run': st.get('run'), 'case_id': st.get('case_id'),
                                'requested': req, 'response': out}, ensure_ascii=False) + '\n')
        b = json.dumps(out).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    print('akto_check adapter on 127.0.0.1:28799', flush=True)
    ThreadingHTTPServer(('127.0.0.1', 28799), H).serve_forever()
