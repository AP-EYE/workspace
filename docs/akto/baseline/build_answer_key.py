#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', '..', 'dataset', 'validation-2026-10-06', 'cases.jsonl')
OUT = os.path.join(HERE, 'answer-key.csv')

HEADER = ['번호', '앱', '버전/모드', '행위자', '객체/엔드포인트', '조회방식(단건/목록)',
          '정답(정상/보류/BOLA)', 'Akto판정', '결과(맞힘/오탐/놓침/해당없음)', '근거', '비고']

LABEL_MAP = {'NORMAL': '정상', 'BOLA': 'BOLA', None: 'TBD'}


def actor(row):
    requester = row.get('requester')
    owner = row.get('owner')
    if requester == 'anonymous':
        return '비로그인'
    if requester == 'invalid':
        return '잘못된인증'
    if owner is None:
        return requester or 'TBD'
    if requester == owner:
        return '자기'
    return '타인'


def wger_mode(row):
    path = row.get('path', '')
    if 'repetitions-config' in path:
        return '목록'
    return '단건'


def memos_mode(row):
    kind = row.get('kind', '')
    if kind == 'detail control':
        return '단건'
    return '목록'


def main():
    with open(SRC, encoding='utf-8') as f:
        cases = [json.loads(l) for l in f if l.strip()]

    wger_cases = [c for c in cases if c['app'] == 'wger']
    memos_cases = [c for c in cases if c['app'] == 'Memos']

    assert len(wger_cases) == 60, f'wger case 수 불일치: {len(wger_cases)}'
    assert len(memos_cases) == 36, f'Memos case 수 불일치: {len(memos_cases)}'

    rows = []
    num = 1
    for c in wger_cases:
        note = f"family={c.get('family')}, policy={c.get('policy')}, status={c.get('status')}"
        rows.append([
            num, 'wger', c.get('version', 'TBD'), actor(c), c.get('path', 'TBD'),
            wger_mode(c), LABEL_MAP.get(c.get('gold_label'), 'TBD'),
            c.get('detector_verdict') or 'TBD(10/13 Akto 실행 필요)', '',
            f"docs/dataset/validation-2026-10-06/cases.jsonl#{c['case_id']}", note,
        ])
        num += 1

    for c in memos_cases:
        note = f"visibility={c.get('visibility')}, kind={c.get('kind')}, status={c.get('status')}"
        rows.append([
            num, 'Memos', c.get('visibility') or c.get('kind', 'TBD'), actor(c), c.get('path', 'TBD'),
            memos_mode(c), LABEL_MAP.get(c.get('gold_label'), 'TBD'),
            c.get('detector_verdict') or 'TBD(10/13 Akto 실행 필요)', '',
            f"docs/dataset/validation-2026-10-06/cases.jsonl#{c['case_id']}", note,
        ])
        num += 1

    assert len(rows) == 96, f'총 행 수 불일치: {len(rows)}'

    with open(OUT, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)

    print(f'{len(rows)}행 작성: {OUT}')
    bola = sum(1 for r in rows if r[6] == 'BOLA')
    normal = sum(1 for r in rows if r[6] == '정상')
    print(f'정답 분포: BOLA={bola}, 정상={normal}')


if __name__ == '__main__':
    main()
