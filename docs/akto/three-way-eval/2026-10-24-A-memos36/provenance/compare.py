"""Compare this rerun (run/private/v1785/cases/*/completed.json) with the 10/15 baseline evidence."""
import json, sys
from pathlib import Path

HERE = Path(__file__).parent
BASE = Path(r'D:/SJH_Data/Projects/ap-eye-pr38/docs/akto/baseline/runs/20261015-memos36/evidence/v1785')
NEW = HERE / 'run/private/v1785/cases'


def pick(checks, ok):
    st = [c['stage'] for c in checks if c['stage'] != 'NOT_SELECTED' and ok(c)]
    return 'BOLA' if 'ALERT' in st else ('정상' if 'NO_ALERT' in st else '미검사')


def score(gold, v):
    if gold == 'BOLA':
        return 'TP' if v == 'BOLA' else 'FN'
    return 'FP' if v == 'BOLA' else ('TN' if v == '정상' else '해당없음')


rows, mism = [], []
for b in sorted(BASE.glob('Memos-*.json')):
    old = json.loads(b.read_text(encoding='utf-8'))
    cid = old['case_id']
    new = json.loads((NEW / cid / 'completed.json').read_text(encoding='utf-8'))
    strict = pick(new['checks'], lambda c: c.get('all_emitted_exact'))
    loose = pick(new['checks'], lambda c: True)
    st_old = {c['template']: c['stage'] for c in old['checks']}
    st_new = {c['template']: c['stage'] for c in new['checks']}
    gold = 'BOLA' if old['gold_label'] == 'BOLA' else 'NORMAL'
    same = (strict, loose, st_new) == (old['verdict_strict'], old['verdict_loose'], st_old)
    rows.append(dict(case_id=cid, gold=gold, old=old['verdict_strict'], new=strict, new_loose=loose,
                     result=score(gold, strict), same_verdict_and_stages=same, run_id=new['run_id'],
                     stages=';'.join(f'{k}={v}' for k, v in sorted(st_new.items())),
                     same_principal=old['requester'] == old['owner']))
    if not same:
        mism.append((cid, old['verdict_strict'], strict, st_old, st_new))

tally = {}
for r in rows:
    tally[r['result']] = tally.get(r['result'], 0) + 1
fp_ctrl = sum(r['result'] == 'FP' and r['same_principal'] for r in rows)
print(json.dumps({'cases': len(rows), 'tally': tally, 'fp_same_principal': fp_ctrl,
                  'agree_with_baseline': f'{len(rows) - len(mism)}/{len(rows)}'}, ensure_ascii=False))
for m in mism:
    print('MISMATCH', *m)
(HERE / 'compare.json').write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding='utf-8')
sys.exit(1 if mism else 0)
