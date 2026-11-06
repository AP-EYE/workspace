"""Opt-in same-path gateway -> worker -> baseline -> analysis -> authenticated UI test.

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
from datetime import datetime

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


def at_next_second():
    time.sleep(max(.01, int(time.time()) + 1.05 - time.time()))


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
            rules = {**overview['rules'], 'window_seconds': 1, 'min_normal_windows': 8,
                     'limits': {'requests_high': {'metric': 'requests', 'quantile': .95}},
                     'rules': {'fixture_burst': {'enabled': True, 'alert': True,
                               'all': [{'metric': 'requests', 'op': 'gt', 'limit': 'requests_high'}]}}}
            reply = client.post('/api/analyzers/rules/apply', json={
                'config': rules, 'rules_revision': overview['rules_revision']})
            assert reply.status_code == 200, f'Rule setup failed: HTTP {reply.status_code}'
            worker = threading.Thread(target=run_worker,
                     args=(dsn, log, 'disposable-memos-gateway', stopped),
                     kwargs={'test_source': 'Memos 0.9.0', 'interval': .2}, daemon=True)
            worker.start()
            # The sole real gateway source supplies all normal and observed requests.
            for _ in range(8):
                at_next_second()
                get_memo(state['gateway_port'], cookie)
            at_next_second()
            get_memo(state['gateway_port'], cookie)  # closes the last normal window
            def grouped():
                with connect(dsn) as conn:
                    row = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()
                if not row:
                    return None
                events = [event for event in row['payload']['events'] if event['api_id'] == 'GET /api/memo/{id}']
                return events if len(events) >= 9 else None
            events = wait_for(grouped, 'nine gateway requests in the automatic snapshot')
            actor = events[0]['actor']
            scoped = [event for event in events if event['actor'] == actor]
            starts = sorted({datetime.fromisoformat(event['timestamp'].replace('Z', '+00:00'))
                             .replace(microsecond=0).isoformat() for event in scoped})
            if len(starts) < 9:
                raise RuntimeError('Gateway timestamps did not create nine distinct windows')
            normal_starts = starts[:8]
            reply = client.post('/api/analyzers/baseline', json={
                'api_id': 'GET /api/memo/{id}', 'actor': actor,
                'normal_starts': normal_starts, 'complete_windows_confirmed': True})
            assert reply.status_code == 200, f'Baseline selection failed: HTTP {reply.status_code}'
            baseline_id = reply.json()['id']
            at_next_second()
            for _ in range(12):
                get_memo(state['gateway_port'], cookie)
            def alert_row():
                with connect(dsn) as conn:
                    return conn.execute("SELECT id,payload FROM ops_records WHERE kind='analysis' "
                                        "AND payload->>'origin'='auto_window' AND payload->'result'->>'alert'='true' "
                                        "ORDER BY at DESC LIMIT 1").fetchone()
            found = wait_for(alert_row, 'gateway-sourced alert after baseline')
            data = found['payload']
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
            return {'environment': 'test', 'gateway_http_gets': 21, 'baseline_windows': len(normal_starts),
                    'baseline_id': baseline_id, 'analysis_id': found['id'], 'analysis_origin': data['origin'],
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
