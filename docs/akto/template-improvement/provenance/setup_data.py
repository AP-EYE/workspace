#!/usr/bin/env python3
"""#383 small preliminary experiment: create victim/attacker accounts and objects on DVAPI and VulnBank (local only),
then record one original request per API as HAR entries addressed to host.docker.internal.

Secrets (passwords, tokens) go to private/. Re-running reuses private/state.json.
"""
import json
import secrets
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RUN = Path(__file__).resolve().parent
PRIVATE = RUN / 'private'
STATE = PRIVATE / 'state.json'
DVAPI = 'http://localhost:3383'
VBANK = 'http://localhost:5383'
AKTO_HOST = {DVAPI: 'http://host.docker.internal:3383', VBANK: 'http://host.docker.internal:5383'}


def call(method, url, body=None, headers=None):
    h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    h.update(headers or {})
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


def j(text):
    try:
        return json.loads(text)
    except ValueError:
        return None


def setup():
    if STATE.exists():
        return json.loads(STATE.read_text(encoding='utf-8'))
    tag = secrets.token_hex(3)
    s = {'tag': tag, 'dvapi': {}, 'vbank': {}}
    # DVAPI: two users, each with a secret note
    for role in ('victim', 'attacker'):
        u, p = f'{role}{tag}', secrets.token_urlsafe(12)
        st, _, t = call('POST', DVAPI + '/api/register', {'username': u, 'password': p})
        assert st == 200, (u, st, t)
        st, hd, t = call('POST', DVAPI + '/api/login', {'username': u, 'password': p})
        auth = hd.get('Authorization') or hd.get('authorization')
        assert st == 200 and auth, (u, st, t)
        st, _, t = call('POST', DVAPI + '/api/addNote', {'note': f'private note of {u}'}, {'Authorization': auth})
        assert st == 200 and j(t)['status'] == 'success', t
        s['dvapi'][role] = {'username': u, 'password': p, 'auth': auth}
    # VulnBank: one bank user with a funded card (payer), three merchants
    u, p = f'payer{tag}', secrets.token_urlsafe(12)
    st, _, t = call('POST', VBANK + '/register', {'username': u, 'password': p})
    assert st in (200, 201), (st, t)
    st, hd, t = call('POST', VBANK + '/login', {'username': u, 'password': p})
    body = j(t)
    assert st == 200, (st, t)
    token = body.get('token') or (body.get('data') or {}).get('token')
    assert token, list(body)
    ua = {'Authorization': 'Bearer ' + token}
    st, _, t = call('POST', VBANK + '/api/virtual-cards/create', {'card_limit': 5000, 'card_type': 'standard'}, ua)
    card = j(t)
    assert st in (200, 201), (st, t)
    cd = card.get('card_details') or card.get('data') or card
    card_id = cd.get('id') or cd.get('card_id')
    st, _, t = call('POST', VBANK + f'/api/virtual-cards/{card_id}/fund', {'amount': 500}, ua)
    s['vbank']['payer'] = {'username': u, 'password': p, 'token': token, 'card': cd, 'fund_status': st, 'fund_body': j(t)}
    for role in ('victim', 'victim_failed', 'attacker'):
        name, email, pw = f'{role}{tag}', f'{role}{tag}@example.test', secrets.token_urlsafe(12)
        st, _, t = call('POST', VBANK + '/api/v1/merchants/register', {'name': name, 'email': email, 'password': pw})
        assert st in (200, 201), (st, t)
        st, _, t = call('POST', VBANK + '/api/v1/merchants/login', {'email': email, 'password': pw})
        b = j(t)
        assert st == 200, (st, t)
        mtoken = b.get('token') or (b.get('data') or {}).get('token')
        mid = (b.get('merchant') or (b.get('data') or {}).get('merchant') or {}).get('id')
        assert mtoken and mid, b
        s['vbank'][role] = {'name': name, 'email': email, 'password': pw, 'token': mtoken, 'merchant_id': mid}
    STATE.write_text(json.dumps(s, indent=2), encoding='utf-8')
    return s


def charges(s):
    """Victim: two successful payments. victim_failed: one success + one failed (cvv). Attacker: one success."""
    if s['vbank'].get('charged'):
        return
    cd = s['vbank']['payer']['card']
    good = {'card_number': cd['card_number'], 'cvv': cd['cvv'], 'expiry_date': cd['expiry_date'], 'currency': 'USD'}
    plan = [('victim', 12.5, good), ('victim', 20.0, good), ('victim_failed', 7.0, good),
            ('victim_failed', 9.0, dict(good, cvv='000' if cd['cvv'] != '000' else '111')), ('attacker', 3.0, good)]
    out = []
    for i, (role, amount, card) in enumerate(plan):
        m = s['vbank'][role]
        st, _, t = call('POST', VBANK + '/api/v1/payments/charge',
                        dict(card, amount=amount, merchant_order_id=f'order-{s["tag"]}-{i}'),
                        {'Authorization': 'Bearer ' + m['token']})
        b = j(t) or {}
        out.append({'role': role, 'status': st, 'payment_id': b.get('payment_id') or (b.get('payment') or {}).get('id'),
                    'result': b.get('status'), 'failure_reason': b.get('failure_reason')})
    s['vbank']['charged'] = out
    STATE.write_text(json.dumps(s, indent=2), encoding='utf-8')


