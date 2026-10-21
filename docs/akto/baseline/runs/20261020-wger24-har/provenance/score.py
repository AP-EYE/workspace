#!/usr/bin/env python3
"""
wger 2.4 전용 30케이스 채점 (팀 pr22-compute_results.py 규칙).
private/<case_id>/completed.json 들을 모아 TP/FP/FN/TN + 정밀도/재현율 계산.

규칙:
  정답 BOLA  + Akto BOLA        -> 맞힘(TP)
  정답 BOLA  + Akto 정상/미검사 -> 놓침(FN)   (왜든 못 잡았으면 놓침)
  정답 정상  + Akto 정상        -> 맞힘(TN)
  정답 정상  + Akto BOLA        -> 오탐(FP)
  정답 정상  + Akto 미검사      -> 해당없음(NA)
정밀도 = TP/(TP+FP), 재현율 = TP/(TP+FN).

사용: python score.py
결과: results.csv + 화면 요약
"""
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE / 'private'


def norm_gold(g):
    return 'BOLA' if str(g).strip().upper() == 'BOLA' else '정상'


def classify(gt, akto):
    if gt == 'BOLA':
        return 'TP' if akto == 'BOLA' else 'FN'
    if akto == '정상':
        return 'TN'
    if akto == 'BOLA':
        return 'FP'
    return 'NA'            # 정상 + 미검사


def main():
    pre = json.loads((PRIVATE / 'preflight.json').read_text(encoding='utf-8'))
    rows = []
    missing = []
    for r in pre['rows']:
        cid = r['case_id']
        f = PRIVATE / cid / 'completed.json'
        if not f.exists():
            missing.append(cid)
            continue
        c = json.loads(f.read_text(encoding='utf-8'))
        gt = norm_gold(r['gold_label'])
        akto = c['akto_verdict']
        rows.append({'case_id': cid, 'version': r['version'], 'requester': r['requester'],
                     'owner': r.get('owner') or '', 'path': r['path'],
                     'gold': gt, 'akto': akto, 'result': classify(gt, akto),
                     'stages': json.dumps(c.get('stages', {}), ensure_ascii=False)})

    with open(HERE / 'results.csv', 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.DictWriter(fp, fieldnames=['case_id', 'version', 'requester', 'owner', 'path',
                                           'gold', 'akto', 'result', 'stages'])
        w.writeheader()
        w.writerows(rows)

    cnt = {k: sum(1 for x in rows if x['result'] == k) for k in ('TP', 'FP', 'FN', 'TN', 'NA')}
    tp, fp, fn = cnt['TP'], cnt['FP'], cnt['FN']
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    tested = sum(1 for x in rows if x['akto'] in ('BOLA', '정상'))
    notrun = sum(1 for x in rows if x['akto'] == '미검사')

    print('=== wger 2.4 30케이스 채점 결과 ===')
    print('채점한 케이스:', len(rows), '/', len(pre['rows']), ('(미완료: %s)' % missing) if missing else '')
    print('TP %d  FP %d  FN %d  TN %d  NA %d' % (cnt['TP'], cnt['FP'], cnt['FN'], cnt['TN'], cnt['NA']))
    print('맞힘(TP+TN) %d  오탐(FP) %d  놓침(FN) %d  해당없음(NA) %d' % (tp + cnt['TN'], fp, fn, cnt['NA']))
    print('실제 검사 %d  / 미검사 %d' % (tested, notrun))
    print('정밀도 precision = TP/(TP+FP) = %.3f' % prec)
    print('재현율 recall    = TP/(TP+FN) = %.3f' % rec)
    print('\n기준값 대조:')
    print('  2.4만(30케이스): TP 8 / FP 4 / FN 6 / TN 8 / NA 4  -> 정밀도 0.667 / 재현율 0.571')
    print('  팀 전체(60,2.4+2.5): TP 8 / FP 8 / FN 6 / TN 24 / NA 14 -> 정밀도 0.500 / 재현율 0.571')
    print('상세표: results.csv')

    # 탐지/미탐 엔드포인트 요약
    import collections
    alert_ep = collections.Counter(x['path'].split('/')[3] for x in rows if x['akto'] == 'BOLA')
    print('\nAkto BOLA 경고 엔드포인트별:', dict(alert_ep))


if __name__ == '__main__':
    main()
