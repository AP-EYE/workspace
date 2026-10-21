#!/usr/bin/env python3
"""
memos 0.9.0 36케이스를 로컬 Akto 로 돌리는 러너 (팀 run.py 포팅 / Akto REST API 버전).
케이스마다: 컬렉션 생성 -> HAR 업로드 -> ATTACKER_TOKEN_ALL role 값 세팅 -> 테스트 실행 -> 결과 수집.
팀 원본은 결과를 MongoDB 직접 조회로 긁지만, 여기선 Akto API 로만 읽어서 mongo 접속이 필요 없음.

선행: python prepare.py  (private/preflight.json + 케이스별 HAR/role 생성)
설정: akto-config.json  (base, api_key, role_name, templates)
사용: python run.py            # 2.4 전체 30
      python run.py wger-004   # 특정 케이스만

결과: private/<case_id>/completed.json (케이스별 Akto 판정)  ->  이후 python score.py
"""
import http.client
import json
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE / 'private'
CFG = json.loads((HERE / 'akto-config.json').read_text(encoding='utf-8'))
BASE = CFG['base'].rstrip('/')
ROLE = CFG.get('role_name', 'ATTACKER_TOKEN_ALL')
TEMPLATES = CFG.get('templates', ['ADD_USER_ID', 'FUZZ_USER_ID', 'REPLACE_AUTH_TOKEN'])
_U = urllib.parse.urlsplit(BASE)
HOST, PORT = _U.hostname, (_U.port or (443 if _U.scheme == 'https' else 80))
_Conn = http.client.HTTPSConnection if _U.scheme == 'https' else http.client.HTTPConnection
RUN_TAG = datetime.now(timezone.utc).strftime('%m%d-%H%M%S')   # 이번 실행 식별자 (컬렉션 이름에 붙음)


def auth_header_list(body_len):
    """브라우저가 보내던 헤더를 소문자 그대로 구성. access_token+account+cookie, 없으면 X-API-KEY."""
    h = [('Content-Type', 'application/json'), ('Accept', 'application/json, text/plain, */*')]
    tok = (CFG.get('access_token') or '').strip()
    if tok:
        h += [('access-token', tok),                                 # 대시보드 로그인 JWT
              ('account', str(CFG.get('account', '1000000'))),       # 멀티계정 선택 헤더
              ('x-context-source', 'API'),
              ('Origin', BASE),
              ('Referer', BASE + '/dashboard/observe/inventory')]
        ck = (CFG.get('cookie') or '').strip()
        if ck:
            h.append(('Cookie', ck))                                 # __refresh_* / JSESSIONID (인증에 필수)
    else:
        h.append(('X-API-KEY', CFG['api_key']))
    h.append(('Content-Length', str(body_len)))
    return h


def utc():
    return datetime.now(timezone.utc).isoformat()


def load(p):
    return json.loads(p.read_text(encoding='utf-8'))


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def api(path, payload):
    data = json.dumps(payload).encode()
    conn = _Conn(HOST, PORT, timeout=120)
    try:
        conn.putrequest('POST', path, skip_accept_encoding=True)
        for k, v in auth_header_list(len(data)):
            conn.putheader(k, v)
        conn.endheaders()
        conn.send(data)
        r = conn.getresponse()
        raw = r.read()
        status = r.status
    finally:
        conn.close()
    if status != 200:
        raise RuntimeError('Akto API %s -> HTTP %d: %s' % (path, status, raw.decode(errors='replace')[:300]))
    return json.loads(raw) if raw else {}


def set_role(role_value):
    api('/api/updateAuthInRole',
        {'roleName': ROLE, 'index': 0, 'authAutomationType': 'HARDCODED',
         'authParamData': [{'where': 'HEADER', 'key': 'Cookie', 'value': role_value}],
         'reqData': None, 'apiCond': {}, 'recordedLoginFlowInput': None})


def create_collection(label):
    for attempt in range(5):           # 컬렉션 id = 생성 초(second) 라 호출 간격을 벌려 충돌 회피
        time.sleep(1.2)
        try:
            return api('/api/createCollection', {'collectionName': label})['apiCollections'][0]['id']
        except Exception:
            if attempt == 4:
                raise


def upload_har(cid_num, har_text):
    r = api('/api/uploadHar', {'apiCollectionId': cid_num, 'harString': har_text})
    assert not r.get('harErrors'), r.get('harErrors')
    for _ in range(30):
        inv = api('/api/fetchApiInfosForCollection', {'apiCollectionId': cid_num})
        if inv.get('apiInfoList'):
            return len(inv['apiInfoList'])
        time.sleep(2)
    raise RuntimeError('HAR 업로드 후 API 인벤토리 비어있음 (collection %s)' % cid_num)


