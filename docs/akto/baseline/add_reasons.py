#!/usr/bin/env python3
"""Fill 결과 and add a 판정 이유 column to docs/akto/baseline/answer-key.csv.

Reasons come from per-template evidence:
  wger  -> PR #25 evidence/cases/wger-NNN.json (read from origin/docs/24-wger60-results)
  Memos -> runs/20261015-memos36/evidence/v1785/Memos-NNN.json
usage: python3 add_reasons.py <repo_root>
"""
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(sys.argv[1])
BASE = REPO / 'docs/akto/baseline'
sys.path.insert(0, str(BASE))
from compute_results import classify, normalize_akto, normalize_gt  # noqa: E402

PR25_REF = 'origin/docs/24-wger60-results'
PR25_DIR = 'docs/akto/baseline/runs/20261015-wger60/evidence/cases'
GT, AK, RS, EV = '정답(정상/보류/BOLA)', 'Akto판정', '결과(맞힘/오탐/놓침/해당없음)', '근거'
REASON = '판정 이유'
SHORT = {'REPLACE_AUTH_TOKEN': '토큰교체(REPLACE_AUTH_TOKEN)', 'ADD_USER_ID': 'ADD_USER_ID', 'FUZZ_USER_ID': 'FUZZ_USER_ID'}
ORDER = ['REPLACE_AUTH_TOKEN', 'ADD_USER_ID', 'FUZZ_USER_ID']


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
    """templates: {template: {'stage': ..., 'errors': [...], 'status': int|None}}"""
    executed = {k: v for k, v in templates.items() if v['stage'] != 'NOT_SELECTED'}
    if verdict == '미검사':
        parts = [f"{SHORT[k]}: {skip_reason(templates[k]['errors'])}" for k in ORDER if k in templates]
        return '세 템플릿 모두 실행 전 제외 → 요청을 보내지 않음. ' + ' / '.join(parts)
    lead = []
    for k in ORDER:
        v = executed.get(k)
        if not v:
            continue
        if k == 'REPLACE_AUTH_TOKEN':
            if v['stage'] == 'ALERT':
                res = '원본과 같은 성공 응답이 와서 경고'
            elif v['status'] is not None and v['status'] >= 400:
                res = '접근이 거부돼 경고 없음'
            else:
                res = '성공 응답이지만 원본과 달라 경고 없음'
            lead.append(f"{SHORT[k]}: 원본 요청을 {who_text(requester, owner)} 재전송 → {v['status']}, {res}")
        else:
            res = '경고' if v['stage'] == 'ALERT' else '경고 없음'
            lead.append(f"{SHORT[k]}: 요청을 변형해 실행 → {v['status']}, {res}")
    skipped = [f"{SHORT[k]} 제외" for k in ORDER if k in templates and k not in executed]
    text = ' / '.join(lead)
    if skipped:
        text += ' (' + ', '.join(skipped) + ')'
    return text + (f' ※ {note}' if note else '')


def wger_evidence(case_id):
    raw = subprocess.check_output(['git', '-C', str(REPO), 'show', f'{PR25_REF}:{PR25_DIR}/{case_id}.json'])
    e = json.loads(raw)
    c = e['case']
    t = {}
    for r in e['template_results']:
        a = r.get('actual') or {}
        t[r['template_id']] = {'stage': r['stage'], 'errors': r.get('errors') or [], 'status': a.get('response_status')}
    return c['requester'], c.get('owner') or '', {'무경고': '정상'}.get(c['akto_verdict'], c['akto_verdict']), t


def memos_evidence(case_id):
    e = json.loads((BASE / f'runs/20261015-memos36/evidence/v1785/{case_id}.json').read_text(encoding='utf-8'))
    t = {}
    for k in e['checks']:
        status = None
        if k['stage'] != 'NOT_SELECTED':
            exact = [x for x in k['emitted'] if x['exact_case_request_and_response']]
            status = (exact or k['emitted'])[0]['actual_status']
        t[k['template']] = {'stage': k['stage'], 'errors': k.get('reason') or [], 'status': status}
    return e['requester'], e['owner'], e['verdict_strict'], t


path = BASE / 'answer-key.csv'
with path.open(encoding='utf-8-sig') as f:
    rd = csv.DictReader(f)
    fields = list(rd.fieldnames)
    rows = list(rd)
if REASON not in fields:
    fields.insert(fields.index(RS) + 1, REASON)

for r in rows:
    m = re.search(r'#(wger-\d{3}|memos-\d{3})', r[EV], re.I)
    cid = m.group(1)
    if cid.lower().startswith('wger'):
        requester, owner, verdict, t = wger_evidence(cid.lower())
    else:
        cid = 'Memos-' + cid.split('-')[1]
        requester, owner, verdict, t = memos_evidence(cid)
    assert normalize_akto(r[AK]) == normalize_akto(verdict), (cid, r[AK], verdict)
    note = ''
    gold = normalize_gt(r[GT])
    if verdict == 'BOLA' and gold == '정상':
        if owner and requester == owner:
            note = '같은 사용자 대조군: 본인 데이터를 본인이 조회한 정상 요청이라 오탐(Akto가 사용자 신원이 아니라 인증 문자열만 비교)'
        elif r['앱'] == 'Memos':
            note = '회원 공개(PROTECTED) 메모라 다른 회원 조회가 허용되는데, Akto는 공개 범위 정책을 모르고 응답이 같다는 이유로 경고'
    if verdict == '미검사' and gold == 'BOLA':
        note = '정답은 BOLA지만 검사 자체가 안 돼 놓침(FN)으로 집계'
    r[REASON] = reason_text(requester, owner, verdict, t, note)
    r[RS] = classify(gold, normalize_akto(r[AK]))

with path.open('w', newline='', encoding='utf-8-sig') as f:
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(rows)

from collections import Counter
print(Counter(r[RS] for r in rows))
for cid in ('1', '3', '5', '61', '62', '68', '69', '84'):
    r = next(x for x in rows if x['번호'] == cid)
    print(r['번호'], r['앱'], r['행위자'], r[GT], r[AK], r[RS], '|', r[REASON])
