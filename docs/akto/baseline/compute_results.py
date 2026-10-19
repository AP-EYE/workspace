#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
docs/akto/baseline 대조표 자동 집계 스크립트.

사용법:
    python3 compute_results.py answer-key.csv           # 결과 칸을 채워 같은 파일에 덮어쓰기 + 집계 출력
    python3 compute_results.py answer-key.csv -o out.csv  # 다른 파일에 저장
    python3 compute_results.py answer-key.csv --check     # 파일 그대로 두고 결과 칸이 최신인지만 확인

answer-key.csv는 build_answer_key.py가 생성한 파일(번호,앱,버전/모드,행위자,
객체/엔드포인트,조회방식,정답,Akto판정,결과,판정 이유,근거,비고 컬럼)이다. 이 스크립트는
정답·Akto판정을 읽어 결과 칸만 쓰고, 나머지 열은 순서·값 그대로 둔다. 정답은 이미
docs/dataset/validation-2026-10-06/cases.jsonl의 gold_label로 채워져 있다.
팀원(양유상/곽민경)이 Akto 실행 결과를 case_id별로 Akto판정 칸에 채운 뒤
이 스크립트를 돌린다.

Akto판정 입력값은 아래 넷 중 하나로 정규화한다(대소문자·앞뒤 공백·괄호 메모 무시).
  - BOLA   : BOLA, Vulnerable, 취약, 탐지, Detected
  - 정상   : 정상, Normal, Not vulnerable, 안전, 미탐지, Not detected
             (미탐지 = Akto가 검사했지만 걸리지 않음 -> 정상 판정과 같다)
  - 보류   : 보류, Hold
  - 미검사 : 미검사..., 커버리지 없음, NOT_RUN, Not run, Not tested, 검사 불가
             (Akto 룰이 그 요청을 아예 검사하지 못함)
  - TBD/빈칸은 아직 입력 전(미입력)으로 보고 집계에서 빼되 건수를 출력한다.
  - 그 외 값은 조용히 빼지 않고 행 번호와 함께 에러를 내고 멈춘다.

결과 판정:
  - 정답=BOLA : Akto=BOLA -> 맞힘, Akto=정상/보류/미검사 -> 놓침(FN)
                (BOLA를 BOLA라고 못 잡았으면 이유와 관계없이 놓침이다.
                 빼면 재현율이 실제보다 높게 나온다.)
  - 정답=정상 : Akto=정상 -> 맞힘, Akto=BOLA -> 오탐(FP),
                Akto=보류/미검사 -> 해당없음(오탐으로 몰 근거가 없다)
  - 정답=보류 : 해당없음

정밀도 = TP/(TP+FP), 재현율 = TP/(TP+FN). 미입력·미검사 건수와 Akto 검사
범위도 함께 출력한다. 검사 범위의 '검사함'은 Akto판정이 BOLA·정상·보류인 행이다
(보류는 Akto가 검사는 했지만 판단을 미룬 것으로 본다). '미검사'는 Akto판정이 미검사인 행이다.

