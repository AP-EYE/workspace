#!/usr/bin/env python3
"""wger-60 preflight for Akto 1.85.6: rebuild the official fixture in fresh wger 2.4 / 2.5
containers, replay the 60 official requests, and write per-case HAR seeds + role values.

Same adapter as PR #25 (docs/akto/baseline/runs/20261015-wger60/provenance/audit-scripts/prepare.py):
  seed  = owner's successful request with lowercase 'token' scheme (lists: alice)
  role  = official requester with canonical 'Token' scheme (same-principal controls keep auth),
          anonymous -> role equals seed so Akto's removeAuthIfNotChanged strips the header,
          invalid   -> 'Token invalid'.
Tokens stay in RUN/private (never printed).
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

RUN = Path('/home/h34hg0/akto_code/wger60-run')
PRIVATE = RUN / 'private'
SCRIPTS = Path('/mnt/c/Users/imcas/AppData/Local/hermes/cache/scratch/pr25')
CASES = Path('/home/h34hg0/workspace/docs/dataset/validation-2026-10-06/cases.jsonl')
NETWORK = 'akto1856_default'
IMAGES = {'2.4': 'sha256:fd2302524d6fd7c2ddd647d1aa90d6848b98fe1e712906d49feab5ec88f3aaa9',
          '2.5': 'sha256:1cac2c62b8d85b54dab16291df802a1cdbf66828201b8df6104db0400320f0df'}
HOSTS = {'2.4': ('apeye-wger60-1856-24', 18764), '2.5': ('apeye-wger60-1856-25', 18765)}


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def save(p, v):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def cmd(*args):
    return subprocess.check_output(list(args), stderr=subprocess.PIPE).decode('utf-8')


def get(url, auth, cid):
    headers = {'Accept': 'application/json', 'X-AP-EYE-Case-ID': cid}
    if auth is not None:
        headers['Authorization'] = auth
    req = urllib.request.Request(url, headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=15)
    except urllib.error.HTTPError as e:
        r = e
    raw = r.read()
    return {'status': r.status, 'body': json.loads(raw), 'body_text': raw.decode(),
            'response_headers': dict(r.headers), 'request_headers': headers}


def main():
    if (RUN / 'preflight.json').exists():
        sys.exit('preflight already sealed')
    cases = [json.loads(s) for s in CASES.read_text(encoding='utf-8').splitlines() if s]
    cases = [c for c in cases if c['app'] == 'wger']
    assert len(cases) == 60 and sum(c['gold_bola'] for c in cases) == 14
    rows = []
    for version, (name, port) in HOSTS.items():
        if cmd('docker', 'ps', '-a', '--filter', f'name=^/{name}$', '--format', '{{.Names}}').strip():
            raise RuntimeError('refusing to reuse existing container ' + name)
        args = ['docker', 'run', '-d', '--name', name, '--network', NETWORK, '-p', f'127.0.0.1:{port}:8000',
                '--entrypoint', 'tail']
        for item in ['DJANGO_DB_ENGINE=django.db.backends.sqlite3', 'DJANGO_DB_DATABASE=/tmp/apeye-official60.sqlite3',
                     'DJANGO_DB_USER=unused', 'DJANGO_DB_PASSWORD=unused', 'DJANGO_DB_HOST=localhost',
                     'DJANGO_DB_PORT=5432', 'DJANGO_DEBUG=True']:
            args += ['-e', item]
        cmd(*args, IMAGES[version], '-f', '/dev/null')
        assert cmd('docker', 'inspect', '--format', '{{.Image}}', name).strip() == IMAGES[version]
        cmd('docker', 'exec', name, 'python3', 'manage.py', 'migrate', '--noinput', '--verbosity', '0')
        for src, dst in [('wger_nutrition_probe.py', 'nutrition.py'), ('wger_list_probe.py', 'list.py'),
                         ('wger_bootstrap.py', 'bootstrap.py')]:
            cmd('docker', 'cp', str(SCRIPTS / src), f'{name}:/tmp/{dst}')
        cmd('docker', 'exec', name, 'python3', 'manage.py', 'shell', '-c', "exec(open('/tmp/bootstrap.py').read())")
        fixture = json.loads(cmd('docker', 'exec', name, 'cat', '/tmp/fixture.json'))
        save(PRIVATE / f'fixture-{version}-private.json', fixture)
        cmd('docker', 'exec', '-d', name, 'python3', 'manage.py', 'runserver', '0.0.0.0:8000', '--noreload')
        for _ in range(90):
            try:
                if get(f'http://127.0.0.1:{port}/api/v2/nutritionplan/', None, 'HEALTH')['status'] == 403:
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
            source_auth = 'token ' + tokens[owner]
            actual_auth = None if who == 'anonymous' else 'Token ' + ('invalid' if who == 'invalid' else tokens[who])
            url = f'http://127.0.0.1:{port}' + c['path']
            replay = get(url, actual_auth, cid)
            assert replay['status'] == c['status'] and replay['body'] == c['response'], (cid, 'official replay mismatch', replay['status'])
            source = get(url, source_auth, cid)
            assert source['status'] == 200, (cid, 'seed not successful')
            canon = get(url, 'Token ' + tokens[owner], cid)
            assert canon['status'] == source['status'] and canon['body'] == source['body']
            role_auth = source_auth if who == 'anonymous' else actual_auth
            folder = PRIVATE / 'cases' / cid
            save(folder / 'replay.json', {'status': replay['status'], 'body': replay['body']})
            save(folder / 'role-private.json', {'value': role_auth, 'expected_auth': actual_auth, 'source_auth': source_auth})
            body = source['body_text']
            entry = {'startedDateTime': utc(), 'time': 0,
                     'request': {'method': 'GET', 'url': f'http://{name}:8000' + c['path'], 'httpVersion': 'HTTP/1.1',
                                 'headers': [{'name': k, 'value': v} for k, v in source['request_headers'].items()],
                                 'queryString': [], 'cookies': [], 'headersSize': -1, 'bodySize': 0},
                     'response': {'status': 200, 'statusText': 'OK', 'httpVersion': 'HTTP/1.1',
                                  'headers': [{'name': 'Content-Type', 'value': source['response_headers'].get('Content-Type', 'application/json')}],
                                  'cookies': [], 'content': {'size': len(body.encode()), 'mimeType': 'application/json', 'text': body},
                                  'redirectURL': '', 'headersSize': -1, 'bodySize': len(body.encode())},
                     'cache': {}, 'timings': {'send': 0, 'wait': 0, 'receive': 0}}
            save(folder / 'traffic.har', {'log': {'version': '1.2', 'creator': {'name': 'AP-EYE wger-60 adapter (1.85.6 rerun)', 'version': '1'},
                                                  'pages': [], 'entries': [entry]}})
            rows.append({'case_id': cid, 'version': version, 'requester': who, 'owner': c.get('owner'), 'path': c['path'],
                         'gold_label': c['gold_label'], 'official_status': c['status'], 'replay_status': replay['status'],
                         'exact_official_body': True, 'role_value_sha256': sha(role_auth.encode()),
                         'har_sha256': sha((folder / 'traffic.har').read_bytes())})
        print(json.dumps({'version': version, 'replayed': sum(r['version'] == version for r in rows)}), flush=True)
    save(RUN / 'preflight.json', {'status': 'PASS', 'at_utc': utc(), 'images': IMAGES, 'case_count': 60,
                                  'positive': 14, 'negative': 46, 'cases_sha256': sha(CASES.read_bytes()), 'rows': rows})
    print('PREFLIGHT_PASS 60/60 exact status and JSON body; 14 BOLA / 46 NORMAL', flush=True)


if __name__ == '__main__':
    main()
