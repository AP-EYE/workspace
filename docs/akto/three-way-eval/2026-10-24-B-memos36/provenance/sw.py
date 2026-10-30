"""Small client for the isolated ScopeWeaver B instance. Secrets live in private/."""
import json, os, urllib.request, urllib.error
from pathlib import Path
B = 'http://127.0.0.1:28787'
P = Path(__file__).parent / 'private' / 'sw-admin.json'
def call(m, p, body=None, tok=None):
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if tok: h['Authorization'] = 'Bearer ' + tok
    r = urllib.request.Request(B + p, data=None if body is None else json.dumps(body).encode(), headers=h, method=m)
    try: x = urllib.request.urlopen(r, timeout=120)
    except urllib.error.HTTPError as e: x = e
    raw = x.read()
    try: return x.status, json.loads(raw) if raw else None
    except ValueError: return x.status, raw[:300].decode('utf-8', 'replace')
def token():
    if not P.exists():
        pw = os.urandom(16).hex(); P.write_text(json.dumps({'password': pw}))
        s, b = call('POST', '/api/auth/init', {'password': pw}); assert s == 200, (s, b)
    pw = json.loads(P.read_text())['password']
    s, b = call('POST', '/api/auth/login', {'username': 'ARTEX', 'password': pw}); assert s == 200, (s, b)
    return b['token']