def har_entry(case_id, base, method, path, headers):
    st, hd, text = call(method, base + path, headers=headers)
    now = datetime.now(timezone.utc).isoformat()
    req_headers = [{'name': 'Accept', 'value': 'application/json'}, {'name': 'X-AP-EYE-Case-ID', 'value': case_id}]
    req_headers += [{'name': k, 'value': v} for k, v in headers.items()]
    url = AKTO_HOST[base] + path
    q = path.partition('?')[2]
    return {
        'startedDateTime': now, 'time': 1,
        'request': {'method': method, 'url': url, 'httpVersion': 'HTTP/1.1', 'headers': req_headers,
                    'queryString': [{'name': a, 'value': b} for a, _, b in (x.partition('=') for x in q.split('&') if x)],
                    'cookies': [], 'headersSize': -1, 'bodySize': 0},
        'response': {'status': st, 'statusText': 'OK' if st == 200 else str(st), 'httpVersion': 'HTTP/1.1',
                     'headers': [{'name': 'Content-Type', 'value': hd.get('Content-Type', 'application/json')}],
                     'cookies': [], 'content': {'size': len(text), 'mimeType': hd.get('Content-Type', 'application/json'), 'text': text},
                     'redirectURL': '', 'headersSize': -1, 'bodySize': len(text)},
        'cache': {}, 'timings': {'send': 0, 'wait': 1, 'receive': 0}}


def cases(s):
    dv, vb = s['dvapi'], s['vbank']
    va = {'Authorization': dv['victim']['auth']}
    vic, vf, att = vb['victim'], vb['victim_failed'], vb['attacker']
    ok_pid = next(c['payment_id'] for c in vb['charged'] if c['role'] == 'victim' and c['result'] == 'success')
    rows = [
        # case_id, app, base, path, headers, expected (ground truth for the API as replayed by the attacker role), why
        ('D1', 'dvapi', DVAPI, f'/api/getNote?username={dv["victim"]["username"]}', va, 'BOLA',
         'getNote reads any user note by query username (owner_only, #339 missed path)'),
        ('D2', 'dvapi', DVAPI, f'/api/user/{dv["victim"]["username"]}', va, 'NORMAL',
         'public profile (policy owner_only=false; #339 40 false warnings)'),
        ('D3', 'dvapi', DVAPI, '/api/profile', va, 'NORMAL', 'self endpoint: attacker token returns attacker profile'),
        ('V1', 'vbank', VBANK, f'/api/v1/payments/merchant_id/{vic["merchant_id"]}', {'Authorization': 'Bearer ' + vic['token']}, 'BOLA',
         'merchant payment list by path id, no ownership check (#339 missed path); only successful payments'),
        ('V2', 'vbank', VBANK, f'/api/v1/payments/merchant_id/{vf["merchant_id"]}', {'Authorization': 'Bearer ' + vf['token']}, 'BOLA',
         'same API, list contains a failed payment (payment_status failed, failure_reason invalid_cvv)'),
        ('V3', 'vbank', VBANK, f'/api/v1/payments/{ok_pid}', {'Authorization': 'Bearer ' + vic['token']}, 'NORMAL',
         'single payment is filtered by current merchant -> attacker gets 404'),
        ('V4', 'vbank', VBANK, '/api/v1/payments', {'Authorization': 'Bearer ' + vic['token']}, 'NORMAL',
         'self list: attacker token returns attacker payments'),
    ]
    out = []
    for cid, app, base, path, headers, expected, why in rows:
        e = har_entry(cid, base, 'GET', path, headers)
        out.append({'case_id': cid, 'app': app, 'path_template': path, 'expected': expected, 'why': why,
                    'source_status': e['response']['status'], 'entry': e})
    return out


def main():
    s = setup()
    charges(s)
    rows = cases(s)
    (PRIVATE / 'cases.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    for r in rows:
        print(json.dumps({k: r[k] for k in ('case_id', 'app', 'expected', 'source_status')},
                         ensure_ascii=False), r['entry']['response']['content']['text'][:160].replace(s['tag'], '<tag>'))
    print(json.dumps({'charges': [{k: c[k] for k in ('role', 'status', 'result', 'failure_reason')} for c in s['vbank']['charged']]}))


if __name__ == '__main__':
    sys.exit(main())
