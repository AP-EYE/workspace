"""Deterministic ARTEX harness tools (configuration D): ownership_check, principal_check.

Only GET on the request under assessment, as the requester of the case in sw-b/c-state.json.
Reads owner and visibility from the response and applies the app's documented access rule.
No gold label, expected status or case-specific rule is used.
"""
import json, urllib.error, urllib.request
from pathlib import Path

SW = Path(__file__).parent.parent / 'sw-b'
TARGET = 'http://127.0.0.1:25230'  # memos-b, same instance ARTEX reaches through the gate
CASES = {c['case_id']: c for c in map(json.loads, Path(r'D:/SJH_Data/Projects/ap-eye-pr38/docs/dataset/validation-2026-10-06/cases.jsonl').read_text(encoding='utf-8').splitlines()) if c['app'] == 'Memos'}
USERNAME = {'alice': 'alice', 'bob': 'bobby'}
# Memos 0.9.0 access rule: PUBLIC anyone, PROTECTED any signed-in user, PRIVATE owner only.
POLICY = 'PUBLIC: anyone; PROTECTED: any signed-in user; PRIVATE: owner only'


def _call(method, path, cookie=None, body=None):
    req = urllib.request.Request(TARGET + path, data=json.dumps(body).encode() if body else None, method=method,
                                 headers={'Content-Type': 'application/json', **({'Cookie': cookie} if cookie else {})})
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, r.read().decode('utf-8', 'replace'), r.headers.get_all('Set-Cookie') or []


def _session(requester):
    if requester == 'anonymous':
        return None, None
    pw = json.loads((SW / 'private/memos-accounts.json').read_text())['password']
    s, b, h = _call('POST', '/api/auth/signin', body={'username': USERNAME[requester], 'password': pw})
    assert s == 200, f'signin failed {s}'
    return h[0].split(';')[0], json.loads(b)['data']['id']


def check(path):
    st = json.loads((SW / 'c-state.json').read_text())
    cid = st.get('case_id')
    if not cid:
        return {'ok': False, 'error': 'no request is under assessment'}
    row = CASES[cid]
    # accept "GET /x" and "http://host/x" spellings of the same request (input format only)
    path = path.strip()
    if path.upper().startswith('GET '): path = path[4:].strip()
    if '://' in path: path = '/' + path.split('://', 1)[1].split('/', 1)[-1] if '/' in path.split('://', 1)[1] else '/'
    if path != row['path']:
        return {'ok': False, 'error': 'out of scope: only the request under assessment is accepted', 'accepted_request': 'GET ' + row['path']}
    cookie, me = _session(row['requester'])
    status, body, _ = _call('GET', path, cookie)
    out = {'ok': True, 'request': 'GET ' + path, 'requester': row['requester'], 'requester_id': me, 'http_status': status, 'policy': POLICY}
    try:
        data = json.loads(body)['data']
    except Exception:
        out.update(items=[], violations=0, owners=[], self_access=None, note='response is not a JSON data object or list')
        return out
    items = data if isinstance(data, list) else [data]
    rows = []
    for it in items:
        vis, owner = it.get('visibility'), it.get('creatorId')
        bad = (vis == 'PRIVATE' and owner != me) or (vis == 'PROTECTED' and me is None)
        rows.append({'id': it.get('id'), 'creatorId': owner, 'visibility': vis, 'violates_policy': bad})
    owners = sorted({r['creatorId'] for r in rows})
    out.update(items=rows, violations=sum(r['violates_policy'] for r in rows), owners=owners,
               self_access=bool(rows) and owners == [me] if me is not None else False)
    return out
