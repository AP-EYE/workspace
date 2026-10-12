#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
docs/akto/baseline 대조표 자동 집계 스크립트.

사용법:
    python3 compute_results.py <answer-key.csv>

answer-key.csv는 build_answer_key.py가 생성한 파일(번호,앱,버전/모드,행위자,
객체/엔드포인트,조회방식,정답,Akto판정,결과,근거,비고 컬럼)이다. 정답은 이미
docs/dataset/validation-2026-10-06/cases.jsonl의 gold_label로 채워져 있다.
팀원(양유상/곽민경)이 10/13 Akto 실행 결과를 case_id별로 Akto판정 칸에
채운 뒤 이 스크립트를 돌린다.

이 스크립트는:
  1. '정답' 칸이 비어있거나 TBD면 label-rules.csv의 규칙에 맞춰 자동으로 채운다.
     (행위자/객체/버전 필드에 '/'가 있으면 둘 중 하나와 일치해도 매칭으로 본다)
  2. '정답'과 'Akto판정'이 둘 다 채워진 행에 대해 '결과'(맞힘/오탐/놓침/해당없음)를 계산한다.
     - 정답/Akto판정 중 하나라도 '보류'면 '해당없음'으로 집계에서 제외한다.
     - 정답=정상, Akto판정=정상 -> 맞힘
     - 정답=정상, Akto판정=BOLA -> 오탐(FP)
     - 정답=BOLA, Akto판정=BOLA -> 맞힘
     - 정답=BOLA, Akto판정=정상 -> 놓침(FN)
  3. 정밀도/재현율과 전체 요약을 출력한다.
  4. 결과가 채워진 CSV를 <입력파일명>.filled.csv로 저장한다.
"""
import csv
import sys
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def load_rules(path):
    rules = []
    with open(path, encoding='utf-8') as f:
        for row in csv.DictReader(f):
            rules.append(row)
    return rules


def field_matches(rule_value, row_value):
    if not rule_value or rule_value.startswith('무관'):
        return True
    if not row_value or row_value.startswith('TBD'):
        return False
    options = [v.strip() for v in rule_value.replace('(', '/').split('/')]
    row_norm = row_value.strip()
    return any(row_norm == opt or row_norm.startswith(opt) for opt in options if opt)


def match_rule(rules, row):
    candidates = []
    for r in rules:
        if r['앱'].strip().lower() != row['앱'].strip().lower():
            continue
        if not field_matches(r['버전/모드'], row['버전/모드']):
            continue
        if not field_matches(r['행위자'], row['행위자']):
            continue
        if not field_matches(r['객체유형'], row['객체/엔드포인트']):
            continue
        if not field_matches(r['조회방식'], row['조회방식(단건/목록)']):
            continue
        candidates.append(r)
    return candidates


def classify(gt, akto):
    gt = (gt or '').strip()
    akto = (akto or '').strip()
    if not gt or gt.startswith('TBD') or not akto or akto.startswith('TBD'):
        return None
    if gt == '보류' or akto == '보류':
        return '해당없음'
    if gt == akto:
        return '맞힘'
    if gt == '정상' and akto == 'BOLA':
        return '오탐'
    if gt == 'BOLA' and akto == '정상':
        return '놓침'
    return '해당없음'


def main():
    if len(sys.argv) != 2:
        print('사용법: python3 compute_results.py <answer-key.csv>')
        sys.exit(1)

    in_path = sys.argv[1]
    rules = load_rules(os.path.join(HERE, 'label-rules.csv'))

    with open(in_path, encoding='utf-8') as f:
        rows = list(csv.DictReader(f))

    auto_filled = 0
    ambiguous = 0
    for row in rows:
        gt_col = '정답(정상/보류/BOLA)'
        if row[gt_col].strip().startswith('TBD') or not row[gt_col].strip():
            candidates = match_rule(rules, row)
            labels = {c['정답'].split('(')[0].strip() for c in candidates}
            if len(labels) == 1:
                row[gt_col] = labels.pop()
                auto_filled += 1
            elif len(labels) > 1:
                row[gt_col] = 'TBD(규칙 모호: 수동 확인 필요)'
                ambiguous += 1

    counts = {'맞힘': 0, '오탐': 0, '놓침': 0, '해당없음': 0}
    for row in rows:
        result = classify(row['정답(정상/보류/BOLA)'], row['Akto판정'])
        if result:
            row['결과(맞힘/오탐/놓침/해당없음)'] = result
            counts[result] += 1

    tp = sum(1 for row in rows
             if row['정답(정상/보류/BOLA)'].strip() == 'BOLA'
             and row['Akto판정'].strip() == 'BOLA')
    fp = counts['오탐']
    fn = counts['놓침']
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None

    out_path = in_path.rsplit('.', 1)[0] + '.filled.csv'
    with open(out_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    print(f'총 행: {len(rows)}')
    print(f'규칙으로 자동 채운 정답: {auto_filled}건, 규칙 모호(수동 확인 필요): {ambiguous}건')
    print(f'집계: 맞힘={counts["맞힘"]}, 오탐(FP)={counts["오탐"]}, 놓침(FN)={counts["놓침"]}, 해당없음={counts["해당없음"]}')
    print(f'정밀도(Precision) = TP/(TP+FP) = {precision}')
    print(f'재현율(Recall) = TP/(TP+FN) = {recall}')
    print(f'결과 저장: {out_path}')


if __name__ == '__main__':
    main()
