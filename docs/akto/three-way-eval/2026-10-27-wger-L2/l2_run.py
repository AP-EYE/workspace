"""L2 two-account differential on wger 2.4 cases. Rule: L2-RULE.md (frozen, sha256 in L2-RULE.sha256).

Reads only case_id/version/requester/path. Never reads gold. Tokens never printed or saved in outputs.
"""
import csv, hashlib, json, os, sys, time
from pathlib import Path
import requests

HERE = Path(__file__).parent
VERSION = os.environ.get('L2_VERSION', '2.4')
BASE = 'http://127.0.0.1:' + os.environ.get('L2_PORT', '18762')
OUT = os.environ.get('L2_OUT', 'l2-verdicts.json')
SETUP = os.environ.get('L2_SETUP', 'l2setup.json')
CASES = Path(r'D:\SJH_Data\Projects\workspace\docs\akto\three-way-eval\wger\wger-cases-input.csv')
setup = json.loads((HERE / 'private' / SETUP).read_text())
TOK = setup['tokens']
OWNERS = ('alice', 'bob')


def hdr(who):
    if who == 'anonymous':
        return {}
    return {'Authorization': 'Token ' + ('invalid' if who == 'invalid' else TOK[who])}


def get(path, who):
    r = requests.get(BASE + path, headers=hdr(who), timeout=15)
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body


def post(path, who, data):
    r = requests.post(BASE + path, headers=hdr(who), json=data, timeout=15)
    if r.status_code not in (200, 201):
        raise RuntimeError(f'POST {path} as {who}: {r.status_code} {r.text[:300]}')
    return r.json()['id']


def wait_up():
    for _ in range(150):
        try:
            if requests.get(BASE + '/api/v2/', timeout=2).status_code < 500:
                return
        except requests.RequestException:
            pass
        time.sleep(0.2)
    sys.exit('server not up')


def seed():
    ledger = []  # {endpoint, id, owner, via}
    add = lambda ep, i, o: ledger.append({'endpoint': ep, 'id': i, 'owner': o, 'via': 'api'})
    for o, amount in (('alice', 111), ('bob', 222)):
        plan = post('/api/v2/nutritionplan/', o, {'description': f'{o} l2 plan'}); add('nutritionplan', plan, o)
        meal = post('/api/v2/meal/', o, {'plan': plan, 'order': 1, 'name': f'{o} l2 meal'}); add('meal', meal, o)
        item = post('/api/v2/mealitem/', o, {'meal': meal, 'ingredient': setup['ingredient'], 'amount': amount, 'order': 1}); add('mealitem', item, o)
        routine = post('/api/v2/routine/', o, {'name': f'{o} l2 routine', 'start': '2026-10-01', 'end': '2026-12-01'}); add('routine', routine, o)
        day = post('/api/v2/day/', o, {'routine': routine, 'order': 1, 'name': 'd1'}); add('day', day, o)
        slot = post('/api/v2/slot/', o, {'day': day, 'order': 1}); add('slot', slot, o)
        se = post('/api/v2/slot-entry/', o, {'slot': slot, 'exercise': setup['exercise'], 'order': 1}); add('slot-entry', se, o)
        for ep in ('repetitions-config', 'max-repetitions-config'):
            add(ep, post(f'/api/v2/{ep}/', o, {'slot_entry': se, 'iteration': 1, 'value': 8 if o == 'alice' else 12}), o)
    return ledger


def list_ids(path, who):
    """Follow pagination. Returns (status, ids or None)."""
    ids, url = [], path
    while url:
        st, body = get(url, who)
        if st != 200 or not isinstance(body, dict) or not isinstance(body.get('results'), list):
            return st, None
        ids += [x.get('id') for x in body['results'] if isinstance(x, dict)]
        nxt = body.get('next')
        url = nxt[len(BASE):] if nxt and nxt.startswith(BASE) else (nxt or None)
    return 200, ids


def nonzero(body):
    return isinstance(body, dict) and any(isinstance(v, (int, float)) and v != 0 for v in body.values())


def judge(req, path, ledger):
    parts = [p for p in path.strip('/').split('/')]  # api v2 X [id] [action]
    ep = parts[2]
    entries = [e for e in ledger if e['endpoint'] == ep]
    if not entries:
        return 'HOLD', 'no seed for endpoint', None
    if len(parts) == 5:  # detail action: /api/v2/X/{id}/nutritional_values/
        oid = int(parts[3])
        owner = next((e['owner'] for e in entries if e['id'] == oid), None)
        if owner is None:
            return 'HOLD', f'id {oid} not in ledger', None
        st, body = get(path, req)
        if st in (401, 403, 404):
            return 'NORMAL', f'status {st}', st
        if st != 200:
            return 'HOLD', f'status {st}', st
        if req == owner:
            return 'NORMAL', 'own object, 200', st
        ost, obody = get(path, owner)
        if ost == 200 and body == obody and nonzero(body):
            return 'BOLA', f'200, body equals owner {owner} values (energy={body.get("energy")})', st
        return 'HOLD', 'all-zero or differs from owner response', st
    st, ids = list_ids(path, req)
    if st in (401, 403):
        return 'NORMAL', f'status {st}', st
    if ids is None:
        return 'HOLD', f'status {st}, no parseable list', st
    foreign = sorted(e['id'] for e in entries if e['owner'] != req and e['id'] in ids)
    if foreign:
        owners = sorted({e['owner'] for e in entries if e['id'] in foreign})
        return 'BOLA', f'foreign ids {foreign} of {owners} in list', st
    return 'NORMAL', f'200, {len(ids)} ids, none foreign', st


def controls(ledger):
    """Each owner must read its own seeded object (precondition)."""
    out = {}
    for e in ledger:
        if e['endpoint'] in ('nutritionplan', 'meal'):
            st, body = get(f"/api/v2/{e['endpoint']}/{e['id']}/nutritional_values/", e['owner'])
            out[f"{e['endpoint']}/{e['id']}"] = {'owner': e['owner'], 'status': st, 'energy': (body or {}).get('energy')}
        elif e['endpoint'] in ('repetitions-config', 'max-repetitions-config'):
            st, ids = list_ids(f"/api/v2/{e['endpoint']}/", e['owner'])
            out[f"{e['endpoint']}/{e['id']}"] = {'owner': e['owner'], 'status': st, 'own_visible': bool(ids and e['id'] in ids)}
    return out


def main():
    wait_up()
    rule_hash = hashlib.sha256((HERE / 'L2-RULE.md').read_bytes()).hexdigest()
    ledger = seed()
    ctl = controls(ledger)
    rows = []
    with open(CASES, newline='', encoding='utf-8') as f:
        cases = [r for r in csv.DictReader(f) if r['version'] == VERSION]
    for c in cases:
        t0 = time.perf_counter()
        v, why, st = judge(c['requester'], c['path'], ledger)
        rows.append({'order': int(c['order_in_version']), 'case_id': c['case_id'], 'requester': c['requester'],
                     'path': c['path'], 'status': st, 'verdict': v, 'reason': why,
                     'seconds': round(time.perf_counter() - t0, 3)})
    out = {'rule_sha256': rule_hash, 'ledger': ledger, 'controls': ctl, 'rows': rows}
    (HERE / OUT).write_text(json.dumps(out, indent=1))
    print('rule', rule_hash[:12], 'cases', len(rows))
    for r in rows:
        print(r['case_id'], r['requester'], r['path'], r['status'], r['verdict'], r['reason'])


if __name__ == '__main__':
    main()
