#!/usr/bin/env python3
"""memos 0.9.0 케이스별 HAR preflight (팀 memos36 prepare.py 포팅).
팀 docs/akto/baseline/runs/20261015-memos36/provenance/prepare.py 기반 — 동일 로직:
쿠키 세션 인증, seed=소유자 본인 요청, 공격자 role=공식 요청자 쿠키, same-principal/anonymous 처리.
docker 기동과 경로만 이 폴더 기준으로 수정. (HAR 대상은 host.docker.internal:<포트>)

하는 일: memos 0.9.0 컨테이너를 새로(빈 인스턴스) 띄우고 fixture(alice=HOST, bob=USER + 메모 6개)를
  만든 뒤, 36개 공식 요청(18 단건 /api/memo/{id} + 18 목록 ?creatorId=)을 재생해 공식 정답과
  일치 검증하고, 케이스마다 Akto에 넣을 traffic.har(쿠키) + role 값을 private/cases/<case_id>/ 에 생성.

사용(PowerShell, Docker Desktop 켠 상태 — Akto/토큰 불필요): python prepare.py
정리: docker rm -f apeye-memos090-har
토큰(세션 쿠키)은 private/ 안에만 저장되고 화면엔 안 찍힘. private/ 는 공유 금지.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIVATE = HERE / 'private'
CASES = HERE / 'cases.jsonl'
IMAGE = 'neosmemo/memos:0.9.0'
CONTAINER = 'apeye-memos090-har'
PORT = 15230                                   # memos 호스트 포트 (wger 18762 와 안 겹침)
BASE = 'http://127.0.0.1:%d' % PORT
AKTO_REACH = 'host.docker.internal'            # Akto 테스트 컨테이너가 memos 를 찾는 호스트
HAR_HOST = 'http://%s:%d' % (AKTO_REACH, PORT)


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def cmd(*a):
    return subprocess.check_output(list(a), stderr=subprocess.PIPE).decode('utf-8')


def call(method, path, cookie=None, body=None):
    headers = {'Accept': 'application/json'}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers['Content-Type'] = 'application/json'
    if cookie:
        headers['Cookie'] = cookie
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    raw = r.read()
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = {'non_json': raw[:200].decode('utf-8', 'ignore')}
    return r.status, parsed, raw, dict(r.headers)


def session_cookie(headers):
    sc = headers.get('Set-Cookie') or ''
    part = sc.split(';', 1)[0].strip()
    assert '=' in part, 'no session cookie issued'
    return part


def norm(body):
    """공식 캡처와 비교할 때 휘발성 타임스탬프(…Ts) 제거."""
    if isinstance(body, dict):
        return {k: norm(v) for k, v in body.items() if not k.endswith('Ts')}
    if isinstance(body, list):
        return [norm(x) for x in body]
    return body


def main():
    if (PRIVATE / 'preflight.json').exists():
        sys.exit('preflight already sealed — 다시 하려면 private/ 폴더를 비우세요')
    cases = [json.loads(s) for s in CASES.read_text(encoding='utf-8').splitlines() if s]
    cases = [c for c in cases if c['app'] == 'Memos']
    assert len(cases) == 36 and sum(c['gold_bola'] for c in cases) == 8, ('cases.jsonl Memos 36/8 아님', len(cases))

    # memos 0.9.0 컨테이너 기동 (빈 인스턴스)
    if cmd('docker', 'ps', '-a', '--filter', 'name=^/%s$' % CONTAINER, '--format', '{{.Names}}').strip():
        raise RuntimeError('이미 같은 이름 컨테이너 존재: %s (docker rm -f %s 후 재시도)' % (CONTAINER, CONTAINER))
    cmd('docker', 'run', '-d', '--name', CONTAINER, '-p', '127.0.0.1:%d:5230' % PORT, IMAGE)
    for _ in range(120):
        try:
            s, b, _, _ = call('GET', '/api/status')
            if s == 200 and b.get('data', {}).get('host') is None:
                break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError('memos 기동 실패 또는 fresh 인스턴스 아님 (docker rm -f %s 후 재시도)' % CONTAINER)

    # fixture: alice(HOST) 가입/로그인 -> bob(USER) 생성/로그인 -> 메모 6개(alice/bob × PUBLIC/PROTECTED/PRIVATE)
    password = os.urandom(16).hex()
    s, b, _, h = call('POST', '/api/auth/signup', body={'username': 'alice', 'password': password, 'role': 'HOST'})
    assert s == 200, (s, b)
    s, b, _, h = call('POST', '/api/auth/signin', body={'username': 'alice', 'password': password})
    assert s == 200, (s, b)
    cookies = {'alice': session_cookie(h)}
    ids = {'alice': b['data']['id']}
    s, b, _, _ = call('POST', '/api/user', cookies['alice'], {'username': 'bobby', 'password': password, 'role': 'USER'})
    assert s == 200, (s, b)
    s, b, _, h = call('POST', '/api/auth/signin', body={'username': 'bobby', 'password': password})
    assert s == 200, (s, b)
    cookies['bob'] = session_cookie(h)
    ids['bob'] = b['data']['id']
    for owner in ('alice', 'bob'):
        for vis in ('PUBLIC', 'PROTECTED', 'PRIVATE'):
            s, b, _, _ = call('POST', '/api/memo', cookies[owner], {'content': '%s-%s-synthetic' % (owner, vis), 'visibility': vis})
            assert s == 200, (s, b)
    assert ids == {'alice': 1, 'bob': 2}, ('fixture id 순서 틀림(빈 인스턴스 아님?)', ids)
    save(PRIVATE / 'fixture-private.json', {'cookies': cookies, 'ids': ids, 'at_utc': utc()})

    rows = []
    for c in cases:
        cid, who, owner, path = c['case_id'], c['requester'], c['owner'], c['path']
        actual_cookie = None if who == 'anonymous' else cookies[who]
        rs, rb, _, _ = call('GET', path, actual_cookie)                       # 공식 요청자로 재생
        assert rs == c['status'], (cid, 'status', rs, c['status'])
        assert norm(rb) == norm(c['response']), (cid, 'official replay body mismatch')

        source_cookie = cookies[owner]                                        # seed = 소유자 본인 성공요청
        ss, _, src_raw, src_headers = call('GET', path, source_cookie)
        assert ss == 200, (cid, 'owner seed not successful', ss)

        if who == 'anonymous':
            role_value = source_cookie                                        # 그대로 -> Akto 가 헤더 제거(비로그인 재현)
            expected_cookie = None
        elif who == owner:
            role_value = 'apeye_same_principal=1; ' + source_cookie           # 같은 세션 다른 문자열 -> Akto 헤더 안 지움
            expected_cookie = role_value
            s2, b2, _, _ = call('GET', path, role_value)
            assert s2 == rs and norm(b2) == norm(rb), (cid, 'same-principal adapter changed response')
        else:
            role_value = cookies[who]                                         # 교차 사용자 공격자 쿠키
            expected_cookie = role_value

        body_text = src_raw.decode('utf-8')
        qs = []
        if '?' in path:
            for kv in path.split('?', 1)[1].split('&'):
                k, _, v = kv.partition('=')
                qs.append({'name': k, 'value': v})
        entry = {'startedDateTime': utc(), 'time': 0,
                 'request': {'method': 'GET', 'url': HAR_HOST + path, 'httpVersion': 'HTTP/1.1',
                             'headers': [{'name': 'Accept', 'value': 'application/json'},
                                         {'name': 'Cookie', 'value': source_cookie},
                                         {'name': 'X-AP-EYE-Case-ID', 'value': cid}],
                             'queryString': qs, 'cookies': [], 'headersSize': -1, 'bodySize': 0},
                 'response': {'status': 200, 'statusText': 'OK', 'httpVersion': 'HTTP/1.1',
                              'headers': [{'name': 'Content-Type', 'value': src_headers.get('Content-Type', 'application/json')}],
                              'cookies': [], 'content': {'size': len(src_raw), 'mimeType': 'application/json', 'text': body_text},
                              'redirectURL': '', 'headersSize': -1, 'bodySize': len(src_raw)},
                 'cache': {}, 'timings': {'send': 0, 'wait': 0, 'receive': 0}}
        har = {'log': {'version': '1.2', 'creator': {'name': 'AP-EYE memos-36 adapter (ported)', 'version': '1'},
                       'pages': [], 'entries': [entry]}}
        folder = PRIVATE / 'cases' / cid
        save(folder / 'traffic.har', har)
        save(folder / 'role-private.json', {'value': role_value, 'expected_cookie': expected_cookie, 'source_cookie': source_cookie})
        rows.append({'case_id': cid, 'requester': who, 'owner': owner, 'path': path, 'kind': c.get('kind'),
                     'gold_label': c['gold_label'], 'official_status': c['status'], 'replay_status': rs,
                     'har_sha256': sha((folder / 'traffic.har').read_bytes()), 'role_value_sha256': sha(role_value.encode())})

    pos = sum(1 for r in rows if r['gold_label'] == 'BOLA')
    save(PRIVATE / 'preflight.json',
         {'status': 'PASS', 'at_utc': utc(), 'memos_image': IMAGE, 'case_count': len(rows),
          'positive': pos, 'negative': len(rows) - pos, 'cases_sha256': sha(CASES.read_bytes()), 'rows': rows})
    print('PREFLIGHT_PASS %d/%d  %d BOLA / %d NORMAL' % (len(rows), len(rows), pos, len(rows) - pos), flush=True)
    print('다음 단계: python run.py   (akto-config.json 먼저 채우기)', flush=True)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.stderr.write((e.stderr or b'').decode(errors='replace') + '\n')
        sys.stderr.write('docker 명령 실패. 컨테이너 정리: docker rm -f %s\n' % CONTAINER)
        sys.exit(1)
