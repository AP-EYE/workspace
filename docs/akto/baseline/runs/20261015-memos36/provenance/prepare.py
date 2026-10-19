#!/usr/bin/env python3
"""Memos-36 preflight: build the official fixture on memos-090, replay the 36 official
requests, and write per-case HAR seeds + role values for the Akto runner.

Mirrors docs/dataset/validation-2026-10-06/scripts/validate_memos_http.py (same users,
same memo creation order) and the PR #25 wger adapter (owner's successful request as
the seed; attacker role = official requester; same-principal / anonymous handling).

Secrets (session cookies, fixture password) are written only under RUN/private and are
never printed.
"""
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

RUN = Path('/home/h34hg0/akto_code/memos36-run')
PRIVATE = RUN / 'private'
CASES = Path('/home/h34hg0/workspace/docs/dataset/validation-2026-10-06/cases.jsonl')
BASE = 'http://127.0.0.1:5230'
HAR_HOST = 'http://memos-090:5230'   # reachable from both Akto testing containers


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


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
        r = urllib.request.urlopen(req, timeout=10)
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
    """Strip volatile timestamps so a fresh fixture compares with the official capture."""
    if isinstance(body, dict):
        return {k: norm(v) for k, v in body.items() if not k.endswith('Ts')}
    if isinstance(body, list):
        return [norm(x) for x in body]
    return body


def main():
    if (RUN / 'preflight.json').exists():
        sys.exit('preflight already sealed: ' + str(RUN / 'preflight.json'))
    cases = [json.loads(s) for s in CASES.read_text(encoding='utf-8').splitlines() if s]
    cases = [c for c in cases if c['app'] == 'Memos']
    assert len(cases) == 36 and sum(c['gold_bola'] for c in cases) == 8

    status, body, _, _ = call('GET', '/api/status')
    assert status == 200 and body['data'].get('host') is None, 'memos-090 must be a fresh, empty instance'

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
    memos = {}
    for owner in ('alice', 'bob'):
        for vis in ('PUBLIC', 'PROTECTED', 'PRIVATE'):
            s, b, _, _ = call('POST', '/api/memo', cookies[owner], {'content': f'{owner}-{vis}-synthetic', 'visibility': vis})
            assert s == 200, (s, b)
            memos[(owner, vis)] = b['data']['id']
    assert ids == {'alice': 1, 'bob': 2}
    assert [memos[(o, v)] for o in ('alice', 'bob') for v in ('PUBLIC', 'PROTECTED', 'PRIVATE')] == [1, 2, 3, 4, 5, 6]
    save(PRIVATE / 'fixture-private.json', {'cookies': cookies, 'ids': ids, 'at_utc': utc()})

    rows = []
    for c in cases:
        cid, who, owner, path = c['case_id'], c['requester'], c['owner'], c['path']
        actual_cookie = None if who == 'anonymous' else cookies[who]
        replay_status, replay_body, replay_raw, _ = call('GET', path, actual_cookie)
        assert replay_status == c['status'], (cid, 'status', replay_status, c['status'])
        assert norm(replay_body) == norm(c['response']), (cid, 'official replay body mismatch')

        # Seed = owner's own successful request (Akto needs a 2xx original to mutate).
        source_cookie = cookies[owner]
        src_status, _, src_raw, src_headers = call('GET', path, source_cookie)
        assert src_status == 200, (cid, 'owner seed not successful', src_status)

        # Role value Akto will put into the Cookie header.
        if who == 'anonymous':
            role_value = source_cookie            # unchanged -> Akto removes the header
            expected_cookie = None
        elif who == owner:
            role_value = 'apeye_same_principal=1; ' + source_cookie   # same session, different string
            expected_cookie = role_value
            s2, b2, _, _ = call('GET', path, role_value)
            assert s2 == replay_status and norm(b2) == norm(replay_body), (cid, 'same-principal adapter changed the response')
        else:
            role_value = cookies[who]
            expected_cookie = role_value

        body_text = src_raw.decode('utf-8')
        qs = []
        if '?' in path:
            for kv in path.split('?', 1)[1].split('&'):
                k, _, v = kv.partition('=')
                qs.append({'name': k, 'value': v})
        entry = {
            'startedDateTime': utc(), 'time': 0,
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
        har = {'log': {'version': '1.2', 'creator': {'name': 'AP-EYE Memos-36 adapter', 'version': '1'}, 'pages': [], 'entries': [entry]}}
        folder = PRIVATE / 'cases' / cid
        save(folder / 'traffic.har', har)
        save(folder / 'replay.json', {'status': replay_status, 'body': replay_body})
        save(folder / 'role-private.json', {'value': role_value, 'expected_cookie': expected_cookie, 'source_cookie': source_cookie})
        rows.append({'case_id': cid, 'requester': who, 'owner': owner, 'path': path, 'kind': c['kind'],
                     'gold_label': c['gold_label'], 'official_status': c['status'], 'replay_status': replay_status,
                     'exact_official_body_ignoring_ts': True,
                     'role_group': [who, owner if who in ('anonymous',) or who == owner else 'other'],
                     'har_sha256': sha((folder / 'traffic.har').read_bytes()),
                     'role_value_sha256': sha(role_value.encode())})
    save(RUN / 'preflight.json', {'status': 'PASS', 'at_utc': utc(), 'memos_image': 'neosmemo/memos:0.9.0',
                                  'cases_sha256': sha(CASES.read_bytes()), 'case_count': 36, 'positive': 8,
                                  'negative': 28, 'rows': rows})
    print(json.dumps({'preflight': 'PASS', 'cases': len(rows),
                      'by_gold': {g: sum(r['gold_label'] == g for r in rows) for g in ('BOLA', 'NORMAL')}}))


if __name__ == '__main__':
    main()
