#!/usr/bin/env python3
"""
wger 2.4 전용 30케이스 preflight (팀 prepare.py 포팅).
AP-EYE/workspace docs/akto/baseline/runs/20261016-wger60-v1856/provenance/prepare.py 기반.
동일 로직(seed=소문자 token / role=대문자 Token / anonymous는 role=seed), 경로만 이 폴더 기준으로 수정.
팀 원본은 2.4+2.5 60개지만, 여기선 2.4만(HOSTS 참고) → 실제로 30개만 재생/생성.

하는 일:
  wger 2.4 컨테이너를 새로 띄우고 fixture를 만든 뒤,
  2.4 케이스 30개를 재생(replay)해 공식 정답과 일치하는지 검증하고,
  케이스마다 Akto에 넣을  traffic.har + role 값을 private/cases/<case_id>/ 에 생성한다.
  (cases.jsonl 엔 2.4+2.5 60개가 다 있지만, 아래 버전 필터로 2.4 30개만 처리)

사용법 (PowerShell, Docker Desktop 켠 상태 — Burp/Akto 는 이 단계엔 필요 없음):
    python prepare.py
끝나면:  private/preflight.json (PASS 30/30) + private/cases/*/traffic.har, role-private.json
정리:   docker stop apeye-wger60-24

토큰은 private/ 안에만 저장되고 화면엔 안 찍힌다. private/ 는 공유 금지.
"""
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUN = HERE
PRIVATE = RUN / 'private'
SCRIPTS = HERE                       # fixture 스크립트가 이 폴더에 같이 있음
CASES = HERE / 'cases.jsonl'
IMAGES = {'2.4': 'sha256:fd2302524d6fd7c2ddd647d1aa90d6848b98fe1e712906d49feab5ec88f3aaa9',
          '2.5': 'sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df'}
# (컨테이너이름, 호스트포트) — memos 18753 / 간이 wger 18752 와 안 겹치게
# 2.4만 테스트 (2.5는 수정 버전이라 제외). 2.5도 하려면 아래에 '2.5' 줄 추가.
HOSTS = {'2.4': ('apeye-wger60-24', 18762)}
# Akto 테스트 컨테이너가 도달할 호스트 (HAR 안의 request url 에 박힘)
AKTO_REACH = 'host.docker.internal'


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def cmd(*args):
    return subprocess.check_output(list(args), stderr=subprocess.PIPE).decode('utf-8')