결과 칸은 정답·Akto판정만으로 정해지므로 입력 파일에 그대로 덮어쓴다(이전 값은 git에 남는다).
임시 파일에 다 쓴 다음 교체하므로 중간에 멈춰도 원본이 잘리지 않는다.
집계는 파일에 쓰지 않고 출력만 한다.
"""
import argparse
import csv
import os
import re
import sys
import tempfile

GT_COL = '정답(정상/보류/BOLA)'
AKTO_COL = 'Akto판정'
RESULT_COL = '결과(맞힘/오탐/놓침/해당없음)'

AKTO_ALIASES = {
    'BOLA': {'bola', 'vulnerable', '취약', '탐지', 'detected'},
    '정상': {'정상', 'normal', 'not vulnerable', '안전', '미탐지', 'not detected'},
    '보류': {'보류', 'hold'},
    '미검사': {'미검사', '커버리지 없음', 'not_run', 'not run', 'not tested', '검사 불가'},
}
GT_ALIASES = {
    'BOLA': {'bola'},
    '정상': {'정상', 'normal'},
    '보류': {'보류'},
}


def _base(value):
    """앞뒤 공백 제거, 괄호 메모 제거, 소문자화. 예: '미검사(Memos 룰 없음)' -> '미검사'"""
    value = (value or '').strip()
    value = re.split(r'[(（]', value, maxsplit=1)[0]
    return re.sub(r'\s+', ' ', value).strip().casefold()


def _lookup(value, aliases):
    base = _base(value)
    if not base or base.startswith('tbd'):
        return None
    for label, names in aliases.items():
        if base in names:
            return label
    raise ValueError(value)


def normalize_akto(value):
    """Akto판정 -> 'BOLA' / '정상' / '보류' / '미검사' / None(미입력). 모르는 값이면 ValueError."""
    return _lookup(value, AKTO_ALIASES)


def normalize_gt(value):
    """정답 -> 'BOLA' / '정상' / '보류' / None(미입력). 모르는 값이면 ValueError."""
    return _lookup(value, GT_ALIASES)


def classify(gt, akto):
    """정규화된 정답·Akto판정을 받아 맞힘/오탐/놓침/해당없음을 돌려준다. 미입력이면 None."""
    if gt is None or akto is None:
        return None
    if gt == '보류':
        return '해당없음'
    if gt == 'BOLA':
        return '맞힘' if akto == 'BOLA' else '놓침'
    # gt == '정상'
    if akto == '정상':
        return '맞힘'
    if akto == 'BOLA':
        return '오탐'
    return '해당없음'  # 보류 / 미검사


def evaluate(rows):
    """rows를 제자리에서 채우고 집계 dict를 돌려준다. 잘못된 값이 있으면 ValueError."""
    errors = []
    stats = {'맞힘': 0, '오탐': 0, '놓침': 0, '해당없음': 0,
             'TP': 0, 'TN': 0, '미입력': 0, '미검사': 0, '검사함': 0}

    for row in rows:
        num = row.get('번호', '?')
        try:
            gt = normalize_gt(row[GT_COL])
        except ValueError as e:
            errors.append(f'{num}번 행: 정답 값을 알 수 없음 {e.args[0]!r}')
            continue
        try:
            akto = normalize_akto(row[AKTO_COL])
        except ValueError as e:
            errors.append(f'{num}번 행: Akto판정 값을 알 수 없음 {e.args[0]!r}')
            continue

        result = classify(gt, akto)
        if result is None:
            row[RESULT_COL] = ''  # 결과를 그 자리에 덮어쓰므로, 미입력 행에 남은 옛 결과를 지운다
            stats['미입력'] += 1
            continue

        row[RESULT_COL] = result
        stats[result] += 1
        if akto == '미검사':
            stats['미검사'] += 1
        else:
            stats['검사함'] += 1
        if result == '맞힘':
            stats['TP' if gt == 'BOLA' else 'TN'] += 1

    if errors:
        raise ValueError('\n'.join(errors))

    tp, fp, fn = stats['TP'], stats['오탐'], stats['놓침']
    stats['precision'] = tp / (tp + fp) if (tp + fp) else None
    stats['recall'] = tp / (tp + fn) if (tp + fn) else None
    return stats


def parse_args(argv):
    p = argparse.ArgumentParser(description='정답 vs Akto판정 대조표의 결과 칸을 채우고 집계를 출력한다.')
    p.add_argument('csv', help='대조표 CSV (예: answer-key.csv)')
    g = p.add_mutually_exclusive_group()
    g.add_argument('-o', '--output', help='결과를 다른 파일에 저장 (기본: 입력 파일에 덮어쓰기)')
    g.add_argument('--check', action='store_true',
                   help='파일은 건드리지 않고, 결과 칸이 정답·Akto판정과 맞는지만 확인 (다르면 종료 코드 1)')
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    in_path = args.csv
    with open(in_path, encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        rows = list(reader)
    missing = [c for c in (GT_COL, AKTO_COL, RESULT_COL) if c not in fieldnames]
    if missing:
        print(f'{in_path}에 필수 열이 없다: {", ".join(missing)}')
        print(f'있는 열: {", ".join(fieldnames) or "(없음)"}')
        sys.exit(2)
    before = [row.get(RESULT_COL, '') for row in rows]

    try:
        s = evaluate(rows)
    except ValueError as e:
        print('입력값 오류로 집계를 중단한다. 아래 행을 고친 뒤 다시 실행:')
        print(e)
        sys.exit(2)

    stale = [(row.get('번호', '?'), old, row[RESULT_COL])
             for row, old in zip(rows, before) if (old or '') != row[RESULT_COL]]

    total = len(rows)
    print(f'총 행: {total}')
    print(f'미입력(TBD/빈칸): {s["미입력"]}건' + ('  ← 아직 최종 결과 아님' if s['미입력'] else ''))
    print(f'Akto 검사 범위: 검사함 {s["검사함"]}건 / 미검사 {s["미검사"]}건')
    print(f'집계: 맞힘={s["맞힘"]} (TP={s["TP"]}, TN={s["TN"]}), 오탐(FP)={s["오탐"]}, '
          f'놓침(FN)={s["놓침"]}, 해당없음={s["해당없음"]}')
    print(f'정밀도(Precision) = TP/(TP+FP) = {s["precision"]}')
    print(f'재현율(Recall) = TP/(TP+FN) = {s["recall"]}')

    if args.check:
        if stale:
            print(f'결과 칸이 최신이 아님: {len(stale)}행 (예: ' +
                  ', '.join(f'{n}번 {o or "빈칸"}→{c or "빈칸"}' for n, o, c in stale[:5]) + ')')
            print(f'고치려면: python3 compute_results.py {in_path}')
            sys.exit(1)
        print('결과 칸 최신 상태 확인')
        return

    out_path = args.output or in_path
    write_csv_atomic(out_path, fieldnames, rows)
    print(f'결과 저장: {out_path} (결과 칸 변경 {len(stale)}행)')


def write_csv_atomic(path, fieldnames, rows):
    """같은 폴더의 임시 파일에 다 쓴 뒤 os.replace로 바꾼다. 실패하면 원본은 그대로 남는다."""
    fd, tmp = tempfile.mkstemp(prefix='.' + os.path.basename(path) + '.', suffix='.tmp',
                               dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(rows)
        # mkstemp는 권한을 0600으로 만들기 때문에, 원래 파일 권한을 유지한다.
        os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


if __name__ == '__main__':
    main()
