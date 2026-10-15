#!/usr/bin/env python3
"""Compare the wger-60 rerun on Akto 1.85.6 with the official 1.78.5 verdicts (PR #25, already in
answer-key.csv) and publish sanitized evidence to docs/akto/baseline/runs/20261016-wger60-v1856/.

usage: python3 publish.py <repo_root>
"""
import csv
import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

RUN = Path('/home/h34hg0/akto_code/wger60-run')
REPO = Path(sys.argv[1])
BASE = REPO / 'docs/akto/baseline'
DEST = BASE / 'runs/20261016-wger60-v1856'
PR25_TEMPLATE_SHA = {  # docs/akto/baseline/runs/20261015-wger60/provenance/run-manifest.json (PR #25, 1.78.5)
    'ADD_USER_ID': '08f7e6abdee4817ce9015ea3507d88619fe76b1085e0b55ecfcb2495a9d53827',
    'FUZZ_USER_ID': 'bd85d981d6acbebf166f13fead3365085625a6a8eb5b8705985401c1649eb7a1',
    'REPLACE_AUTH_TOKEN': '87358aae387b9f36d3e6556bb758dcdc0b41e8ab2123dd65cf7c1613b321d359'}


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def strict(checks):
    st = [c['stage'] for c in checks if c['stage'] != 'NOT_SELECTED' and c.get('all_emitted_exact')]
    return 'BOLA' if 'ALERT' in st else ('정상' if 'NO_ALERT' in st else '미검사')


def score(gold, akto):
    if gold == 'BOLA':
        return '맞힘' if akto == 'BOLA' else '놓침'
    return {'정상': '맞힘', 'BOLA': '오탐'}.get(akto, '해당없음')


pre = load(RUN / 'preflight.json')
manifest = load(RUN / 'v1856' / 'run-manifest.json')
with (BASE / 'answer-key.csv').open(encoding='utf-8-sig') as f:
    key = {re.search(r'#(wger-\d{3})', r['근거']).group(1): r for r in csv.DictReader(f) if r['앱'] == 'wger'}

rows, diffs = [], []
for p in pre['rows']:
    cid = p['case_id']
    done = load(RUN / 'private' / 'v1856' / 'cases' / cid / 'completed.json')
    v = strict(done['checks'])
    k = key[cid]
    gold = k['정답(정상/보류/BOLA)']
    old = k['Akto판정']
    row = {'case_id': cid, 'version': p['version'], 'requester': p['requester'], 'owner': p['owner'] or '',
           'path': p['path'], '정답': gold, '1.78.5 판정': old, '1.85.6 판정': v,
           '1.78.5 결과': score(gold, old), '1.85.6 결과': score(gold, v), '같음': old == v,
           '1.85.6 템플릿별': '; '.join(f"{c['template']}={c['stage']}" for c in sorted(done['checks'], key=lambda c: c['template'])),
           'run_id': done['run_id']}
    rows.append(row)
    if old != v:
        diffs.append(row)
    save(DEST / 'evidence' / f'{cid}.json', {
        'case_id': cid, 'instance': '1.85.6_local', 'version': p['version'], 'requester': p['requester'],
        'owner': p['owner'], 'path': p['path'], 'gold_label': p['gold_label'], 'verdict_strict': v,
        'verdict_1785_pr25': old, 'run_id': done['run_id'], 'summary_id': done['summary_id'],
        'raw_private_sha256': done['raw_sha256'], 'checks': done['checks']})

with (DEST / 'compare-1785-vs-1856.csv').open('w', newline='', encoding='utf-8-sig') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)


def metrics(col):
    c = Counter(r[col] for r in rows)
    tp = sum(r['정답'] == 'BOLA' and r[col.replace('결과', '판정')] == 'BOLA' for r in rows)
    tn = c['맞힘'] - tp
    fp, fn = c['오탐'], c['놓침']
    return {'TP': tp, 'TN': tn, '오탐': fp, '놓침': fn, '해당없음': c['해당없음'],
            'precision': tp / (tp + fp) if tp + fp else None, 'recall': tp / (tp + fn) if tp + fn else None}


summary = {'wger_1785_pr25': metrics('1.78.5 결과'), 'wger_1856': metrics('1.85.6 결과'),
           'same_verdict': f"{sum(r['같음'] for r in rows)}/60", 'different_cases': [r['case_id'] for r in diffs],
           'template_sha256_1856': manifest['template_sha256'],
           'template_hash_equal_to_pr25_1785': manifest['template_sha256'] == PR25_TEMPLATE_SHA}
save(DEST / 'summary.json', summary)
save(DEST / 'provenance' / 'run-manifest.json', manifest)
save(DEST / 'provenance' / 'preflight.json', pre)
for name in ('prepare.py', 'run.py', 'publish.py'):
    shutil.copyfile(RUN / name, DEST / 'provenance' / name)
print(json.dumps(summary, ensure_ascii=False, indent=1))
for r in diffs:
    print('DIFF', r['case_id'], r['requester'], r['path'], r['정답'], r['1.78.5 판정'], '->', r['1.85.6 판정'], r['1.85.6 템플릿별'])