def get(base, path, auth, cid):
    headers = {'Accept': 'application/json', 'X-AP-EYE-Case-ID': cid}
    if auth is not None:
        headers['Authorization'] = auth
    req = urllib.request.Request(base + path, headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    raw = r.read()
    try:
        body = json.loads(raw)
    except ValueError:
        body = {'non_json': raw.decode(errors='replace')[:200]}
    return {'status': r.status, 'body': body, 'body_text': raw.decode(errors='replace'),
            'response_headers': dict(r.headers), 'request_headers': headers}


def main():
    if (RUN / 'private' / 'preflight.json').exists():
        sys.exit('preflight already sealed — 다시 하려면 private/ 폴더를 비우세요')
    cases = [json.loads(s) for s in CASES.read_text(encoding='utf-8').splitlines() if s]
    cases = [c for c in cases if c['app'] == 'wger']
    assert len(cases) == 60 and sum(c['gold_bola'] for c in cases) == 14, \
        ('cases.jsonl 에서 wger 60건/14 BOLA 가 아님', len(cases))
    rows = []
    for version, (name, port) in HOSTS.items():
        if cmd('docker', 'ps', '-a', '--filter', 'name=^/%s$' % name, '--format', '{{.Names}}').strip():
            raise RuntimeError('이미 같은 이름 컨테이너 존재: ' + name + ' (docker rm -f ' + name + ' 후 재시도)')
        args = ['docker', 'run', '-d', '--name', name, '-p', '127.0.0.1:%d:8000' % port,
                '--entrypoint', 'tail']
        for item in ['DJANGO_DB_ENGINE=django.db.backends.sqlite3',
                     'DJANGO_DB_DATABASE=/tmp/apeye-wger60.sqlite3',
                     'DJANGO_DB_USER=unused', 'DJANGO_DB_PASSWORD=unused', 'DJANGO_DB_HOST=localhost',
                     'DJANGO_DB_PORT=5432', 'DJANGO_DEBUG=True']:
            args += ['-e', item]
        cmd(*args, 'wger/server@' + IMAGES[version], '-f', '/dev/null')
        assert cmd('docker', 'inspect', '--format', '{{.Image}}', name).strip() == IMAGES[version]
        cmd('docker', 'exec', name, 'python3', 'manage.py', 'migrate', '--noinput', '--verbosity', '0')
        for src, dst in [('wger_nutrition_probe.py', 'nutrition.py'), ('wger_list_probe.py', 'list.py'),
                         ('wger_bootstrap.py', 'bootstrap.py')]:
            cmd('docker', 'cp', str(SCRIPTS / src), '%s:/tmp/%s' % (name, dst))
        cmd('docker', 'exec', name, 'python3', 'manage.py', 'shell', '-c',
            "exec(open('/tmp/bootstrap.py').read())")
        fixture = json.loads(cmd('docker', 'exec', name, 'cat', '/tmp/fixture.json'))
        save(PRIVATE / ('fixture-%s-private.json' % version), fixture)
        cmd('docker', 'exec', '-d', name, 'python3', 'manage.py', 'runserver', '0.0.0.0:8000', '--noreload')
        base = 'http://127.0.0.1:%d' % port
        for _ in range(90):
            try:
                if get(base, '/api/v2/nutritionplan/', None, 'HEALTH')['status'] == 403:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            raise RuntimeError('wger startup failed ' + version)

        for c in [c for c in cases if c['version'] == version]:
            cid = c['case_id']
            group = 'nutrition' if 'owner' in c else 'list'
            tokens = fixture[group + '_tokens']
            who = c['requester']
            owner = c.get('owner', 'alice')
            source_auth = 'token ' + tokens[owner]                           # seed: 소유자, 소문자 token
            actual_auth = None if who == 'anonymous' else \
                'Token ' + ('invalid' if who == 'invalid' else tokens[who])  # role: 요청자, 대문자 Token
            replay = get(base, c['path'], actual_auth, cid)                  # 실제 요청자로 재생
            assert replay['status'] == c['status'] and replay['body'] == c['response'], \
                (cid, 'official replay mismatch', replay['status'], replay['body'])
            source = get(base, c['path'], source_auth, cid)                  # seed (소유자 성공 요청)
            assert source['status'] == 200, (cid, 'seed not successful', source['status'])
            canon = get(base, c['path'], 'Token ' + tokens[owner], cid)
            assert canon['status'] == source['status'] and canon['body'] == source['body']
            role_auth = source_auth if who == 'anonymous' else actual_auth   # anonymous -> role=seed (인증제거)
            folder = PRIVATE / 'cases' / cid
            save(folder / 'replay.json', {'status': replay['status'], 'body': replay['body']})
            save(folder / 'role-private.json',
                 {'value': role_auth, 'expected_auth': actual_auth, 'source_auth': source_auth})
            body = source['body_text']
            har_url = 'http://%s:%d%s' % (AKTO_REACH, port, c['path'])
            entry = {'startedDateTime': utc(), 'time': 0,
                     'request': {'method': 'GET', 'url': har_url, 'httpVersion': 'HTTP/1.1',
                                 'headers': [{'name': k, 'value': v} for k, v in source['request_headers'].items()],
                                 'queryString': [], 'cookies': [], 'headersSize': -1, 'bodySize': 0},
                     'response': {'status': 200, 'statusText': 'OK', 'httpVersion': 'HTTP/1.1',
                                  'headers': [{'name': 'Content-Type',
                                               'value': source['response_headers'].get('Content-Type', 'application/json')}],
                                  'cookies': [], 'content': {'size': len(body.encode()),
                                                             'mimeType': 'application/json', 'text': body},
                                  'redirectURL': '', 'headersSize': -1, 'bodySize': len(body.encode())},
                     'cache': {}, 'timings': {'send': 0, 'wait': 0, 'receive': 0}}
            save(folder / 'traffic.har',
                 {'log': {'version': '1.2',
                          'creator': {'name': 'AP-EYE wger-60 adapter (ported)', 'version': '1'},
                          'pages': [], 'entries': [entry]}})
            rows.append({'case_id': cid, 'version': version, 'requester': who, 'owner': c.get('owner'),
                         'path': c['path'], 'gold_label': c['gold_label'], 'official_status': c['status'],
                         'replay_status': replay['status'], 'exact_official_body': True,
                         'role_value_sha256': sha(role_auth.encode()),
                         'har_sha256': sha((folder / 'traffic.har').read_bytes())})
        print(json.dumps({'version': version, 'replayed': sum(r['version'] == version for r in rows)}), flush=True)

    pos = sum(1 for r in rows if r['gold_label'] == 'BOLA')
    save(PRIVATE / 'preflight.json',
         {'status': 'PASS', 'at_utc': utc(), 'images': IMAGES, 'versions': list(HOSTS),
          'case_count': len(rows), 'positive': pos, 'negative': len(rows) - pos,
          'cases_sha256': sha(CASES.read_bytes()), 'rows': rows})
    print('PREFLIGHT_PASS %d/%d exact status and JSON body; %d BOLA / %d NORMAL'
          % (len(rows), len(rows), pos, len(rows) - pos), flush=True)
    print('다음 단계: python run.py   (akto-config.json 먼저 채우기)', flush=True)


if __name__ == '__main__':
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.stderr.write((e.stderr or b'').decode(errors='replace') + '\n')
        sys.stderr.write('docker 명령 실패. 컨테이너 정리: docker rm -f apeye-wger60-24 apeye-wger60-25\n')
        sys.exit(1)
