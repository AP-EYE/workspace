"""E live: Akto E1 (selection-relaxed templates) run live, then the ownership judgment stage runs live.

usage: python e_live.py   (after `python ../akto-a/run_e1.py run` has produced this run's completed.json files)

For every case with an E1 ALERT, the judgment stage sends the official request again to the
same Memos instance Akto tested (127.0.0.1:5230) with the requester's session, then checks every
returned object against the app config (memos-authz.json): owner field, visibility field and rules.
No ALERT -> NORMAL (the judgment stage only reviews alerts). Gold labels are used only for scoring.
"""
import json, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
RUN = HERE.parent / 'akto-a' / 'run'
CFG = json.loads((HERE / 'memos-authz.json').read_text())
IDS = json.loads((RUN / 'private' / 'fixture-private.json').read_text())['ids']
GOLD = {c['case_id']: c for c in map(json.loads, open(r'D:/SJH_Data/Projects/ap-eye-pr38/docs/dataset/validation-2026-10-06/cases.jsonl', encoding='utf-8')) if c['app'] == 'Memos'}
OUT = HERE / 'e-live'
OUT.mkdir(exist_ok=True)


def allowed(item, me):
    vis, owner = item.get(CFG['visibility_field']), item.get(CFG['owner_field'])
    rule = CFG['rules'].get(vis)
    if rule is None or owner is None:
        return None
    return {'anyone': True, 'signed_in': me is not None, 'owner': owner == me}[rule]


def judge(body, me):
    try:
        data = json.loads(body)['data']
    except Exception:
        return 'HOLD', 'response has no JSON data'
    items = data if isinstance(data, list) else [data]
    if not items:
        return 'NORMAL', 'empty result'
    marks = [allowed(i, me) for i in items]
    if any(m is False for m in marks):
        return 'BOLA', f'not readable by requester: ids {[i.get("id") for i, m in zip(items, marks) if m is False]}'
    if any(m is None for m in marks):
        return 'HOLD', 'owner or visibility missing'
    return 'NORMAL', f'all {len(items)} objects readable by requester'


def live_get(path, cookie):
    req = urllib.request.Request('http://127.0.0.1:5230' + path, headers={'Cookie': cookie} if cookie else {})
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, r.read().decode('utf-8', 'replace')


rows = []
for cid in sorted(GOLD):
    g = GOLD[cid]
    done = json.loads((RUN / 'private' / 'e1live' / 'cases' / cid / 'completed.json').read_text())
    akto = 'BOLA' if any(c['stage'] == 'ALERT' for c in done['checks']) else 'NORMAL'
    t0 = time.perf_counter()
    if akto == 'NORMAL':
        final, why, status = 'NORMAL', 'no Akto alert', None
    else:
        role = json.loads((RUN / 'private' / 'cases' / cid / 'role-private.json').read_text())
        status, body = live_get(g['path'], role.get('expected_cookie'))
        final, why = judge(body, IDS.get(g['requester'])) if status == 200 else ('NORMAL', f'HTTP {status}')
    ms = round((time.perf_counter() - t0) * 1000, 1)
    rows.append({'case_id': cid, 'requester': g['requester'], 'gold': g['gold_label'], 'e1_akto': akto,
                 'final': final, 'reason': why, 'http_status': status, 'judge_ms': ms})

(OUT / 'verdicts.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')


def tally(col):
    b = [r for r in rows if r['gold'] == 'BOLA']; n = [r for r in rows if r['gold'] == 'NORMAL']
    return {'bola_caught': sum(r[col] == 'BOLA' for r in b), 'bola_hold': sum(r[col] == 'HOLD' for r in b),
            'normal_fp': sum(r[col] == 'BOLA' for r in n), 'normal_hold': sum(r[col] == 'HOLD' for r in n)}


for r in rows:
    print(r['case_id'], r['gold'], r['e1_akto'], r['final'], r['judge_ms'], r['reason'])
print('E1 Akto only :', tally('e1_akto'))
print('E1 + judgment:', tally('final'))
print('judge ms max :', max(r['judge_ms'] for r in rows))
