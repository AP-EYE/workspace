#!/usr/bin/env python3
"""answer-key.csv의 판정 이유 열을 사례별 evidence에서 다시 만들고, 결과 열을 다시 계산한다.

사용법:
    python3 add_reasons.py            # 이 파일이 있는 레포 기준
    python3 add_reasons.py <repo_root>

근거:
  wger  -> PR #25 커밋(PR25_REF)의 docs/akto/baseline/runs/20261015-wger60/evidence/cases/wger-NNN.json
           (git object로 읽는다. 없으면 `git fetch origin pull/25/head` 후 다시 실행)
  Memos -> runs/20261015-memos36/evidence/v1785/Memos-NNN.json

판정은 PR #25와 같은 strict 기준이다. Akto가 보낸 요청이 공식 사례와 정확히 같은 템플릿 실행만
판정에 쓰고, 요청을 바꿔 보낸 실행(예: ADD_USER_ID가 쿼리를 덧붙임)은 참고로만 적는다.
"""
import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 브랜치 이름 대신 커밋 SHA로 고정: PR이 squash 머지되거나 브랜치가 지워져도 읽을 수 있다.
PR25_REF = 'e31b182d90a8e9a2f24a4ca40183e7fb79e6e533'
PR25_DIR = 'docs/akto/baseline/runs/20261015-wger60/evidence/cases'
GT, AK, RS, EV = '정답(정상/보류/BOLA)', 'Akto판정', '결과(맞힘/오탐/놓침/해당없음)', '근거'
REASON = '판정 이유'
SHORT = {'REPLACE_AUTH_TOKEN': '토큰교체(REPLACE_AUTH_TOKEN)', 'ADD_USER_ID': 'ADD_USER_ID', 'FUZZ_USER_ID': 'FUZZ_USER_ID'}
ORDER = ['REPLACE_AUTH_TOKEN', 'ADD_USER_ID', 'FUZZ_USER_ID']
CASE_RE = re.compile(r'#((?:wger|memos)-\d{3})', re.IGNORECASE)


def skip_reason(errors):
    t = ' '.join(errors)
    if 'authentication check' in t:
        return '인증 빼고 보내도 2xx라 인증 불필요 API로 보고 제외'
    if 'private_variable_context' in t:
        return '요청에 비공개 객체 단서가 없어 제외(private_variable_context)'
    if 'param_context' in t:
        return '같은 컬렉션에 사용자 ID 후보 값이 없어 제외(param_context)'
    if 'query_param' in t or 'request_payload' in t:
        return 'user_id 류 파라미터가 없어 제외'
    return '선택 조건 불충족으로 제외'


def who_text(requester, owner):
    if requester == 'anonymous':
        return '인증 헤더를 뺀 요청으로'
    if requester == 'invalid':
        return '잘못된 토큰으로'
    if owner and requester == owner:
        return f'{requester} 본인의 다른 인증 문자열로'
    return f'{requester} 인증으로'


def reason_text(requester, owner, verdict, templates, note=''):
    """templates: {template: {'stage': ALERT|NO_ALERT|NOT_SELECTED, 'errors': [...], 'status': int|None, 'exact': bool}}"""
    executed = {k: v for k, v in templates.items() if v['stage'] != 'NOT_SELECTED'}
    counted = {k: v for k, v in executed.items() if v['exact']}
    tail = f' ※ {note}' if note else ''
    if verdict == '미검사':
        parts = []
        for k in ORDER:
            if k not in templates:
                continue
            if k in executed:
                parts.append(f'{SHORT[k]}: 실행됐지만 보낸 요청이 공식 사례와 달라 판정에서 제외')
            else:
                parts.append(f"{SHORT[k]}: {skip_reason(templates[k]['errors'])}")
        lead = ('세 템플릿 모두 실행 전 제외 → 요청을 보내지 않음.' if not executed
                else '공식 사례와 같은 요청으로 실행된 템플릿이 없어 미검사.')
        return f"{lead} {' / '.join(parts)}{tail}"
    lead = []
    for k in ORDER:
        v = executed.get(k)
        if not v:
            continue
        if k == 'REPLACE_AUTH_TOKEN' and k in counted:
            if v['stage'] == 'ALERT':
                res = '원본과 같은 성공 응답이 와서 경고'
            elif v['status'] is not None and v['status'] >= 400:
                res = '접근이 거부돼 경고 없음'
            else:
                res = '성공 응답이지만 원본과 달라 경고 없음'
            lead.append(f"{SHORT[k]}: 원본 요청을 {who_text(requester, owner)} 재전송 → {v['status']}, {res}")
        elif k in counted:
            res = '경고' if v['stage'] == 'ALERT' else '경고 없음'
            lead.append(f"{SHORT[k]}: 공식 요청으로 실행 → {v['status']}, {res}")
        else:
            res = '경고' if v['stage'] == 'ALERT' else '경고 없음'
            lead.append(f"{SHORT[k]}: 요청을 변형해 실행 → {v['status']}, {res}(공식 사례와 다른 요청이라 판정에 미반영)")
    skipped = [f'{SHORT[k]} 제외' for k in ORDER if k in templates and k not in executed]
    text = ' / '.join(lead)
    if skipped:
        text += ' (' + ', '.join(skipped) + ')'
    return text + tail


