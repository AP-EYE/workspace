"""Persistent local Memos fixture. All generated credentials stay under .runtime.

From src/: python -m ap_eye.tests.run_memos_target start
          python -m ap_eye.tests.run_memos_target ops
          python -m ap_eye.tests.run_memos_target stop
Uses its own labelled Docker resources and a separate *_test database.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import time

from ap_eye.tests.run_memos_integration import FixtureClient

SRC = Path(__file__).resolve().parents[2]
RUNTIME = SRC / '.runtime' / 'memos-target'
CURRENT = RUNTIME / 'current.json'
LABEL = 'ap-eye.memos-fixture'
IMAGE = 'neosmemo/memos@sha256:e603733905dc4d8bf625ac143b8da87f0d5a8c11c8d9d5bc9cebc41b127400f7'
GATEWAY_IMAGE = 'nginx:1.31.5-alpine'


def docker(*args: str) -> str:
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        # Do not echo commands, container configuration or HTTP credentials.
        raise RuntimeError(f'Docker {args[0]} failed; check Docker Desktop and resource status')
    return result.stdout.strip()


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    path.chmod(0o600)


def write_login_guide(run: Path, state: dict, accounts: dict) -> None:
    lines = [f"AP-EYE 테스트 운영 화면: http://127.0.0.1:{state['ops_port']}",
             '아래 비밀번호는 이 테스트 서버 전용입니다. 따옴표 없이 복사하세요.', '']
    for role, password in accounts['ops'].items():
        lines.extend([f'아이디: {role}', f'비밀번호: {password}', ''])
    lines.extend([f"Memos 앱: http://127.0.0.1:{state['gateway_port']}", 'AP-EYE 계정과 다릅니다.', ''])
    for account in accounts['memos'].values():
        lines.extend([f"아이디: {account['username']}", f"비밀번호: {account['password']}", ''])
    path = run / 'login-accounts.txt'
    path.write_text('\n'.join(lines), encoding='utf-8')
    path.chmod(0o600)


def load_state() -> dict:
    state = json.loads(CURRENT.read_text(encoding='utf-8'))
    if not re.fullmatch(r'[a-f0-9]{12}', state.get('run_id', '')):
        raise ValueError('Invalid local fixture state')
    # Derive resource names from our run identifier, never arbitrary stored names.
    return state


def names(state: dict) -> tuple[str, str, str]:
    stem = 'apeye-memos99-' + state['run_id']
    return stem + '-app', stem + '-gateway', stem + '-network'


def owned(kind: str, name: str, run_id: str) -> dict | None:
    result = subprocess.run(['docker', kind, 'inspect', name], capture_output=True, text=True, timeout=15)
    if result.returncode:
        if 'No such' in result.stderr or 'not found' in result.stderr:
            return None
        raise RuntimeError('Cannot inspect fixture resources; no cleanup was attempted')
    row = json.loads(result.stdout)[0]
    labels = (row.get('Config') or {}).get('Labels') if kind == 'container' else row.get('Labels')
    if (labels or {}).get(LABEL) != run_id:
        raise ValueError('Resource ownership does not match; refusing to modify it')
    return row


def cleanup(state: dict) -> None:
    app, gateway, network = names(state)
    # Check every owner before removing any resource.
    rows = [(kind, name, owned(kind, name, state['run_id']))
            for kind, name in [('container', gateway), ('container', app), ('network', network)]]
    for kind, name, row in rows:
        if row is not None:
            docker('rm', '-f', name) if kind == 'container' else docker('network', 'rm', name)


def active(state: dict) -> None:
    if state.get('status') != 'ready':
        raise ValueError('Fixture is not ready; run start or inspect status')
    for name in names(state)[:2]:
        row = owned('container', name, state['run_id'])
        if row is None or not row['State']['Running']:
            raise ValueError('Fixture is stopped; old ports and cookies cannot be reused')


def folder(state: dict) -> Path:
    return RUNTIME / state['run_id']


def public_status(state: dict) -> dict:
    return {'run_id': state['run_id'], 'status': state['status'], 'environment': 'test',
            'memos_url': f"http://127.0.0.1:{state['gateway_port']}",
            'ops_url': f"http://127.0.0.1:{state['ops_port']}",
            'database': f"ap_eye_memos_{state['run_id']}_test",
            'accounts_file': str(folder(state) / 'accounts.json'),
            'login_guide': str(folder(state) / 'login-accounts.txt'),
            'scan_config': str(folder(state) / 'target.json'),
            'openapi': str(folder(state) / 'openapi.json')}


def check_ports(*ports: int) -> None:
    if len(set(ports)) != len(ports):
        raise ValueError('Use different app, gateway and ops ports')
    for port in ports:
        if not 1024 <= port <= 65535:
            raise ValueError('Ports must be in 1024..65535')
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', port))


def start(args) -> dict:
    if CURRENT.exists() and load_state().get('status') != 'stopped':
        raise ValueError('A fixture already exists; use status or stop before starting a new one')
    check_ports(args.app_port, args.gateway_port, args.ops_port)
    docker('info', '--format', '{{.ServerVersion}}')
    state = {'run_id': secrets.token_hex(6), 'status': 'starting',
             'app_port': args.app_port, 'gateway_port': args.gateway_port, 'ops_port': args.ops_port}
    run = folder(state)
    run.mkdir(parents=True)
    (run / 'logs').mkdir()
    write_json(CURRENT, state)
    app, gateway, network = names(state)
    try:
        docker('network', 'create', '--label', f'{LABEL}={state["run_id"]}', network)
        docker('run', '-d', '--name', app, '--label', f'{LABEL}={state["run_id"]}',
               '--network', network, '--network-alias', 'memos-target',
               '-p', f'127.0.0.1:{args.app_port}:5230', IMAGE)
        alice, bob = FixtureClient(args.app_port), FixtureClient(args.app_port)
        deadline = time.monotonic() + 30
        while True:
            try:
                alice.request('GET', '/api/status')
                break
            except (OSError, RuntimeError):
                if time.monotonic() > deadline:
                    raise RuntimeError('Memos startup timed out') from None
                time.sleep(.2)
        passwords = {name: secrets.token_urlsafe(24) for name in ('alice', 'bob')}
        alice.request('POST', '/api/auth/signup', {'username': 'alice', 'password': passwords['alice'], 'role': 'HOST'})
        aid = alice.request('POST', '/api/auth/signin', {'username': 'alice', 'password': passwords['alice']})['data']['id']
        alice.request('POST', '/api/user', {'username': 'bobby', 'password': passwords['bob'], 'role': 'USER'})
        bid = bob.request('POST', '/api/auth/signin', {'username': 'bobby', 'password': passwords['bob']})['data']['id']
        if (aid, bid) != (1, 2):
            raise RuntimeError('Unexpected fixture account IDs')
        ids = []
        for owner, client in [('alice', alice), ('bob', bob)]:
            for visibility in ('PUBLIC', 'PROTECTED', 'PRIVATE'):
                ids.append(client.request('POST', '/api/memo', {'content': f'{owner}-{visibility}-test', 'visibility': visibility})['data']['id'])
        if ids != list(range(1, 7)):
            raise RuntimeError('Unexpected fixture object IDs')
        accounts = {'memos': {
            'alice': {'username': 'alice', 'password': passwords['alice'], 'cookie': alice.cookie},
            'bob': {'username': 'bobby', 'password': passwords['bob'], 'cookie': bob.cookie}},
            'ops': {role: secrets.token_urlsafe(24) for role in ('admin', 'analyst', 'viewer')}}
        write_json(run / 'accounts.json', accounts)
        write_login_guide(run, state, accounts)
        config = json.loads((SRC / 'examples/memos-local.json').read_text(encoding='utf-8'))
        config['base_url'] = f'http://127.0.0.1:{args.gateway_port}'
        for account in config['accounts']:
            account['auth']['env'] = f'AP_EYE_TARGET_MEMOS_{account["name"].upper()}_COOKIE'
        write_json(run / 'target.json', config)
        paths = {'/api/status': {'get': {}}, '/api/auth/signin': {'post': {}},
                 '/api/memo': {'get': {}, 'post': {}}, '/api/memo/{id}': {'get': {}}}
        descriptions = {
            ('/api/status', 'get'): ('서버 상태 확인', '로컬 Memos 서버의 상태를 확인합니다.'),
            ('/api/auth/signin', 'post'): ('테스트 계정 로그인', '이 테스트 환경에서 만든 계정으로 로그인합니다.'),
            ('/api/memo', 'get'): ('메모 목록 조회', '현재 계정으로 볼 수 있는 메모 목록을 조회합니다. 목록의 객체·소유자·정책 대조에 사용합니다.'),
            ('/api/memo', 'post'): ('테스트 메모 생성', 'Memos 사용자가 메모를 만드는 경로입니다. AP-EYE 읽기 검사에서는 호출하지 않습니다.'),
            ('/api/memo/{id}', 'get'): ('메모 단건 조회', '객체 ID에 해당하는 메모 하나를 조회합니다. 두 계정의 응답을 비교하는 테스트 경로입니다.'),
        }
        for path, methods in paths.items():
            for method, operation in methods.items():
                operation['summary'], operation['description'] = descriptions[path, method]
                operation['responses'] = {'200': {'description': 'Memos local test'}}
        write_json(run / 'openapi.json', {'openapi': '3.0.0', 'info': {'title': 'Memos local test subset', 'version': '0.9.0'}, 'paths': paths})
        env = run / 'gateway.env'
        env.write_text('AP_EYE_TARGET_UPSTREAM=memos-target:5230\nAP_EYE_API_PREFIX=/api/\n'
                       'NGINX_ENVSUBST_OUTPUT_DIR=/etc/nginx\n'
                       'NGINX_ENVSUBST_FILTER=^(AP_EYE_TARGET_UPSTREAM|AP_EYE_API_PREFIX)$\n'
                       f'AP_EYE_LOG_KEY={secrets.token_hex(32)}\n', encoding='utf-8')
        env.chmod(0o600)
        mounts = [(SRC / 'ap_eye/gateway/target.conf.template', '/etc/nginx/templates/nginx.conf.template', True),
                  (SRC / 'ap_eye/gateway/metadata.js', '/etc/nginx/njs/metadata.js', True),
                  (SRC / 'ap_eye/gateway/origin.js', '/etc/nginx/njs/origin.js', True),
                  (run / 'logs', '/var/log/ap_eye', False)]
        mount_args = [item for local, remote, ro in mounts for item in
                      ['--mount', f'type=bind,source={local},target={remote}' + (',readonly' if ro else '')]]
        docker('run', '-d', '--name', gateway, '--label', f'{LABEL}={state["run_id"]}',
               '--network', network, '-p', f'127.0.0.1:{args.gateway_port}:8080',
               '--env-file', str(env), *mount_args, GATEWAY_IMAGE)
        gateway_client = FixtureClient(args.gateway_port)
        deadline = time.monotonic() + 20
        while True:
            try:
                gateway_client.request('GET', '/api/status')
                break
            except (OSError, RuntimeError):
                if time.monotonic() > deadline:
                    raise RuntimeError('Gateway startup timed out') from None
                time.sleep(.2)
        docker('exec', gateway, 'nginx', '-t')
        state['status'] = 'ready'
        write_json(CURRENT, state)
        return public_status(state)
    except Exception:
        cleanup(state)
        state['status'] = 'stopped'
        write_json(CURRENT, state)
        raise


def credentials(state: dict) -> dict:
    active(state)
    return json.loads((folder(state) / 'accounts.json').read_text(encoding='utf-8'))


def scan_environment(accounts: dict) -> dict:
    return {f'AP_EYE_TARGET_MEMOS_{name.upper()}_COOKIE': value['cookie']
            for name, value in accounts['memos'].items()}


def database_dsn(state: dict) -> str:
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    admin = conninfo_to_dict(os.environ.get('AP_EYE_DATABASE_URL', 'postgresql://ap_eye:ap_eye_dev@127.0.0.1:55432/postgres'))
    if admin.get('host') not in {'127.0.0.1', 'localhost', '::1'}:
        raise ValueError('The fixture may only create a database on a loopback PostgreSQL server')
    dbname = f"ap_eye_memos_{state['run_id']}_test"
    admin['dbname'] = 'postgres'
    with psycopg.connect(make_conninfo(**admin), autocommit=True, connect_timeout=5) as conn:
        if not conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', (dbname,)).fetchone():
            conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(dbname)))
    return make_conninfo(**{**admin, 'dbname': dbname})


def ops(state: dict) -> None:
    accounts = credentials(state)
    from ap_eye.inventory.store import connect
    from ap_eye.ops import auth
    from ap_eye.ops.server import serve
    dsn = database_dsn(state)
    with connect(dsn) as conn:
        auth.ensure_schema(conn)
        for role, password in accounts['ops'].items():
            if not conn.execute('SELECT 1 FROM users WHERE username=%s', (role,)).fetchone():
                auth.create_user(conn, role, password, role)
    os.environ.update(scan_environment(accounts))
    os.environ['AP_EYE_TARGET_PROFILE'] = str(folder(state) / 'target.json')
    os.environ['AP_EYE_GATEWAY_LOG'] = str(folder(state) / 'logs/access.log')
    os.environ['AP_EYE_TRAFFIC_SOURCE'] = 'Memos 0.9.0 test'
    serve(dsn, state['ops_port'], test_source='Memos 0.9.0')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('start')
    create.add_argument('--app-port', type=int, default=18090)
    create.add_argument('--gateway-port', type=int, default=58091)
    create.add_argument('--ops-port', type=int, default=52181)
    for name in ('status', 'stop', 'ops'):
        commands.add_parser(name)
    scan = commands.add_parser('scan')
    scan.add_argument('--approve', action='store_true', required=True)
    args = parser.parse_args()
    if args.command == 'start':
        result = start(args)
    else:
        state = load_state()
        if args.command == 'stop':
            cleanup(state)
            state['status'] = 'stopped'
            write_json(CURRENT, state)
        elif args.command == 'ops':
            ops(state)
            return
        elif args.command == 'scan':
            from ap_eye.scan import run_configured
            from ap_eye.pipeline import write_report
            from ap_eye.targets import load_config
            result = run_configured(load_config(folder(state) / 'target.json'), folder(state) / 'scan',
                                    approved=True, environ=scan_environment(credentials(state)))
            result['environment'] = 'test'
            result['limitations'].append('Memos fixture connectivity check; not production detection accuracy')
            write_report(result, folder(state) / 'scan')
            report = folder(state) / 'scan/report.md'
            report.write_text('> Memos 테스트 환경의 연결 검증 결과입니다. 운영 트래픽이나 탐지 성능 수치가 아닙니다.\n\n'
                              + report.read_text(encoding='utf-8'), encoding='utf-8')
            result = {'environment': 'test', 'requests_sent': result['active_scan']['requests_sent'],
                      'verdicts': [f['verdict'] for f in result['active_scan']['findings']]}
            print(json.dumps(result, ensure_ascii=False))
            return
        elif state['status'] == 'ready':
            active(state)
        result = public_status(state)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
