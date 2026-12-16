"""Exercise real VulnShop -> gateway -> ES -> first stage -> session -> local LLM -> UI API.

Runs only in the isolated service container; never sends traffic to a supplied remote target.
"""
from __future__ import annotations

from datetime import datetime, timezone
import http.cookiejar
import json
import os
from pathlib import Path
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPCookieProcessor

from ap_eye.collector.session import es_search
from ap_eye.inventory.store import connect


DNS_RETRIES = 10
SERVER_RETRIES = 3


def _open_json(opener, request):
    """Retry bounded startup-only DNS and server failures; keep persistent failures visible."""
    dns_retries_left = DNS_RETRIES - 1
    server_retries_left = SERVER_RETRIES - 1
    while True:
        try:
            with opener.open(request, timeout=15) as response:
                return json.load(response), response.headers.get('X-AP-EYE-Request-ID')
        except HTTPError as error:
            if not 500 <= error.code < 600 or not server_retries_left:
                raise
            server_retries_left -= 1
            time.sleep(2)
        except URLError as error:
            temporary_dns = isinstance(error.reason, socket.gaierror) and error.reason.errno == socket.EAI_AGAIN
            if not temporary_dns or not dns_retries_left:
                raise
            dns_retries_left -= 1
            time.sleep(1)


def main():
    from psycopg.conninfo import conninfo_to_dict
    dsn = os.environ['AP_EYE_DATABASE_URL']
    assert conninfo_to_dict(dsn)['dbname'] == 'ap_eye_demo_test', 'isolated service DB required'
    with connect(dsn) as conn:
        gap = conn.execute("SELECT 1 FROM ops_records WHERE kind='ingest_cursor' "
                           "AND payload->>'environment'='test' AND payload->>'state'='gap' LIMIT 1").fetchone()
    if gap:
        raise RuntimeError('Gateway ingestion gap: inspect the preserved log and recover it in the dashboard before verification.')
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    request_ids = {}

    def call(base, path, body=None, token=None):
        headers = {'Content-Type': 'application/json', 'User-Agent': 'AP-EYE service rehearsal'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        req = Request(base + path, headers=headers, data=json.dumps(body).encode() if body is not None else None)
        payload, request_id = _open_json(opener, req)
        if base == 'http://gateway:8080':
            request_ids[path] = request_id
        return payload

    ops, gateway = 'http://127.0.0.1:52180', 'http://gateway:8080'
    call(ops, '/api/login', {'username': 'admin', 'password': os.environ['AP_EYE_SERVICE_ADMIN_PASSWORD']})
    # Send the complete scenario inside a fresh 15s bucket, beyond the capture's partial first bucket.
    wait = 15 - time.time() % 15 + 1
    print(f'Authenticated dashboard. Starting scenario in {wait:.0f}s.', flush=True)
    time.sleep(wait)
    call(gateway, '/api/products')
    login = call(gateway, '/api/auth/login', {'username': 'john_doe', 'password': 'password123'})
    own_id, token = login['user']['id'], login['token']
    own = call(gateway, f'/api/users/{own_id}', token=token)
    other_id = 1 if own_id != 1 else 2
    foreign = call(gateway, f'/api/users/{other_id}', token=token)
    assert own['user']['id'] == own_id and foreign['user']['id'] == other_id
    anchor = request_ids[f'/api/users/{other_id}']
    assert anchor and len(anchor) == 32, 'gateway request ID header required'
    print('Real requests: recon -> login -> own profile -> other profile (HTTP 200).', flush=True)
    deadline = time.monotonic() + 420
    while time.monotonic() < deadline:
        with connect(dsn) as conn:
            rows = conn.execute("SELECT id,payload FROM ops_records WHERE kind='analysis' "
                "AND payload->>'anchor_request_id'=%s ORDER BY at DESC", (anchor,)).fetchall()
            jobs = conn.execute("SELECT id,payload FROM ops_records WHERE kind='stage2_job' AND payload->>'analysis_id'=ANY(%s)",
                                ([row['id'] for row in rows],)).fetchall() if rows else []
        done = next((row for row in jobs if row['payload']['state'] == 'completed'), None)
        if done:
            job = done['payload']
            session = job['input']['session']
            assert any(event.get('anchor') for event in session['events'])
            phases = [event.get('phase') for event in session['events']]
            assert 'auth' in phases and 'recon' in phases and phases.count('object') >= 2
            assert len(json.dumps(job['input'], ensure_ascii=False).encode()) <= 32768
            hits = es_search()({'query': {'term': {'http.request.id': job['session_request_id']}}, 'size': 1})
            assert hits, 'anchor not indexed in Elasticsearch'
            state = call(ops, '/api/operations')
            shown = state['stage2'].get(job['analysis_id'])
            assert shown and shown['id'] == done['id'] and shown['state'] == 'completed' and shown.get('session')
            report = {'analysis_id': job['analysis_id'], 'job_id': done['id'],
                'model_calls': job['model_calls'], 'session_events': len(session['events']),
                'decision': job['result']['analysis']['decision'], 'dashboard_result': shown['state'],
                'checked_at': datetime.now(timezone.utc).isoformat()}
            if os.environ.get('AP_EYE_ES_MCP') == '1':
                assert job['mcp']['status'] == 'ok' and job['mcp']['tool'] == 'read_session'
                assert job['context_model_calls'] == 1 and shown['mcp'] == job['mcp']
                report['mcp'] = job['mcp']
            assert any(row['payload'].get('ip_reputation', {}).get('counts', {}).get('not_applicable', 0) > 0 for row in rows)
            # Raw IP never reaches the access log or ES; the internal service returns metadata only.
            reputation = hits[0]['_source']['ap_eye']['client']['reputation']
            assert reputation['status'] == 'not_applicable' and reputation['listed'] == -1
            from ap_eye.tests.run_service_reputation import verify_reputation
            report['ip_reputation'] = verify_reputation()
            Path('/tmp/ap-eye-service-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print(json.dumps(report, ensure_ascii=False), flush=True)
            return
        failed = next((row for row in jobs if row['payload']['state'] == 'failed'), None)
        if failed:
            job = failed['payload']
            raise RuntimeError('stage2 failed: ' + str((job.get('result') or {}).get('error_code') or job.get('reason')))
        time.sleep(2)
    raise TimeoutError('No completed service analysis within 420s. Inspect service logs and analysis queue.')


if __name__ == '__main__':
    main()
