"""Test-owned /2 request-scoring smoke for the isolated integrated service (no detection-quality claim).

Runs only inside the service ``ops`` container (``python scripts/service.py verify-ml``). It trains a tiny fixture
per-request model on synthetic projections, uploads it into the isolated test scope (ap_eye_demo_test database, the
service's own test source), makes it the active model for the check, drives REAL traffic
VulnShop -> evidence gateway -> access.log -> auto-ingest -> rule clear -> per-request score, and then reads the
persisted analysis (score, model provenance, coverage, request ID) back. The previous active-model selection is restored
and the fixture model deleted afterwards. Nothing here is a production default and nothing touches the normal dashboard DB.

The fixture exists only so the plumbing can be proven; its score/threshold say nothing about detection quality.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import json
import math
import os
from pathlib import Path
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPCookieProcessor
from uuid import uuid4

API_ID = 'GET /api/users/{id}'
FIXTURE_NAME = 'ap-eye-service-ml-smoke-fixture (test only)'
OPS, GATEWAY = 'http://127.0.0.1:52180', 'http://gateway:8080'
GATEWAY_LOG = '/var/log/ap_eye/access.log'
REPORT = Path('/tmp/ap-eye-service-ml-check.json')
CAVEAT = 'fixture model on synthetic data: plumbing check only, no detection-quality claim, not a BOLA verdict'
REQUEST_TIMEOUT_SECONDS = 90  # fresh containers import and validate the skops bundle on the first upload
DNS_RETRIES = 10
CLEANUP_HTTP_RETRIES = 3
RUN_LOCK = 'ap-eye-service-ml-smoke'
JOURNAL_ID = 'service-ml-smoke:active'
JOURNAL_KIND = 'service_ml_smoke_run'
JOURNAL_VERSION = 1


def _open_json(opener, request):
    """Retry only Docker's temporary DNS response; keep HTTP and model failures visible."""
    for attempt in range(DNS_RETRIES):
        try:
            with opener.open(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                return json.load(response), response.headers
        except URLError as error:
            temporary_dns = isinstance(error.reason, socket.gaierror) and error.reason.errno == socket.EAI_AGAIN
            if not temporary_dns or attempt + 1 == DNS_RETRIES:
                raise
            time.sleep(1)


def _cleanup_call(call, *args, **kwargs):
    """Retry transient server failures only while restoring test-owned model state."""
    for attempt in range(CLEANUP_HTTP_RETRIES):
        try:
            return call(*args, **kwargs)
        except HTTPError as error:
            if not 500 <= error.code < 600 or attempt + 1 == CLEANUP_HTTP_RETRIES:
                raise
            time.sleep(1)


def _opaque_id(value) -> bool:
    return isinstance(value, str) and len(value) == 32 and all(ch in '0123456789abcdef' for ch in value)


def acquire_run_lock(conn) -> None:
    """Refuse a concurrent smoke before either process can mutate the shared active-model pointer."""
    row = conn.execute('SELECT pg_try_advisory_lock(hashtext(%s)) AS locked', (RUN_LOCK,)).fetchone()
    if not row or row['locked'] is not True:
        raise RuntimeError('Another integrated-service ML smoke is still running')


def _validate_journal(value, source: str) -> dict:
    valid = (isinstance(value, dict) and value.get('version') == JOURNAL_VERSION
             and _opaque_id(value.get('run_id')) and _opaque_id(value.get('model_id'))
             and (value.get('previous_model_id') is None or _opaque_id(value.get('previous_model_id')))
             and (value.get('previous_revision') is None or _opaque_id(value.get('previous_revision')))
             and (value.get('activation_revision') is None or _opaque_id(value.get('activation_revision')))
             and value.get('fixture_name') == f"{FIXTURE_NAME} [{value.get('run_id')}]"
             and value.get('source_name') == source and isinstance(value.get('started_at'), str))
    if not valid:
        raise RuntimeError('Integrated-service ML smoke recovery journal is invalid')
    return value


def read_journal(conn, source: str) -> dict | None:
    row = conn.execute('SELECT payload FROM ops_records WHERE id=%s AND kind=%s',
                       (JOURNAL_ID, JOURNAL_KIND)).fetchone()
    return _validate_journal(row['payload'], source) if row else None


def write_journal(conn, value: dict, source: str) -> None:
    from psycopg.types.json import Jsonb
    value = _validate_journal(value, source)
    conn.execute('INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,%s,%s,%s)',
                 (JOURNAL_ID, JOURNAL_KIND, 'service-ml-smoke', Jsonb(value)))
    # The model API commits on another connection. Persist the recovery owner
    # before any later HTTP mutation can outlive this process.
    conn.commit()


def mark_journal_activated(conn, run_id: str, model_id: str, revision: str) -> None:
    """Record the exact pointer revision created by this run before traffic starts."""
    if not all(_opaque_id(value) for value in (run_id, model_id, revision)):
        raise RuntimeError('Integrated-service ML smoke activation identity is invalid')
    from psycopg.types.json import Jsonb
    updated = conn.execute(
        "UPDATE ops_records SET payload=payload || %s, at=now() "
        "WHERE id=%s AND kind=%s AND payload->>'run_id'=%s AND payload->>'model_id'=%s "
        "AND payload->>'activation_revision' IS NULL",
        (Jsonb({'activation_revision': revision}), JOURNAL_ID, JOURNAL_KIND, run_id, model_id))
    if updated.rowcount != 1:
        raise RuntimeError('Integrated-service ML smoke recovery journal changed unexpectedly')
    conn.commit()


def clear_journal(conn, run_id: str) -> None:
    deleted = conn.execute("DELETE FROM ops_records WHERE id=%s AND kind=%s AND payload->>'run_id'=%s",
                           (JOURNAL_ID, JOURNAL_KIND, run_id))
    if deleted.rowcount != 1:
        raise RuntimeError('Integrated-service ML smoke recovery journal changed unexpectedly')
    conn.commit()


def journal_model_exists(conn, journal: dict) -> bool:
    row = conn.execute("SELECT 1 FROM ops_records WHERE id=%s AND kind='ml_model' "
                       "AND payload->>'environment'='test' AND payload->>'source_name'=%s "
                       "AND payload->>'name'=%s",
                       (journal['model_id'], journal['source_name'], journal['fixture_name'])).fetchone()
    return row is not None


def cleanup_fixture(call, model_id: str, previous: str | None,
                    activation_revision: str | None) -> tuple[list[Exception], str | None]:
    """Restore only the exact model pointer revision created by this run."""
    errors = []
    state = None
    active_after = None
    try:
        state, _ = _cleanup_call(call, OPS, '/api/analyzers/ml-models?limit=1')
        active_after = state['active_model_id']
    except Exception as error:
        errors.append(error)
    owns_active_pointer = (state is not None and state['active_model_id'] == model_id
                           and activation_revision is not None
                           and state['active_revision'] == activation_revision)
    if state is not None and state['active_model_id'] == model_id and not owns_active_pointer:
        errors.append(RuntimeError('ML smoke fixture was selected by another actor; recovery journal retained'))
        return errors, active_after
    if owns_active_pointer:
        try:
            if previous is None:
                _cleanup_call(call, OPS, '/api/analyzers/ml-models/default',
                              {'active_revision': state['active_revision']})
            else:
                _cleanup_call(call, OPS, f'/api/analyzers/ml-models/{previous}/activate',
                              {'active_revision': state['active_revision']})
            active_after = previous
        except Exception as error:
            errors.append(error)
    try:
        _cleanup_call(call, OPS, f'/api/analyzers/ml-models/{model_id}', method='DELETE')
    except Exception as error:
        errors.append(error)
    return errors, active_after


def recover_interrupted_run(call, conn, source: str) -> None:
    """Recover only the journal owner after this process has acquired RUN_LOCK."""
    journal = read_journal(conn, source)
    if journal is None:
        return
    if not journal_model_exists(conn, journal):
        clear_journal(conn, journal['run_id'])
        return
    errors, _active = cleanup_fixture(call, journal['model_id'], journal['previous_model_id'],
                                      journal['activation_revision'])
    if errors:
        raise RuntimeError('Interrupted ML smoke recovery failed') from errors[0]
    clear_journal(conn, journal['run_id'])


def fixture_projections(api_id: str = API_ID) -> list[dict]:
    """60 synthetic per-request samples with every feature measured (own-profile-like reads)."""
    from ap_eye.analyzers.ml_request_adapter import project_requests
    items = []
    for i in range(60):
        event = {'request_id': f'{i:032x}', 'time': '2026-01-01T00:00:00Z', 'method': 'GET', 'path': '/api/users/1',
                 'query': '', 'duration_ms': 2.0 + i % 9, 'status': 200, 'request': {'bytes': 0},
                 'response': {'bytes': 120 + (i % 5) * 11},
                 'evidence': {'response': {'objects': 1}, 'request': {'query_params': 0}}}
        items.append({'event': event, 'api_id': api_id, 'actor': 'fixture-actor',
                      'record_sequential': i % 2, 'owner_is_other': 0})
    return project_requests(items)


def fixture_bundle_bytes(api_id: str = API_ID) -> bytes:
    """A real, freshly trained schema-2 request bundle (small IForest). Training happens in a temp dir."""
    from tempfile import TemporaryDirectory
    from ap_eye.analyzers.train_ml_screening import train_request_bundle
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'fixture.skops'
        train_request_bundle(detector_name='iforest', api_id=api_id, requests=fixture_projections(api_id),
                             params={'contamination': 0.1, 'random_state': 0, 'n_estimators': 10}, output_path=path)
        return path.read_bytes()


def request_key(request_id: str, source_id: str | None = None) -> str:
    """The persisted per-request identity for a gateway request ID (the first occurrence of that ID).

    Live auto-ingest namespaces every projected key by the file source (``sha256(source_id\0 base)[:32]``, same
    formula as ``ap_eye.ops.auto_ingest``); direct uploads keep the raw adapter key even with an upload source ID.
    """
    from ap_eye.analyzers.ml_request_adapter import _hash
    base = _hash('rid:' + request_id)
    if source_id is None:
        return base
    return hashlib.sha256((source_id + '\0' + base).encode()).hexdigest()[:32]


def find_log_line(lines, request_id: str) -> dict | None:
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get('request_id') == request_id:
            return record
    return None


def check_log_record(record: dict, request_id: str, forbidden: tuple = ()) -> None:
    """The access-log line carries the same ID, owner-aware evidence, and none of the raw values in ``forbidden``."""
    assert record.get('request_id') == request_id, 'log request_id differs from the response header'
    evidence = record.get('evidence') or {}
    assert evidence.get('schema') == 'ap-eye.request-evidence/1', 'gateway is not the evidence gateway'
    assert (evidence.get('owners') or {}).get('status') == 'ok', 'ownership evidence missing (AP_EYE_OWNERSHIP)'
    text = json.dumps(record)
    for value in forbidden:
        assert value and value not in text, 'a raw secret/body value reached the access log'


def check_analysis(payload: dict, *, request_id: str, model_id: str, bundle_sha256: str, source: str,
                   allow_unscoped: bool = False) -> dict:
    """Assert the persisted analysis of the rule-cleared window was scored per request by the fixture model.

    Live auto-ingest scopes the request_key by source_id. Only the direct import harness may explicitly
    expect the raw adapter key for an upload or a legacy payload without a source ID.
    """
    assert payload.get('environment') == 'test' and payload.get('source_name') == source, 'analysis is not in the test scope'
    assert payload.get('anchor_request_id') == request_id, 'analysis anchor differs from the gateway request ID'
    assert payload.get('ml_mode') == 'request', 'service is not in AP_EYE_ML_MODE=request'
    rule = payload.get('rule_result') or {}
    assert rule.get('alert') is not True and (payload.get('routing') or {}).get('reason') != 'rule_hit', \
        'the window was rule-hit, so ML did not run: ' + json.dumps(rule)[:300]
    ml = payload.get('ml_result') or {}
    assert ml.get('status') == 'ok' and ml.get('unit') == 'request', 'no per-request score: ' + json.dumps(ml)[:300]
    assert ml.get('request_count') == 1 and ml.get('scored_count') == 1, 'unexpected request counts'
    detail = ml.get('detail') or {}  # provenance is merged into detail when the result has one
    assert detail.get('model_id') == model_id and detail.get('model_source') == 'uploaded', 'not scored by the fixture model'
    assert detail.get('bundle_sha256') == bundle_sha256, 'bundle digest differs from the uploaded fixture'
    assert all(isinstance(ml.get(name), (int, float)) and math.isfinite(ml[name]) for name in ('score', 'threshold'))
    source_id = payload.get('source_id')
    assert source_id or allow_unscoped, 'analysis payload has no source_id; request_key cannot be source-scoped'
    if allow_unscoped and (not source_id or source_id.startswith('upload:')):
        expected_key = request_key(request_id)
    else:
        expected_key = request_key(request_id, source_id)
    rows = ml.get('requests') or []
    assert len(rows) == 1 and rows[0]['request_key'] == expected_key and rows[0]['status'] == 'ok'
    coverage = ml.get('coverage') or {}
    assert coverage.get('owner_known') == 1 and coverage.get('owner_other') == 0 and coverage.get('owner_unknown') == 0, \
        'login-linked own profile must be a known, non-foreign owner: ' + json.dumps(coverage)
    return {'analysis_status': ml['status'], 'anomalous': ml['anomalous'], 'score': ml['score'],
            'threshold': ml['threshold'], 'routing': payload.get('routing'), 'coverage': coverage,
            'request_coverage': payload.get('request_coverage'), 'model_id': detail['model_id'],
            'model_name': detail.get('model_name'), 'bundle_sha256': detail['bundle_sha256'], 'request_key': rows[0]['request_key']}


def main():
    from psycopg.conninfo import conninfo_to_dict
    from ap_eye.inventory.store import connect
    dsn = os.environ['AP_EYE_DATABASE_URL']
    assert conninfo_to_dict(dsn)['dbname'] == 'ap_eye_demo_test', 'isolated service DB required'
    assert os.environ.get('AP_EYE_ML_MODE') == 'request', 'the isolated service must run AP_EYE_ML_MODE=request'
    source = os.environ['AP_EYE_OPS_TEST_SOURCE']
    assert os.environ.get('AP_EYE_TRAFFIC_SOURCE') == source, 'ingestion and UI source names must match'
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(base, path, body=None, token=None, method=None, headers=None):
        merged = {'Content-Type': 'application/json', 'User-Agent': 'AP-EYE service ML smoke', **(headers or {})}
        if token:
            merged['Authorization'] = 'Bearer ' + token
        req = Request(base + path, headers=merged, method=method,
                      data=json.dumps(body).encode() if body is not None else None)
        return _open_json(opener, req)

    with connect(dsn) as control:
        acquire_run_lock(control)
        call(OPS, '/api/login', {'username': 'admin', 'password': os.environ['AP_EYE_SERVICE_ADMIN_PASSWORD']})
        recover_interrupted_run(call, control, source)
        state, _ = call(OPS, '/api/analyzers/ml-models?limit=1')
        previous, previous_revision = state['active_model_id'], state['active_revision']
        run_id = uuid4().hex
        fixture_name = f'{FIXTURE_NAME} [{run_id}]'
        data = fixture_bundle_bytes()
        sha = hashlib.sha256(data).hexdigest()
        created, _ = call(OPS, '/api/analyzers/ml-models', {
            'name': fixture_name, 'detector_name': 'iforest', 'bundle_b64': base64.b64encode(data).decode('ascii')})
        model_id = created['model']['id']
        journal = {'version': JOURNAL_VERSION, 'run_id': run_id, 'model_id': model_id,
                   'fixture_name': fixture_name, 'previous_model_id': previous,
                   'previous_revision': previous_revision, 'activation_revision': None, 'source_name': source,
                   'started_at': datetime.now(timezone.utc).isoformat()}
        cleanup_errors = []
        active_after = None
        activation_revision = None
        journal_written = False
        try:
            write_journal(control, journal, source)
            journal_written = True
            # Use the revision captured with the previous selection. If an operator
            # changes the active model while the bundle uploads, the API's CAS must
            # reject this smoke instead of overwriting that newer selection.
            activated, _ = call(OPS, f'/api/analyzers/ml-models/{model_id}/activate',
                                {'active_revision': previous_revision})
            activation_revision = activated['active_revision']
            mark_journal_activated(control, run_id, model_id, activation_revision)
            report = drive_and_check(call, dsn, connect, model_id=model_id, sha=sha, source=source)
        finally:  # never let cleanup replace the smoke's original failure
            cleanup_errors, active_after = cleanup_fixture(call, model_id, previous, activation_revision)
            if journal_written and not cleanup_errors:
                try:
                    clear_journal(control, run_id)
                except Exception as error:
                    cleanup_errors.append(error)
        if cleanup_errors:
            raise RuntimeError('ML smoke cleanup failed; no detection result was accepted') from cleanup_errors[0]
    report['restored_active_model_id'] = active_after
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False), flush=True)