def start_test(cid_num, label):
    config = {'apiCollectionId': cid_num, 'type': 'COLLECTION_WISE', 'startTimestamp': 0,
              'recurringDaily': False, 'recurringWeekly': False, 'recurringMonthly': False,
              'selectedTests': TEMPLATES, 'testName': label, 'testRunTime': -1,
              'maxConcurrentRequests': -1, 'overriddenTestAppUrl': '', 'testRoleId': '',
              'continuousTesting': False, 'sendSlackAlert': False, 'sendMsTeamsAlert': False,
              'testConfigsAdvancedSettings': [], 'cleanUpTestingResources': False, 'testSuiteIds': []}
    rid = api('/api/startTest', config)['testingRunHexId']
    assert len(rid) == 24, ('unexpected run id', rid)
    return rid


_FILTER = {'undefined': [], 'nameComp': [], 'severityComp': [], 'testCategory': [],
           'cweDisplayComp': [], 'totalUrls': [], 'scanned_time_comp': []}


def fetch_rows(sid, qm):
    """대시보드와 동일한 body로 결과 행 조회 (queryMode별)."""
    r = api('/api/fetchTestingRunResults',
            {'testingRunResultSummaryHexId': sid, 'queryMode': qm,
             'sortKey': 'severity', 'sortOrder': -1, 'skip': 0, 'limit': 150,
             'reportFilterList': _FILTER, 'queryValue': ''})
    return r.get('testingRunResults') or []


def fetch_results(rid):
    """완료까지 폴링. 완료되면 countIssues + queryMode별 개수/템플릿 반환. 미완료면 None."""
    s = api('/api/fetchTestingRunResultSummaries', {'testingRunHexId': rid})
    summaries = s.get('testingRunResultSummaries') or []
    if not summaries:
        return None
    summ = summaries[0]
    if summ.get('state') != 'COMPLETED':
        return None
    sid = summ.get('hexId')
    issues = summ.get('countIssues') or {}
    n_issue = sum(v for v in issues.values() if isinstance(v, int))
    counts, by_test = {}, {}
    for qm in ('VULNERABLE', 'SECURED', 'SKIPPED_EXEC'):
        rows = fetch_rows(sid, qm)
        counts[qm] = len(rows)
        by_test[qm] = sorted({r.get('testSubType') for r in rows if r.get('testSubType')})
    return {'countIssues': issues, 'n_issue': n_issue, 'counts': counts, 'by_test': by_test}


def verdict(info):
    # BOLA 판정은 summary의 countIssues(신뢰도 높음) 또는 VULNERABLE 행으로.
    if info['n_issue'] > 0 or info['counts'].get('VULNERABLE', 0) > 0:
        return 'BOLA'
    # 취약 아님: 실제로 검사된 템플릿(SECURED)이 있으면 '정상', 전부 스킵이면 '미검사'.
    if info['counts'].get('SECURED', 0) > 0:
        return '정상'
    return '미검사'


def main():
    pre = load(PRIVATE / 'preflight.json')
    assert pre['status'] == 'PASS' and pre['rows'], 'preflight 먼저: python prepare.py'
    only = set(sys.argv[1:])
    rows = [r for r in pre['rows'] if not only or r['case_id'] in only]
    done = 0
    for row in rows:
        cid = row['case_id']
        folder = PRIVATE / cid
        if (folder / 'completed.json').exists():
            done += 1
            continue
        role = load(PRIVATE / 'cases' / cid / 'role-private.json')
        har = (PRIVATE / 'cases' / cid / 'traffic.har').read_text(encoding='utf-8')
        label = 'AP-EYE MEMOS36-har %s %s' % (cid, RUN_TAG)   # 2.4 30케이스 / 재실행 시 이름 충돌 방지
        set_role(role['value'])
        coll = create_collection(label)
        upload_har(coll, har)
        rid = start_test(coll, label)
        info = None
        t0 = time.monotonic()
        while info is None:
            if time.monotonic() - t0 > 900:
                raise RuntimeError('scanner timeout: ' + cid)
            time.sleep(4)
            info = fetch_results(rid)
        v = verdict(info)
        save(folder / 'completed.json',
             {'case_id': cid, 'version': row.get('version', 'memos-0.9.0'), 'gold_label': row['gold_label'],
              'akto_verdict': v, 'stages': info, 'collection_id': coll, 'run_id': rid, 'at_utc': utc()})
        done += 1
        print(json.dumps({'case_id': cid, 'gold': row['gold_label'], 'akto': v,
                          'issues': info['n_issue'], 'cnt': info['counts']}, ensure_ascii=False), flush=True)
    print(json.dumps({'completed': done, 'total': len(rows)}), flush=True)
    print('다음 단계: python score.py', flush=True)


if __name__ == '__main__':
    main()
