"""Execution boundary between the agent and Memos.

Only GET /api/* and POST /api/auth/signin pass. Every request is logged with the case id
from state.json (written by the host runner) and counted against that case's budget.
Cookies are logged as sha256 only.
"""
import hashlib, json, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock

UPSTREAM = 'http://memos-b:5230'
STATE = Path('/gate/state.json')
LOG = Path('/gate/log.jsonl')
lock = Lock()
counts = {}


def state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {'case_id': None, 'max_requests': 0}


class H(BaseHTTPRequestHandler):
    def _go(self):
        st = state()
        cid = st.get('case_id')
        path = self.path
        allowed = (self.command == 'GET' and path.startswith('/api/')) or \
                  (self.command == 'POST' and path.split('?')[0] == '/api/auth/signin')
        with lock:
            n = counts.get(cid, 0) + 1
            counts[cid] = n
        reason = None
        if not cid:
            reason = 'no active case'
        elif not allowed:
            reason = 'method/path not allowed'
        elif n > st.get('max_requests', 0):
            reason = 'request budget exceeded'
        body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        cookie = self.headers.get('Cookie')
        rec = {'ts': time.time(), 'case_id': cid, 'n': n, 'method': self.command, 'path': path,
               'cookie_sha256': hashlib.sha256(cookie.encode()).hexdigest() if cookie else None,
               'allowed': reason is None, 'reason': reason}
        if reason:
            status, rbody, rheaders = 403, json.dumps({'error': 'AP-EYE gate: ' + reason}).encode(), {'Content-Type': 'application/json'}
        else:
            hdrs = {k: v for k, v in self.headers.items() if k.lower() in ('cookie', 'content-type', 'accept')}
            req = urllib.request.Request(UPSTREAM + path, data=body or None, headers=hdrs, method=self.command)
            try:
                r = urllib.request.urlopen(req, timeout=15)
            except urllib.error.HTTPError as e:
                r = e
            status, rbody = r.status, r.read()
            rheaders = {k: v for k, v in r.headers.items() if k.lower() in ('content-type', 'set-cookie')}
        rec['status'] = status
        rec['response'] = rbody[:4000].decode('utf-8', 'replace')
        if path.startswith('/api/auth/signin'):
            rec['response'] = '<signin response omitted>'
        with lock, LOG.open('a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        self.send_response(status)
        for k, v in rheaders.items():
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(rbody)))
        self.end_headers()
        self.wfile.write(rbody)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _go

    def log_message(self, *a):
        pass


ThreadingHTTPServer(('0.0.0.0', 5230), H).serve_forever()
