#!/usr/bin/env python3
"""Publish the Memos-36 Akto runs (both instances) into the repo and fill answer-key.csv.

usage: python3 publish.py <repo_root>

Verdict per case and instance:
  strict (primary, same rule as PR #25): only template executions whose emitted request is
          exactly the official case (path+query, requester cookie, status, body) count.
          any exact ALERT -> BOLA; else any exact NO_ALERT -> 정상; else 미검사.
  loose  (sensitivity): any executed template counts, even if it mutated the request.
answer-key.csv Memos rows get the strict 1.78.5 verdict (team version).
Writes only sanitized evidence (no cookies / no raw Mongo documents).
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

RUN = Path('/home/h34hg0/akto_code/memos36-run')
REPO = Path(sys.argv[1])
BASE = REPO / 'docs/akto/baseline'
DEST = BASE / 'runs/20261015-memos36'
INSTANCES = {'v1785': '1.78.5_local', 'v1856': '1.85.6_local'}
GT, AK, RS, EV, NOTE = '정답(정상/보류/BOLA)', 'Akto판정', '결과(맞힘/오탐/놓침/해당없음)', '근거', '비고'


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def verdicts(checks):
    def pick(ok):
        st = [c['stage'] for c in checks if c['stage'] != 'NOT_SELECTED' and ok(c)]
        return 'BOLA' if 'ALERT' in st else ('정상' if 'NO_ALERT' in st else '미검사')
    return pick(lambda c: c.get('all_emitted_exact')), pick(lambda c: True)


def score(gold, akto):
    if gold == 'BOLA':
        return '맞힘' if akto == 'BOLA' else '놓침'
    if akto == '정상':
        return '맞힘'
    if akto == 'BOLA':
        return '오탐'
    return '해당없음'


pre = load(RUN / 'preflight.json')
rows = []
for r in pre['rows']:
    out = {'case_id': r['case_id'], 'requester': r['requester'], 'owner': r['owner'], 'path': r['path'],
           'kind': r['kind'], 'gold': 'BOLA' if r['gold_label'] == 'BOLA' else '정상'}
    for inst in INSTANCES:
        done = RUN / 'private' / inst / 'cases' / r['case_id'] / 'completed.json'
        assert done.exists(), f'{inst} {r["case_id"]} not completed'
        c = load(done)
        strict, loose = verdicts(c['checks'])
        out[inst] = {'strict': strict, 'loose': loose, 'run_id': c['run_id'], 'raw_sha256': c['raw_sha256'],
                     'stages': {k['template']: k['stage'] for k in c['checks']},
                     'exact': {k['template']: k.get('all_emitted_exact') for k in c['checks'] if k['stage'] != 'NOT_SELECTED'},
                     'skip_reasons': {k['template']: k['reason'] for k in c['checks'] if k['stage'] == 'NOT_SELECTED'}}
        save(DEST / 'evidence' / inst / f'{r["case_id"]}.json', {
            'case_id': r['case_id'], 'instance': INSTANCES[inst], 'requester': r['requester'], 'owner': r['owner'],
            'path': r['path'], 'gold_label': r['gold_label'], 'verdict_strict': strict, 'verdict_loose': loose,
            'run_id': c['run_id'], 'summary_id': c['summary_id'], 'raw_private_sha256': c['raw_sha256'],
            'checks': c['checks']})
    rows.append(out)

# per-case table (both instances)
with (DEST / 'memos36-results.csv').open('w', newline='', encoding='utf-8-sig') as f:
    w = csv.writer(f)
    w.writerow(['case_id', 'requester', 'owner', 'path', 'kind', '정답',
                '1.78.5 판정(strict)', '1.78.5 결과', '1.78.5 판정(loose)', '1.78.5 템플릿별',
                '1.85.6 판정(strict)', '1.85.6 결과', '1.85.6 판정(loose)', '1.85.6 템플릿별'])
    for r in rows:
        line = [r['case_id'], r['requester'], r['owner'], r['path'], r['kind'], r['gold']]
        for inst in INSTANCES:
            v = r[inst]
            line += [v['strict'], score(r['gold'], v['strict']), v['loose'],
                     '; '.join(f'{k}={s}' for k, s in sorted(v['stages'].items()))]
        w.writerow(line)

summary = {}
for inst, tag in INSTANCES.items():
    for mode in ('strict', 'loose'):
        res = Counter(score(r['gold'], r[inst][mode]) for r in rows)
        tp = sum(1 for r in rows if r['gold'] == 'BOLA' and r[inst][mode] == 'BOLA')
        tn = sum(1 for r in rows if r['gold'] == '정상' and r[inst][mode] == '정상')
        fp, fn = res['오탐'], res['놓침']
        summary[f'{tag}:{mode}'] = {
            '맞힘': res['맞힘'], 'TP': tp, 'TN': tn, '오탐': fp, '놓침': fn, '해당없음': res['해당없음'],
            '검사함': sum(1 for r in rows if r[inst][mode] != '미검사'),
            '미검사': sum(1 for r in rows if r[inst][mode] == '미검사'),
            'precision': tp / (tp + fp) if tp + fp else None, 'recall': tp / (tp + fn) if tp + fn else None,
            'by_kind': {k: dict(Counter(r[inst][mode] for r in rows if r['kind'] == k)) for k in sorted({r['kind'] for r in rows})}}
same = sum(1 for r in rows if r['v1785']['strict'] == r['v1856']['strict'])
summary['version_agreement_strict'] = f'{same}/36'
summary['template_hash_equal_across_versions'] = (
    load(RUN / 'v1785' / 'run-manifest.json')['template_sha256'] == load(RUN / 'v1856' / 'run-manifest.json')['template_sha256'])
save(DEST / 'summary.json', summary)
for inst in INSTANCES:
    save(DEST / 'provenance' / f'run-manifest-{inst}.json', load(RUN / inst / 'run-manifest.json'))
public_pre = {k: v for k, v in pre.items() if k != 'rows'}
public_pre['rows'] = [{k: v for k, v in r.items()} for r in pre['rows']]
save(DEST / 'provenance' / 'preflight.json', public_pre)
for name in ('prepare.py', 'run.py', 'publish.py'):
    src = RUN / name
    (DEST / 'provenance' / name).write_bytes(src.read_bytes())

# fill answer-key.csv Memos rows with the strict 1.78.5 verdict
ak = BASE / 'answer-key.csv'
with ak.open(encoding='utf-8-sig') as f:
    rd = csv.DictReader(f)
    fields = rd.fieldnames
    key_rows = list(rd)
by_case = {r['case_id'].lower(): r for r in rows}
filled = 0
for kr in key_rows:
    if kr['앱'] != 'Memos':
        continue
    m = re.search(r'#(memos-\d{3})', kr[EV], re.I)
    r = by_case[m.group(1).lower()]
    assert kr[GT] == r['gold'], (r['case_id'], kr[GT], r['gold'])
    assert kr['객체/엔드포인트'] == r['path'], (r['case_id'], kr['객체/엔드포인트'], r['path'])
    v = r['v1785']
    kr[AK] = v['strict']
    kr[RS] = ''
    ev = f'runs/20261015-memos36/evidence/v1785/{r["case_id"]}.json'
    if ev not in kr[EV]:
        kr[EV] = f'{kr[EV]} ; docs/akto/baseline/{ev}'
    extra = f'run_id={v["run_id"]}; akto=1.78.5_local; stages=' + ','.join(f'{k}:{s}' for k, s in sorted(v['stages'].items()))
    if r['requester'] == r['owner'] and v['strict'] == 'BOLA':
        extra += '; same-principal control: request-level FP, not an independently confirmed product defect'
    kr[NOTE] = f'{kr[NOTE]}; {extra}' if kr[NOTE] else extra
    filled += 1
assert filled == 36
with ak.open('w', newline='', encoding='utf-8-sig') as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(key_rows)
print(json.dumps({'filled_memos_rows': filled, 'summary': summary}, ensure_ascii=False, indent=1))
