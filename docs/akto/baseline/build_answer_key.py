#!/usr/bin/env python3
"""cases.jsonl의 wger 60 + Memos 36건으로 answer-key.csv(대조표)를 만들거나 갱신한다.

사용법:
    python3 build_answer_key.py            # 기존 answer-key.csv와 병합(기본)
    python3 build_answer_key.py --reset    # 기존 값을 버리고 처음부터 새로 만든다(채운 판정이 있으면 --force도 필요)

병합 규칙(기본):
  - 원본에서 오는 열(번호, 앱, 버전/모드, 행위자, 객체/엔드포인트, 조회방식, 정답)만 cases.jsonl 기준으로 갱신한다.
  - 사람이 채운 열(Akto판정, 결과, 판정 이유, 근거, 비고)은 case_id가 같은 기존 행의 값을 그대로 둔다.
  - 기존 파일의 열 순서를 유지한다. 정답이 바뀌었을 수 있으므로 마지막에 결과 칸을 다시 계산한다.
출력은 UTF-8 BOM 포함(엑셀에서 한글이 깨지지 않도록).
"""
import argparse
import csv
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', '..', 'dataset', 'validation-2026-10-06', 'cases.jsonl')
OUT = os.path.join(HERE, 'answer-key.csv')

GT, AK, RS, REASON, EV, NOTE = ('정답(정상/보류/BOLA)', 'Akto판정', '결과(맞힘/오탐/놓침/해당없음)',
                                '판정 이유', '근거', '비고')
HEADER = ['번호', '앱', '버전/모드', '행위자', '객체/엔드포인트', '조회방식(단건/목록)', GT, AK, RS, REASON, EV, NOTE]
SOURCE_COLS = ['번호', '앱', '버전/모드', '행위자', '객체/엔드포인트', '조회방식(단건/목록)', GT]
PENDING = 'TBD(10/13 Akto 실행 필요)'
LABEL_MAP = {'NORMAL': '정상', 'BOLA': 'BOLA', None: 'TBD'}
CASE_RE = re.compile(r'#((?:wger|memos)-\d{3})', re.IGNORECASE)


def actor(row):
    """요청자와 소유자 관계. 목록 조회처럼 소유자가 하나로 정해지지 않으면 '목록(요청자)'."""
    requester = row.get('requester')
    owner = row.get('owner')
    if requester == 'anonymous':
        return '비로그인'
    if requester == 'invalid':
        return '잘못된인증'
    if owner is None:
        return f'목록({requester})' if requester else 'TBD'
    if requester == owner:
        return '자기'
    return '타인'


def wger_mode(row):
    return '목록' if 'repetitions-config' in row.get('path', '') else '단건'


def memos_mode(row):
    return '단건' if row.get('kind', '') == 'detail control' else '목록'


def source_rows(src):
    with open(src, encoding='utf-8') as f:
        cases = [json.loads(line) for line in f if line.strip()]
    wger = [c for c in cases if c['app'] == 'wger']
    memos = [c for c in cases if c['app'] == 'Memos']
    assert len(wger) == 60, f'wger case 수 불일치: {len(wger)}'
    assert len(memos) == 36, f'Memos case 수 불일치: {len(memos)}'
    rows = []
    for num, c in enumerate(wger + memos, start=1):
        if c['app'] == 'wger':
            mode, how = c.get('version', 'TBD'), wger_mode(c)
            note = f"family={c.get('family')}, policy={c.get('policy')}, status={c.get('status')}"
        else:
            mode, how = c.get('visibility') or c.get('kind', 'TBD'), memos_mode(c)
            note = f"visibility={c.get('visibility')}, kind={c.get('kind')}, status={c.get('status')}"
        rows.append({
            '번호': str(num), '앱': c['app'], '버전/모드': mode, '행위자': actor(c),
            '객체/엔드포인트': c.get('path', 'TBD'), '조회방식(단건/목록)': how,
            GT: LABEL_MAP.get(c.get('gold_label'), 'TBD'),
            AK: c.get('detector_verdict') or PENDING, RS: '', REASON: '',
            EV: f"docs/dataset/validation-2026-10-06/cases.jsonl#{c['case_id']}", NOTE: note,
            '_case_id': c['case_id'].lower(),
        })
    return rows


def read_existing(path):
    if not os.path.exists(path):
        return None, {}
    with open(path, encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        existing = {}
        for r in reader:
            m = CASE_RE.search(r.get(EV, ''))
            if m:
                existing[m.group(1).lower()] = r
    return fields, existing


def has_filled_verdicts(existing):
    return any((r.get(AK) or '').strip() and not (r.get(AK) or '').strip().upper().startswith('TBD')
               for r in existing.values())


def write_atomic(path, fields, rows):
    fd, tmp = tempfile.mkstemp(prefix='.answer-key-', suffix='.csv', dir=os.path.dirname(path) or '.')
    try:
        with os.fdopen(fd, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
            w.writeheader()
            w.writerows(rows)
        os.chmod(tmp, os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def build(src=SRC, out=OUT, reset=False, force=False):
    rows = source_rows(src)
    fields, existing = read_existing(out)
    if reset and existing and has_filled_verdicts(existing) and not force:
        raise SystemExit(f'{out}에 이미 채운 Akto판정이 있다. 처음부터 다시 만들려면 --reset --force를 같이 줘야 한다.')
    if reset or not existing:
        fields = HEADER
    else:
        fields = list(fields) + [c for c in HEADER if c not in fields]
        missing = sorted(set(existing) - {r['_case_id'] for r in rows})
        if missing:
            print(f'경고: cases.jsonl에서 빠진 기존 행 {len(missing)}개는 버린다: {", ".join(missing[:5])}')
        for r in rows:
            old = existing.get(r['_case_id'])
            if old:
                for col in fields:
                    if col not in SOURCE_COLS and col in old:
                        r[col] = old[col]
    # 정답이 바뀌었을 수 있으니 결과 칸을 다시 계산한다.
    sys.path.insert(0, HERE)
    from compute_results import evaluate
    evaluate(rows)
    write_atomic(out, fields, rows)
    return rows


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--reset', action='store_true', help='기존 answer-key.csv 값을 버리고 새로 만든다')
    p.add_argument('--force', action='store_true', help='--reset일 때 채운 Akto판정이 있어도 덮어쓴다')
    p.add_argument('--src', default=SRC, help=argparse.SUPPRESS)
    p.add_argument('--out', default=OUT, help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    rows = build(a.src, a.out, a.reset, a.force)
    bola = sum(r[GT] == 'BOLA' for r in rows)
    print(f'{len(rows)}행 작성: {a.out} ({"새로 생성" if a.reset else "기존 값과 병합"})')
    print(f'정답 분포: BOLA={bola}, 정상={len(rows) - bola}')


if __name__ == '__main__':
    main()