def drive_and_check(call, dsn, connect, *, model_id: str, sha: str, source: str) -> dict:
    # A fresh 15 s bucket, beyond the capture's partial first bucket; one read of one object stays rule-clear
    # (the service rule needs two distinct objects), so the window is scored by ML instead of rule-hit.
    wait = 15 - time.time() % 15 + 1
    print(f'Fixture model active. Starting one rule-clear request in {wait:.0f}s.', flush=True)
    time.sleep(wait)
    password = 'password123'
    login, _ = call(GATEWAY, '/api/auth/login', {'username': 'john_doe', 'password': password})
    token = login['token']
    request_id = uuid4().hex
    own, headers = call(GATEWAY, f"/api/users/{login['user']['id']}", token=token, headers={'X-Request-ID': request_id})
    assert own['user']['id'] == login['user']['id']
    assert headers.get('X-Request-ID') == request_id and headers.get('X-AP-EYE-Request-ID') == request_id, \
        'gateway must echo one correlation ID on both headers'
    print('Real request sent: login -> own profile (HTTP 200).', flush=True)
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        with connect(dsn) as conn:
            row = conn.execute("SELECT id,payload FROM ops_records WHERE kind='analysis' "
                               "AND payload->>'anchor_request_id'=%s", (request_id,)).fetchone()
        if row:
            checked = check_analysis(row['payload'], request_id=request_id, model_id=model_id, bundle_sha256=sha, source=source)
            lines = Path(GATEWAY_LOG).read_text(encoding='utf-8', errors='replace').splitlines()
            record = find_log_line(lines, request_id)
            assert record is not None, 'request ID not found in the gateway access log'
            check_log_record(record, request_id, forbidden=(password, token))
            return {'request_id': request_id, 'analysis_id': row['id'], **checked, 'log_owner_status': record['evidence']['owners']['status'],
                    'caveat': CAVEAT, 'checked_at': datetime.now(timezone.utc).isoformat()}
        time.sleep(2)
    raise TimeoutError('No persisted analysis for the smoke request within 240s. Inspect ops logs and the ingest cursor.')


if __name__ == '__main__':
    main()
