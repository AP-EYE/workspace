"""#100 same-case integration check on current develop (2026-11-06 demo freeze).

From the repository root: python -B docs/integration/2026-11-06-e2e/run_check.py
Needs Docker Desktop with the Memos 0.9.0 / nginx / postgres:17-alpine images already pulled,
Chrome + Playwright, and Ollama with exaone3.5:2.4b already pulled (for the LLM step).
Everything runs on loopback in throwaway containers and a throwaway DB. Nothing is downloaded,
committed or published. Gold labels are read only after the scan, never given to scanner or model.
Based on ../2026-11-03-manual-flow/run_check.py; flow updated for #123/#128/#137.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / 'src'
OUT = Path(__file__).resolve().parent / 'evidence'
sys.path.insert(0, str(SRC))

import httpx
import uvicorn
from fastapi.testclient import TestClient
from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.tests import run_memos_target as fixture

API = 'GET /api/memo/{id}'
WIDTH = 2      # ponytail: test-only window/baseline sizes, not calibration (default rules: 300 s, 8 windows)
SPACING = 8
SOURCE = 'Memos integration100 test'


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def port_open(port):
    with socket.socket() as probe:
        probe.settimeout(.5)
        return probe.connect_ex(('127.0.0.1', port)) == 0


def save(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def docker(*args):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError('Docker operation failed: ' + args[0])
    return result.stdout.strip()


def call(client, method, path, body=None, expected=200):
    response = client.request(method, path, json=body) if body is not None else client.request(method, path)
    if response.status_code != expected:
        raise AssertionError(f'{method} {path}: HTTP {response.status_code}, expected {expected}')
    return response.json()


def wait_until(stamp):
    while time.time() < stamp:
        time.sleep(min(.05, max(0, stamp - time.time())))


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace('+00:00', 'Z')


def stamp_of(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00')).timestamp()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    original_containers = set(docker('ps', '-aq', '--no-trunc').splitlines())
    run_id = secrets.token_hex(5)
    pg_name = 'apeye-100e2e-pg-' + run_id
    label = 'ap-eye.integration100'
    state = server = thread = ollama = None
    clients = []
    result = {'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'tested_at': utc(time.time()), 'status': 'in_progress',
              'source_kind': 'local Memos 0.9.0 test requests recorded by the real metadata gateway'}
    exceptions = result['exceptions'] = {}
    try:
        password = secrets.token_urlsafe(24)
        docker('run', '-d', '--pull=never', '--name', pg_name, '--label', label + '=' + run_id,
               '--memory', '512m', '--tmpfs', '/var/lib/postgresql/data:rw,size=256m',
               '-p', '127.0.0.1::5432', '-e', 'POSTGRES_USER=review',
               '-e', 'POSTGRES_DB=ap_eye_integration100_test', '-e', 'POSTGRES_PASSWORD=' + password,
               'postgres:17-alpine')
        for _ in range(100):
            if subprocess.run(['docker', 'exec', pg_name, 'pg_isready', '-U', 'review'], capture_output=True).returncode == 0:
                break
            time.sleep(.2)
        else:
            raise RuntimeError('Test PostgreSQL did not become ready')
        time.sleep(1)
        pg_port = docker('port', pg_name, '5432/tcp').rsplit(':', 1)[1]
        dsn = f'postgresql://review:{password}@127.0.0.1:{pg_port}/ap_eye_integration100_test'

        print('1/9 Memos + gateway fixture', flush=True)
        ports = [free_port() for _ in range(3)]
        fixture.start(SimpleNamespace(app_port=ports[0], gateway_port=ports[1], ops_port=ports[2]))
        state = fixture.load_state()
        accounts = fixture.credentials(state)
        run = fixture.folder(state)
        log_path = run / 'logs/access.log'
        target = json.loads((run / 'target.json').read_text(encoding='utf-8'))
        os.environ.update(fixture.scan_environment(accounts))
        os.environ.pop('AP_EYE_GATEWAY_LOG', None)
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
            conn.execute('TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records')
            for role in ('admin', 'analyst', 'viewer'):
                auth.create_user(conn, role, accounts['ops'][role], role)

        print('2/9 Exception: no gateway log configured', flush=True)
        with TestClient(create_app(dsn, test_source=SOURCE)) as no_log:
            call(no_log, 'POST', '/api/login', {'username': 'analyst', 'password': accounts['ops']['analyst']})
            response = no_log.post('/api/inputs/gateway-local', json={})
            exceptions['gateway_log_not_configured'] = {'status': response.status_code, 'detail': response.json().get('detail')}
            assert response.status_code == 409

        os.environ['AP_EYE_GATEWAY_LOG'] = str(log_path)
        os.environ['AP_EYE_TRAFFIC_SOURCE'] = SOURCE
        server = uvicorn.Server(uvicorn.Config(create_app(dsn, test_source=SOURCE), host='127.0.0.1',
                                               port=ports[2], log_level='error'))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        else:
            raise RuntimeError('Operations server did not start')
        base_url = f'http://127.0.0.1:{ports[2]}'
        sessions = {}
        for role in ('admin', 'analyst', 'viewer'):
            client = httpx.Client(base_url=base_url, timeout=120, trust_env=False)
            clients.append(client)
            call(client, 'POST', '/api/login', {'username': role, 'password': accounts['ops'][role]})
            sessions[role] = client
        admin, analyst, viewer = (sessions[role] for role in ('admin', 'analyst', 'viewer'))

        overview = call(admin, 'GET', '/api/operations')
        assert overview['input']['traffic'] is None
        statuses = {}
        for path, body in (('/api/analyzers/replay', {'api_id': API, 'actor': 'unselected', 'config': overview['rules'],
                                                      'normal_starts': [utc(time.time() - 60)], 'observed_start': utc(time.time())}),
                           ('/api/analyzers/baseline', {'api_id': API, 'actor': 'unselected', 'complete_windows_confirmed': True,
                                                        'normal_starts': [utc(time.time() - 60)]})):
            statuses[path] = analyst.post(path, json=body).status_code
        exceptions['no_imported_traffic'] = statuses
        assert set(statuses.values()) == {409}

        print('3/9 Spec + test rules (2 s windows, 3 normal windows)', flush=True)
        result['spec_import'] = call(analyst, 'POST', '/api/inputs/spec', {'text': (run / 'openapi.json').read_text(encoding='utf-8')})
        rules = {**overview['rules'], 'window_seconds': WIDTH, 'min_normal_windows': 3}
        applied = call(admin, 'POST', '/api/analyzers/rules/apply', {'config': rules, 'rules_revision': overview['rules_revision']})
        result['rules_apply'] = {'window_seconds': WIDTH, 'min_normal_windows': 3, 'response_keys': sorted(applied)}

        def receipts():
            return [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines() if line.strip()]

        def get_memo(memo_id):
            connection = http.client.HTTPConnection('127.0.0.1', ports[1], timeout=5)
            try:
                connection.request('GET', f'/api/memo/{memo_id}', headers={'Cookie': accounts['memos']['alice']['cookie']})
                response = connection.getresponse()
                response.read()
                return response.status
            finally:
                connection.close()

        print('4/9 Real gateway traffic: 3 normal windows + 1 suspicious window (alice)', flush=True)
        sent = time.time()
        statuses = [get_memo(1)]
        skew = stamp_of(receipts()[-1]['time']) - (sent + time.time()) / 2  # gateway clock - host clock
        first = (math.floor((time.time() + skew) / SPACING) + 2) * SPACING  # gateway-clock window starts
        groups = [first + index * SPACING for index in range(4)]
        for start in groups[:3]:
            wait_until(start - skew + .3)
            statuses += [get_memo(4) for _ in range(8)]
        wait_until(groups[3] - skew + .3)
        statuses += [get_memo(1 + index % 6) for index in range(20)]
        wait_until(groups[3] + WIDTH - skew + 1.5)
        memo_rows = [row for row in receipts() if row['method'] == 'GET' and row['path'].startswith('/api/memo/')
                     and stamp_of(row['time']) >= first - 1]
        assert len(memo_rows) == 44, len(memo_rows)
        for start, rows in zip(groups, (memo_rows[0:8], memo_rows[8:16], memo_rows[16:24], memo_rows[24:44])):
            assert all(start <= stamp_of(row['time']) < start + WIDTH for row in rows), 'request crossed its window'
        result['traffic'] = {'generated_gets': len(statuses), 'statuses': dict(Counter(statuses)),
                             'gateway_minus_host_seconds': round(skew, 3),
                             'normal_starts': [utc(s) for s in groups[:3]], 'observed_start': utc(groups[3])}

        print('5/9 Import -> no baseline -> baseline -> re-import -> same-window re-evaluation', flush=True)
        import1 = call(analyst, 'POST', '/api/inputs/gateway-local', {})
        overview = call(admin, 'GET', '/api/operations')
        actor = max((row for row in overview['groups'] if row['api_id'] == API), key=lambda row: row['requests'])['actor']
        mine = lambda data: [row for row in data['analyses'] if row['payload'].get('api_id') == API
                             and row['payload'].get('actor') == actor and row['payload'].get('origin') == 'import_window']
        before = mine(overview)
        assert len(before) == 1 and stamp_of(before[0]['payload']['start']) == groups[3]
        exceptions['import_without_baseline'] = {'analysis_id': before[0]['id'], **{
            key: before[0]['payload']['result'].get(key) for key in ('status', 'alert', 'reason')}}
        assert before[0]['payload']['result']['alert'] is None

        baseline_body = {'api_id': API, 'actor': actor, 'normal_starts': [utc(s) for s in groups[:3]]}
        unconfirmed = analyst.post('/api/analyzers/baseline', json=baseline_body).status_code
        viewer_baseline = viewer.post('/api/analyzers/baseline', json={**baseline_body, 'complete_windows_confirmed': True}).status_code
        baseline = call(analyst, 'POST', '/api/analyzers/baseline', {**baseline_body, 'complete_windows_confirmed': True})
        exceptions['baseline_unconfirmed_status'] = unconfirmed
        exceptions['baseline_by_viewer_status'] = viewer_baseline
        assert unconfirmed == 400 and viewer_baseline == 403

        import2 = call(analyst, 'POST', '/api/inputs/gateway-local', {})
        overview = call(admin, 'GET', '/api/operations')
        after = mine(overview)
        suspicious = after[0]
        assert len(after) == 1 and suspicious['id'] == before[0]['id']
        assert suspicious['payload']['result']['status'] == 'ok' and suspicious['payload']['result']['alert'] is True
        result['suspicious_window'] = {'analysis_id': suspicious['id'], 'baseline_id': baseline['id'],
                                       'revised': suspicious['payload'].get('revised'),
                                       'result': suspicious['payload']['result']}
        call(analyst, 'POST', f'/api/results/{suspicious["id"]}/state', {'state': 'reviewing'})
        analyses_before = len(overview['analyses'])
        import3 = call(analyst, 'POST', '/api/inputs/gateway-local', {})
        overview = call(admin, 'GET', '/api/operations')
        again = mine(overview)
        exceptions['same_window_reimport'] = {'evaluations_saved': [import1['evaluations'], import2['evaluations'], import3['evaluations']],
                                              'same_analysis_id': again[0]['id'] == suspicious['id'],
                                              'state_kept': again[0]['payload']['state'],
                                              'analysis_rows': [analyses_before, len(overview['analyses'])]}
        assert import3['evaluations'] == 0 and len(again) == 1 and again[0]['payload']['state'] == 'reviewing'
        assert len(overview['analyses']) == analyses_before

        replay_body = {'api_id': API, 'actor': actor, 'config': overview['rules'], 'rules_revision': overview['rules_revision'],
                       'normal_starts': [utc(groups[0] - 6 * SPACING + index * SPACING) for index in range(3)],
                       'observed_start': utc(groups[3])}
        missing = [call(analyst, 'POST', '/api/analyzers/replay', replay_body) for _ in range(2)]
        exceptions['replay_without_baseline'] = {'ids': [row['id'] for row in missing],
                                                 **{key: missing[0]['result'].get(key) for key in ('status', 'alert', 'reason')}}
        assert missing[0]['result']['status'] == 'insufficient_baseline' and missing[0]['result']['alert'] is None

        print('6/9 LLM detail analysis via the operations API', flush=True)
        explain = f'/api/results/{suspicious["id"]}/explain'
        exceptions['explain_by_viewer_status'] = viewer.post(explain).status_code
        assert exceptions['explain_by_viewer_status'] == 403
        exceptions['explain_skipped_for_no_baseline'] = call(analyst, 'POST', f'/api/results/{missing[0]["id"]}/explain')
        assert exceptions['explain_skipped_for_no_baseline']['status'] == 'skipped'
        if port_open(11434):
            exceptions['model_unavailable'] = 'not run: something already listens on 11434'
        else:
            exceptions['model_unavailable'] = call(analyst, 'POST', explain)
            assert exceptions['model_unavailable']['status'] == 'unavailable'
            executable = Path(os.environ['LOCALAPPDATA']) / 'Programs/Ollama/ollama.exe'
            if executable.is_file():
                with (OUT.parent / 'ollama.log').open('w', encoding='utf-8') as model_log:
                    ollama = subprocess.Popen([str(executable), 'serve'], env=dict(os.environ, OLLAMA_HOST='127.0.0.1:11434'),
                                              stdout=model_log, stderr=subprocess.STDOUT,
                                              creationflags=subprocess.CREATE_NO_WINDOW)
                for _ in range(100):
                    if port_open(11434):
                        break
                    time.sleep(.1)
        llm = call(analyst, 'POST', explain)
        result['llm_explanation'] = llm
        overview = call(admin, 'GET', '/api/operations')
        assert next(row for row in mine(overview))['payload']['result'] == suspicious['payload']['result'], 'explain changed result'

        print('7/9 Approval, permissions and duplicate scan', flush=True)
        before_scan = len(receipts())
        unapproved_body = call(admin, 'POST', '/api/scans/preview', {'config': target})
        exceptions['scan_without_approval_status'] = admin.post('/api/scans/run', json={'plan_id': unapproved_body['plan_id'], 'approved': False}).status_code
        exceptions['scan_preview_by_viewer_status'] = viewer.post('/api/scans/preview', json={'config': target}).status_code
        exceptions['scan_run_by_analyst_status'] = analyst.post('/api/scans/run', json={'plan_id': unapproved_body['plan_id'], 'approved': True}).status_code
        assert (exceptions['scan_without_approval_status'], exceptions['scan_preview_by_viewer_status'],
                exceptions['scan_run_by_analyst_status']) == (400, 403, 403)
        assert len(receipts()) == before_scan
        scan = call(admin, 'POST', '/api/scans/run', {'plan_id': unapproved_body['plan_id'], 'approved': True})
        sent_by_scan = len(receipts()) - before_scan
        assert scan['status'] == 'completed' and scan['result']['requests_sent'] == 10 == sent_by_scan
        exceptions['scan_reused_approval_status'] = admin.post('/api/scans/run', json={'plan_id': unapproved_body['plan_id'], 'approved': True}).status_code
        assert exceptions['scan_reused_approval_status'] == 409 and len(receipts()) - before_scan == 10
        findings = scan['result']['findings']
        gold = {row['case_id']: row for row in map(json.loads, (ROOT / 'docs/dataset/validation-2026-10-06/cases.jsonl').read_text(encoding='utf-8').splitlines())}
        cases = []
        for finding, case_id in zip(findings, ('Memos-011', 'Memos-009', 'Memos-007', 'Memos-008', 'Memos-009-no-policy'), strict=True):
            expected = '보류' if case_id not in gold else ('정상' if gold[case_id]['gold_label'] == 'NORMAL' else gold[case_id]['gold_label'])
            cases.append({'case_id': case_id, 'path': finding['path'], 'expected': expected, 'actual': finding['verdict'],
                          'reason': finding.get('reason')})
            assert finding['verdict'] == expected
        result['scan'] = {'id': scan['id'], 'requests_sent': sent_by_scan, 'cases': cases}
        exceptions['state_change_by_viewer_status'] = viewer.post(f'/api/results/{scan["id"]}/state', json={'state': 'resolved'}).status_code
        assert exceptions['state_change_by_viewer_status'] == 403
        call(analyst, 'POST', f'/api/results/{scan["id"]}/state', {'state': 'reviewing'})
        overview = call(admin, 'GET', '/api/operations')
        assert next(row for row in overview['scans'] if row['id'] == scan['id'])['payload']['state'] == 'reviewing'
        audit = call(admin, 'GET', '/api/audit')
        rows = audit if isinstance(audit, list) else audit.get('rows', audit.get('items', []))
        result['audit_actions'] = dict(Counter(f"{row.get('action')}:{row.get('outcome', row.get('result'))}" for row in rows))

        print('8/9 Screenshots of the operations pages', flush=True)
        from playwright.sync_api import sync_playwright, expect
        browser_errors = []
        before_view = len(receipts())
        shots = OUT / 'screens'
        shots.mkdir(exist_ok=True)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            context = browser.new_context(viewport={'width': 1600, 'height': 1000}, locale='ko-KR')
            assert context.request.post(base_url + '/api/login', data={'username': 'admin', 'password': accounts['ops']['admin']}).ok
            page = context.new_page()
            page.on('pageerror', lambda error: browser_errors.append(str(error)))
            for index, route in enumerate(('', 'inventory', 'traffic', 'analyzers', 'scan', 'audit'), 1):
                page.goto(base_url + '/' + route)
                page.wait_for_load_state('networkidle')
                expect(page.locator('#page')).not_to_be_empty()
                if route == 'scan':  # show per-case verdicts, collapsed by default
                    page.evaluate("document.querySelectorAll('#page details').forEach(d => d.open = true)")
                    expect(page.locator('#page')).to_contain_text('BOLA')
                    expect(page.locator('#page')).to_contain_text('보류')
                page.wait_for_timeout(500)
                page.screenshot(path=str(shots / f'{index}-{route or "dashboard"}.png'), full_page=True)
            browser.close()
        assert not browser_errors and len(receipts()) == before_view, 'page view sent target requests'
        result['browser'] = {'viewport': [1600, 1000], 'javascript_errors': browser_errors, 'additional_target_gets': 0}

        print('9/9 Secret check', flush=True)
        (OUT / 'gateway-metadata.jsonl').write_text(log_path.read_text(encoding='utf-8'), encoding='utf-8')
        secrets_list = [password, *accounts['ops'].values()]
        for account in accounts['memos'].values():
            secrets_list += [account['password'], account['cookie'],
                             *[part.strip().split('=', 1)[1] for part in account['cookie'].split(';') if '=' in part]]
        public = json.dumps(result, ensure_ascii=False) + log_path.read_text(encoding='utf-8')
        assert not any(value and value in public for value in secrets_list), 'credential in public evidence'
        result['gateway_requests_total'] = len(receipts())
        result['status'] = 'passed'
        print('All checks passed', flush=True)
    except Exception as error:
        result['status'] = 'failed'
        result['failure'] = f'{type(error).__name__}: {error}'[:500]
        raise
    finally:
        for client in clients:
            client.close()
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)
        if ollama is not None and ollama.poll() is None:
            ollama.terminate()
            try:
                ollama.wait(timeout=10)
            except subprocess.TimeoutExpired:
                ollama.kill()
        if state is not None:
            fixture.cleanup(state)
            state['status'] = 'stopped'
            fixture.write_json(fixture.CURRENT, state)
        if subprocess.run(['docker', 'inspect', pg_name], capture_output=True).returncode == 0:
            docker('rm', '-f', pg_name)
        result['cleanup'] = {'owned_test_resources_removed': True,
                             'original_containers_preserved': original_containers <= set(docker('ps', '-aq', '--no-trunc').splitlines())}
        save('validation.json', result)


if __name__ == '__main__':
    main()