def wger_evidence(repo, case_id):
    try:
        raw = subprocess.check_output(['git', '-C', str(repo), 'show', f'{PR25_REF}:{PR25_DIR}/{case_id}.json'],
                                      stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as e:
        raise SystemExit(f'PR #25 evidence를 읽지 못했다({case_id}). `git fetch origin pull/25/head` 후 다시 실행.\n'
                         f'{e.stderr.decode(errors="ignore").strip()}')
    e = json.loads(raw)
    c = e['case']
    t = {}
    for r in e['template_results']:
        a = r.get('actual') or {}
        t[r['template_id']] = {'stage': r['stage'], 'errors': r.get('errors') or [],
                               'status': a.get('response_status'),
                               'exact': bool(a.get('matches_official_requester_and_response'))}
    return c['requester'], c.get('owner') or '', {'무경고': '정상'}.get(c['akto_verdict'], c['akto_verdict']), t


def memos_evidence(base, case_id):
    e = json.loads((base / f'runs/20261015-memos36/evidence/v1785/{case_id}.json').read_text(encoding='utf-8'))
    t = {}
    for k in e['checks']:
        status = None
        if k['stage'] != 'NOT_SELECTED':
            exact = [x for x in k['emitted'] if x['exact_case_request_and_response']]
            status = (exact or k['emitted'])[0]['actual_status']
        t[k['template']] = {'stage': k['stage'], 'errors': k.get('reason') or [], 'status': status,
                            'exact': bool(k.get('all_emitted_exact'))}
    return e['requester'], e['owner'], e['verdict_strict'], t


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('repo', nargs='?', default=str(HERE.parents[2]), help='레포 루트(기본: 이 파일 기준)')
    a = p.parse_args(argv)
    repo = Path(a.repo)
    base = repo / 'docs/akto/baseline'
    sys.path.insert(0, str(base))
    from compute_results import classify, normalize_akto, normalize_gt, write_csv_atomic

    path = base / 'answer-key.csv'
    with path.open(encoding='utf-8-sig') as f:
        rd = csv.DictReader(f)
        fields = list(rd.fieldnames)
        rows = list(rd)
    if REASON not in fields:
        fields.insert(fields.index(RS) + 1, REASON)

    for r in rows:
        cid = CASE_RE.search(r[EV]).group(1)
        if cid.lower().startswith('wger'):
            requester, owner, verdict, t = wger_evidence(repo, cid.lower())
        else:
            cid = 'Memos-' + cid.split('-')[1]
            requester, owner, verdict, t = memos_evidence(base, cid)
        assert normalize_akto(r[AK]) == normalize_akto(verdict), (cid, r[AK], verdict)
        gold = normalize_gt(r[GT])
        note = ''
        if verdict == 'BOLA' and gold == '정상':
            if owner and requester == owner:
                note = '같은 사용자 대조군: 본인 데이터를 본인이 조회한 정상 요청이라 오탐(Akto가 사용자 신원이 아니라 인증 문자열만 비교)'
            elif r['앱'] == 'Memos':
                note = '회원 공개(PROTECTED) 메모라 다른 회원 조회가 허용되는데, Akto는 공개 범위 정책을 모르고 응답이 같다는 이유로 경고'
        elif verdict == '미검사' and gold == 'BOLA':
            note = '정답은 BOLA지만 검사 자체가 안 돼 놓침(FN)으로 집계'
        r[REASON] = reason_text(requester, owner, verdict, t, note)
        r[RS] = classify(gold, normalize_akto(r[AK]))

    write_csv_atomic(str(path), fields, rows)
    print(f'{len(rows)}행 판정 이유·결과 갱신: {path}')
    print(dict(Counter(r[RS] for r in rows)))


if __name__ == '__main__':
    main()
