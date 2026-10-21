#!/usr/bin/env python3
"""memos 36케이스 채점 (팀 pr22 규칙).
private/<case>/completed.json 들을 모아 TP/FP/FN/TN/NA + 정밀도/재현율 계산.

규칙(pr22):
  정답 BOLA + Akto BOLA        -> 맞힘(TP)
  정답 BOLA + Akto 정상/미검사 -> 놓침(FN)
  정답 정상 + Akto 정상        -> 맞힘(TN)
  정답 정상 + Akto BOLA        -> 오탐(FP)
  정답 정상 + Akto 미검사      -> 해당없음(NA)
정밀도 = TP/(TP+FP), 재현율 = TP/(TP+FN).

사용: python score.py   결과: results.csv + 화면 요약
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
    return 'NA'


def kind(path):
    return '목록' if '?creatorId' in path else '단건'


def main():
    pre = json.loads((PRIVATE / 'preflight.json').read_text(encoding='utf-8'))
    rows, missing = [], []
    for r in pre['rows']:
        cid = r['case_id']
        f = PRIVATE / cid / 'completed.json'
        if not f.exists():
            missing.append(cid)
            continue
        c = json.loads(f.read_text(encoding='utf-8'))
        gt = norm_gold(r['gold_label'])
        akto = c['akto_verdict']
        rows.append({'case_id': cid, 'requester': r['requester'], 'owner': r.get('owner') or '',
                     'type': kind(r['path']), 'path': r['path'], 'gold': gt, 'akto': akto,
                     'result': classify(gt, akto), 'stages': json.dumps(c.get('stages', {}), ensure_ascii=False)})

    with open(HERE / 'results.csv', 'w', newline='', encoding='utf-8-sig') as fp:
        w = csv.DictWriter(fp, fieldnames=['case_id', 'requester', 'owner', 'type', 'path',
                                           'gold', 'akto', 'result', 'stages'])
        w.writeheader()
        w.writerows(rows)

    cnt = {k: sum(1 for x in rows if x['result'] == k) for k in ('TP', 'FP', 'FN', 'TN', 'NA')}
    tp, fp, fn = cnt['TP'], cnt['FP'], cnt['FN']
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0

    print('=== memos 0.9.0 36케이스 채점 결과 ===')
    print('채점한 케이스:', len(rows), '/', len(pre['rows']), ('(미완료: %s)' % missing) if missing else '')
    print('TP %d  FP %d  FN %d  TN %d  NA %d' % (cnt['TP'], cnt['FP'], cnt['FN'], cnt['TN'], cnt['NA']))
    print('정밀도 precision = TP/(TP+FP) = %s' % ('%.3f' % prec if (tp + fp) else 'N/A (FP도 TP도 0)'))
    print('재현율 recall    = TP/(TP+FN) = %.3f' % rec)
    print('\n참고:')
    print('  gold BOLA 8건은 전부 목록형(GET /api/memo?creatorId=&visibility=).')
    print('  팀 memos36(3템플릿)에선 이 8건이 모두 Skip -> 놓침(FN) 8, TP 0, 재현율 0 이었음.')
    print('  이번은 HAR 케이스별 + 5템플릿 -> 바뀌는지가 핵심.')

    import collections
    bola_by_type = collections.Counter(x['type'] for x in rows if x['akto'] == 'BOLA')
    print('\nAkto BOLA 판정 유형별:', dict(bola_by_type) or '없음')
    print('상세표: results.csv')


if __name__ == '__main__':
    main()
