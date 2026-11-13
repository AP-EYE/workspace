"""Opt-in same-path gateway -> worker -> fixed rule -> authenticated UI test.

Use only with a disposable run_memos_target fixture; never target the development DB.
From src/: python -m ap_eye.tests.run_auto_ingest_e2e --run-id <fixture-run-id>
The script creates/drops its own _test DB and prints no login material.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from ap_eye.inventory.store import connect
from ap_eye.collector.gateway import read_gateway_log
from ap_eye.ops import auth
from ap_eye.ops.auto_ingest import run_worker
from ap_eye.ops.server import create_app
from ap_eye.tests.run_memos_target import active, credentials, database_dsn, folder, load_state
from ap_eye.tests.test_inventory_store import ADMIN_DSN


def wait_for(predicate, label: str, timeout: float = 30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.1)
    raise RuntimeError(f'Timed out waiting for {label}')


def get_memo(port: int, cookie: str) -> None:
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        conn.request('GET', '/api/memo/1', headers={'Cookie': cookie})
        result = conn.getresponse()
        result.read()
        if result.status != 200:
            raise RuntimeError(f'Fixture gateway returned HTTP {result.status}')
    finally:
        conn.close()


def burst_rules(current: dict) -> dict:
    """Explicitly apply a fixture-only count threshold on the common five-minute window."""
    return {**current, 'window_seconds': 300,
            'rules': {'fixture_burst': {'enabled': True, 'alert': True,
                       'description': '시험 환경에서 5분간 요청 10건 이상',
                       'all': [{'metric': 'requests', 'op': 'gte', 'value': 10}]}}}


def run(run_id: str) -> dict:
    state = load_state()
    if state['run_id'] != run_id or state['status'] != 'ready':
        raise ValueError('Explicit run-id must match a ready disposable fixture')
    active(state)
    log = folder(state)/'logs/access.log'
    existing, counts = read_gateway_log(log.read_text(encoding='utf-8').splitlines())
    if counts['failed'] or any(event['method'] == 'GET' and event['path'] == '/api/memo/1' for event in existing):
        raise ValueError('Fixture log is not fresh; create another disposable fixture')
    dbname = f'ap_eye_memos_{run_id}_test'
    admin = {**conninfo_to_dict(ADMIN_DSN), 'dbname': 'postgres'}
    if admin.get('host') not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('Only a loopback PostgreSQL fixture may be used')
    with psycopg.connect(make_conninfo(**admin), connect_timeout=5) as conn:
        if conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', (dbname,)).fetchone():
            raise ValueError('Refusing to replace an existing database')
    os.environ['AP_EYE_DATABASE_URL'] = ADMIN_DSN  # used only by the fixture DB creator
    dsn = database_dsn(state)
    if conninfo_to_dict(dsn).get('dbname') != dbname or not dbname.endswith('_test'):
        raise ValueError('Fixture database safety check failed')
    stopped = threading.Event()
    worker = None
    try:
        account = credentials(state)
        cookie = account['memos']['alice']['cookie']
        os.environ['AP_EYE_GATEWAY_LOG'] = str(log)
        password = secrets.token_urlsafe(24)
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
            auth.create_user(conn, 'e2e-admin', password, 'admin')
        with TestClient(create_app(dsn, test_source='Memos 0.9.0')) as client:
            reply = client.post('/api/login', json={'username': 'e2e-admin', 'password': password})
            assert reply.status_code == 200, 'Login failed'
            spec = (folder(state)/'openapi.json').read_text(encoding='utf-8')
            reply = client.post('/api/inputs/spec', json={'text': spec})
            assert reply.status_code == 200, f'Spec import failed: HTTP {reply.status_code}'
            overview = client.get('/api/operations').json()
            rules = burst_rules(overview['rules'])
            reply = client.post('/api/analyzers/rules/apply', json={
                'config': rules, 'rules_revision': overview['rules_revision']})
            assert reply.status_code == 200, f'Rule setup failed: HTTP {reply.status_code}'
            worker = threading.Thread(target=run_worker,
                     args=(dsn, log, 'disposable-memos-gateway', stopped),
                     kwargs={'test_source': 'Memos 0.9.0', 'interval': .2}, daemon=True)
            worker.start()
            # Keep the requests within one 300-second bucket; the worker evaluates it once closed.
            remaining = 300 - time.time() % 300
            if remaining < 30:
                time.sleep(remaining + .1)
            burst_start = int(time.time()) // 300 * 300
            for _ in range(12):
                get_memo(state['gateway_port'], cookie)
            if int(time.time()) // 300 * 300 != burst_start:
                raise RuntimeError('Gateway burst crossed the five-minute observation boundary')
            def alert_row():
                with connect(dsn) as conn:
                    return conn.execute("SELECT id,payload FROM ops_records WHERE kind='analysis' "
                                        "AND payload->>'origin'='auto_window' AND payload->'result'->>'alert'='true' "
                                        "ORDER BY at DESC LIMIT 1").fetchone()
            found = wait_for(alert_row, 'gateway-sourced fixed-rule alert', timeout=330)
            data = found['payload']
            actor = data['actor']
            assert data['api_id'] == 'GET /api/memo/{id}'
            assert data['start'] == datetime.fromtimestamp(burst_start, timezone.utc).isoformat().replace('+00:00', 'Z')
            assert data['duration_seconds'] == 300
            assert data['result']['observed']['requests'] >= 12
            assert data['rule_info']['fixture_burst']['all'] == rules['rules']['fixture_burst']['all']
            # An authenticated UI and its underlying read endpoint must show this same row.
            page = client.get('/traffic')
            assert page.status_code == 200 and 'text/html' in page.headers['content-type']
            display = client.get('/api/operations')
            assert display.status_code == 200
            shown = display.json()
            assert shown['environment'] == 'test'
            assert any(row['id'] == found['id'] for row in shown['analyses'])
            assert data['batch_id'] == shown['input']['traffic']['id']
            assert data['actor'] == actor and data['source_name'] == 'disposable-memos-gateway'
            assert data['environment'] == 'test' and data['result']['status'] == 'ok'
            assert data['result']['alert'] is True
            return {'environment': 'test', 'gateway_http_gets': 12, 'window_seconds': 300,
                    'rule': 'fixture_burst', 'analysis_id': found['id'], 'analysis_origin': data['origin'],
                    'result_status': data['result']['status'], 'alert': data['result']['alert'],
                    'batch_matches_ui': True, 'authenticated_ui_http': page.status_code,
                    'isolated_database_removed': True,
                    'scope': 'controlled fixture alert; not a confirmed BOLA vulnerability or operational detection'}
    finally:
        stopped.set()
        if worker:
            worker.join(timeout=15)
            if worker.is_alive():
                raise RuntimeError('Worker did not stop; refusing to drop its database')
        with psycopg.connect(make_conninfo(**admin), autocommit=True, connect_timeout=5) as conn:
            conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(dbname)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.run_id), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
