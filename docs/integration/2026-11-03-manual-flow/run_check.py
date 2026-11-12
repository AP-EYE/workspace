"""Disposable develop integration check. Uses real Memos/gateway test requests only.

Run with the workspace Python: python docs/integration/2026-11-03-manual-flow/run_check.py
Requires Docker images already present, Chrome/Playwright, and repository dependencies.
Does not download models, send external requests, commit, or publish results.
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
from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.model import analyze_anomaly, load_config
from ap_eye.tests import run_memos_target as fixture


def free_port():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        return listener.getsockname()[1]


def save(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def docker(*args):
    result = subprocess.run(['docker', *args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        raise RuntimeError('Docker operation failed: ' + args[0])
    return result.stdout.strip()


def request(client, method, path, body=None, expected=200):
    response = client.request(method, path, json=body) if body is not None else client.request(method, path)
    if response.status_code != expected:
        raise AssertionError(f'{method} {path}: HTTP {response.status_code}, expected {expected}')
    return response.json()


def wait_until(stamp):
    while time.time() < stamp:
        time.sleep(min(.05, stamp - time.time()))


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    runtime = SRC / '.runtime' / 'integration100'
    runtime.mkdir(parents=True, exist_ok=True)
    original_containers = set(docker('ps', '-aq', '--no-trunc').splitlines())
    run_id = secrets.token_hex(5)
    pg_name = 'apeye-100-pg-' + run_id
    label = 'ap-eye.integration100'
    state = None
    server = thread = ollama = None
    clients = []
    result = {'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'tested_at': utc(time.time()), 'source_kind': 'local Memos test requests recorded by the real gateway',
              'automatic_analysis_issue97': 'excluded', 'status': 'in_progress'}
    try:
        password = secrets.token_urlsafe(24)
        docker('run', '-d', '--pull=never', '--name', pg_name, '--label', label + '=' + run_id,
               '--memory', '512m', '--tmpfs', '/var/lib/postgresql/data:rw,size=256m',
               '-p', '127.0.0.1::5432', '-e', 'POSTGRES_USER=review',
               '-e', 'POSTGRES_DB=ap_eye_integration100_test', '-e', 'POSTGRES_PASSWORD=' + password,
               'postgres:17-alpine')
        for attempt in range(60):
            check = subprocess.run(['docker', 'exec', pg_name, 'pg_isready', '-U', 'review'], capture_output=True)
            if check.returncode == 0:
                break
            time.sleep(.2)
        else:
            raise RuntimeError('Test PostgreSQL did not become ready')
        pg_port = docker('port', pg_name, '5432/tcp').rsplit(':', 1)[1]
        dsn = f'postgresql://review:{password}@127.0.0.1:{pg_port}/ap_eye_integration100_test'
        environment = dict(os.environ, AP_EYE_TEST_DATABASE_URL=dsn)
        if '--reuse-regression' not in sys.argv:
            print('Running develop regression suite with the disposable DB', flush=True)
            with (OUT / 'regression.txt').open('w', encoding='utf-8') as log:
                tests = subprocess.run(['cmd.exe', '/d', '/c', 'npm', 'test'], cwd=SRC / 'platform_demo',
                                       env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=240)
            result['regression_exit'] = tests.returncode
            if tests.returncode:
                raise RuntimeError('Develop regression suite failed; see regression.txt')
        else:
            previous = json.loads((OUT / 'validation.json').read_text(encoding='utf-8'))
            assert previous['source_commit'] == result['source_commit'], 'Regression source commit changed'
            assert (OUT / 'regression.txt').is_file(), 'Previous regression output is absent'
            result['regression_reused_same_source_commit'] = True

        print('Starting independent Memos and metadata gateway', flush=True)
        ports = [free_port() for _ in range(3)]
        assert len(set(ports)) == 3
        fixture.start(SimpleNamespace(app_port=ports[0], gateway_port=ports[1], ops_port=ports[2]))
        state = fixture.load_state()
        accounts = fixture.credentials(state)
        run = fixture.folder(state)
        log_path = run / 'logs/access.log'
        target = json.loads((run / 'target.json').read_text(encoding='utf-8'))
        os.environ.update(fixture.scan_environment(accounts))
        os.environ['AP_EYE_GATEWAY_LOG'] = str(log_path)
        os.environ['AP_EYE_TRAFFIC_SOURCE'] = 'Memos integration100 test'
        app = create_app(dsn, test_source='Memos integration100 test')
        with connect(dsn) as conn:
            auth.ensure_schema(conn)
            conn.execute('TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records')
            for role in ('admin', 'analyst', 'viewer'):
                auth.create_user(conn, role, accounts['ops'][role], role)
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=ports[2], log_level='error'))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for attempt in range(100):
            if server.started:
                break
            time.sleep(.05)
        else:
            raise RuntimeError('Operations server did not start')
        base_url = f'http://127.0.0.1:{ports[2]}'
        sessions = {}
        for role in ('admin', 'analyst', 'viewer'):
            client = httpx.Client(base_url=base_url, timeout=90, trust_env=False)
            clients.append(client)
            request(client, 'POST', '/api/login', {'username': role, 'password': accounts['ops'][role]})
            sessions[role] = client
        admin, analyst, viewer = (sessions[role] for role in ('admin', 'analyst', 'viewer'))
        no_input = request(admin, 'GET', '/api/operations')
        assert no_input['input']['traffic'] is None
        request(admin, 'POST', '/api/analyzers/replay', {
            'api_id': 'GET /api/memo/{id}', 'actor': 'unselected', 'normal_starts': [utc(time.time()-60)],
            'observed_start': utc(time.time()), 'config': no_input['rules']}, expected=409)
        result['no_traffic'] = '409; no analysis result manufactured'
        spec = request(admin, 'POST', '/api/inputs/spec', {'text': (run / 'openapi.json').read_text(encoding='utf-8')})
        result['spec_import'] = spec

        def receipts():
            return [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines() if line.strip()]

        def traffic(memo_id):
            connection = http.client.HTTPConnection('127.0.0.1', ports[1], timeout=5)
            try:
                connection.request('GET', f'/api/memo/{memo_id}', headers={'Cookie': accounts['memos']['alice']['cookie']})
                response = connection.getresponse()
                response.read()
                return response.status
            finally:
                connection.close()

        print('Recording actual timed baseline and observed requests; no timestamp rewriting', flush=True)
        width = 2
        spacing = 8
        start = (math.floor(time.time() / spacing) + 1) * spacing
        statuses = []
        for window in range(3):
            wait_until(start + window * spacing + .1)
            for _ in range(8):
                statuses.append(traffic(4))
                time.sleep(.025)
            assert time.time() < start + window * spacing + width, 'Baseline window overran'
        observed_start = start + 3 * spacing
        wait_until(observed_start + .1)
        for index in range(20):
            statuses.append(traffic(1 + index % 6))
        assert time.time() < observed_start + width, 'Observed window overran'
        wait_until(observed_start + width + .1)
        # Select periods from the gateway's recorded clock, not the host's clock.
        # Docker/host timestamp differences must not be "fixed" by rewriting events.
        memo_rows = [row for row in receipts() if row['method'] == 'GET' and row['path'].startswith('/api/memo/')]
        assert len(memo_rows) == 44
        (OUT / 'gateway-metadata.jsonl').write_text(log_path.read_text(encoding='utf-8'), encoding='utf-8')
        recorded_starts, recorded_spans = [], []
        for begin, end in ((0,8), (8,16), (16,24), (24,44)):
            stamps = [datetime.fromisoformat(row['time']).timestamp() for row in memo_rows[begin:end]]
            origin = min(stamps)
            recorded_starts.append(origin)
            recorded_spans.append(max(stamps) - origin)
        width = max(2, int(max(recorded_spans)) + 1)
        assert all(a + width <= b for a,b in zip(recorded_starts, recorded_starts[1:]))
        observed_start = recorded_starts[-1]
        imported = request(admin, 'POST', '/api/inputs/gateway-local', {})
        overview = request(admin, 'GET', '/api/operations')
        group = next(row for row in overview['groups'] if row['api_id'] == 'GET /api/memo/{id}' and row['requests'] == 44)
        config = json.loads(json.dumps(overview['rules']))
        config.update(window_seconds=width, min_normal_windows=3)
        replay_body = {'api_id': group['api_id'], 'actor': group['actor'], 'config': config,
                       'rules_revision': overview['rules_revision'],
                       'normal_starts': [utc(stamp) for stamp in recorded_starts[:3]],
                       'observed_start': utc(observed_start)}
        replay = request(analyst, 'POST', '/api/analyzers/replay', replay_body)
        save('replay-input.json', replay_body)
        save('replay-response.json', replay)
        (OUT / 'gateway-metadata.jsonl').write_text(log_path.read_text(encoding='utf-8'), encoding='utf-8')
        assert replay['result']['status'] == 'ok' and replay['result']['alert'] is True
        missing = request(analyst, 'POST', '/api/analyzers/replay', {
            **replay_body, 'normal_starts': [utc(recorded_starts[0] - 20 + index * width) for index in range(3)]})
        assert missing['result']['status'] == 'insufficient_baseline' and missing['result']['alert'] is None
        result['traffic'] = {'generated_gets': len(statuses), 'statuses': dict(Counter(statuses)),
                             'import': imported, 'normal_starts': replay_body['normal_starts'],
                             'observed_start': replay_body['observed_start'], 'window_seconds': width,
                             'min_normal_windows': 3, 'actor_api_requests': group['requests'],
                             'test_configuration_only': True}
        result['manual_replay'] = replay
        result['missing_baseline'] = missing

        model_config = load_config()
        model_config['timeout_seconds'] = 1
        model_config['endpoint'] = f'http://127.0.0.1:{free_port()}'
        result['model_unavailable'] = analyze_anomaly(replay['result'], config=model_config)
        assert result['model_unavailable']['status'] == 'unavailable'
        result['missing_baseline_model'] = analyze_anomaly(missing['result'], config=model_config)
        assert result['missing_baseline_model']['status'] == 'skipped'
        executable = Path(os.environ['LOCALAPPDATA']) / 'Programs/Ollama/ollama.exe'
        if executable.is_file():
            model_port = free_port()
            model_env = dict(os.environ, OLLAMA_HOST=f'127.0.0.1:{model_port}')
            with (runtime / 'ollama.log').open('w', encoding='utf-8') as model_log:
                ollama = subprocess.Popen([str(executable), 'serve'], env=model_env, stdout=model_log,
                                         stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            for attempt in range(100):
                try:
                    with httpx.Client(trust_env=False, timeout=2) as probe:
                        tags = probe.get(f'http://127.0.0.1:{model_port}/api/tags').json()
                    break
                except Exception:
                    time.sleep(.1)
            else:
                raise RuntimeError('Owned Ollama did not start')
            installed = [row['name'] for row in tags.get('models', [])]
            result['installed_models'] = installed
            model_config = load_config()
            model_config['endpoint'] = f'http://127.0.0.1:{model_port}'
            print('Checking the configured default model without downloading weights', flush=True)
            result['default_model'] = analyze_anomaly(replay['result'], config=model_config)
            if model_config['model'] not in installed and 'qwen3.5:4b-q4_K_M' in installed:
                alternate = {**model_config, 'model': 'qwen3.5:4b-q4_K_M',
                             'max_output_tokens': 1200, 'timeout_seconds': 90}
                print('Checking already-installed Qwen with an explicit test configuration', flush=True)
                result['alternate_model_configuration'] = {key: alternate[key] for key in ('model','max_output_tokens','timeout_seconds')}
                result['alternate_model'] = analyze_anomaly(replay['result'], config=alternate)
        else:
            result['default_model'] = {'status': 'not_prepared', 'reason': 'Ollama executable absent'}

        print('Checking approval, permissions, target receipts and persisted findings', flush=True)
        before = len(receipts())
        request(admin, 'POST', '/api/scans/run', {'plan_id': 'unapproved', 'approved': False}, expected=400)
        request(viewer, 'POST', '/api/scans/preview', {'config': target}, expected=403)
        preview = request(admin, 'POST', '/api/scans/preview', {'config': target})
        assert preview['requests'] == 10 and len(receipts()) == before
        request(admin, 'POST', '/api/scans/run', {'plan_id': preview['plan_id'], 'approved': False}, expected=400)
        assert len(receipts()) == before
        scan = request(admin, 'POST', '/api/scans/run', {'plan_id': preview['plan_id'], 'approved': True})
        assert scan['status'] == 'completed' and scan['result']['requests_sent'] == 10
        after_scan = len(receipts())
        assert after_scan - before == 10
        request(admin, 'POST', '/api/scans/run', {'plan_id': preview['plan_id'], 'approved': True}, expected=409)
        assert len(receipts()) == after_scan
        findings = scan['result']['findings']
        # Gold is read only after scanning; never put into model input.
        gold = {row['case_id']: row for row in map(json.loads, (ROOT / 'docs/dataset/validation-2026-10-06/cases.jsonl').read_text(encoding='utf-8').splitlines())}
        comparisons = []
        for finding, case_id in zip(findings[:4], ('Memos-011','Memos-009','Memos-007','Memos-008'), strict=True):
            expected = '정상' if gold[case_id]['gold_label'] == 'NORMAL' else gold[case_id]['gold_label']
            assert finding['verdict'] == expected and finding['path'] == gold[case_id]['path']
            comparisons.append({'case_id':case_id,'expected':expected,'actual':finding['verdict']})
        assert findings[4]['verdict'] == '보류'
        request(viewer, 'POST', f'/api/results/{scan["id"]}/state', {'state':'resolved'}, expected=403)
        request(analyst, 'POST', f'/api/results/{scan["id"]}/state', {'state':'reviewing'})
        persisted = request(admin, 'GET', '/api/operations')
        saved_scan = next(row for row in persisted['scans'] if row['id'] == scan['id'])
        assert saved_scan['payload']['state'] == 'reviewing'
        assert len(receipts()) == after_scan
        result['approved_scan'] = scan
        result['gold_comparisons'] = comparisons
        result['boundary_controls'] = {'unapproved_status':400,'viewer_preview_status':403,'reused_plan_status':409,
                                       'viewer_state_change_status':403,'denied_additional_gets':0,
                                       'approved_target_gets':10,'persisted_state':'reviewing'}

        print('Rendering actual operations pages at 1920x1080', flush=True)
        from playwright.sync_api import sync_playwright, expect
        browser_errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel='chrome', headless=True)
            context = browser.new_context(viewport={'width':1920,'height':1080})
            login = context.request.post(base_url + '/api/login', data={'username':'admin','password':accounts['ops']['admin']})
            assert login.ok
            page = context.new_page()
            page.on('pageerror', lambda error: browser_errors.append(str(error)))
            for route in ('inventory','traffic','scan','analyzers'):
                page.goto(base_url + '/' + route)
                page.wait_for_load_state('networkidle')
                expect(page.locator('#page')).not_to_be_empty()
                if route == 'scan':
                    expect(page.locator('#page')).to_contain_text('BOLA')
                    expect(page.locator('#page')).to_contain_text('보류')
                page.screenshot(path=str(OUT / (route + '.png')), full_page=True)
            browser.close()
        assert not browser_errors
        assert len(receipts()) == after_scan, 'Viewing pages unexpectedly sent target requests'
        result['browser'] = {'pages':['inventory','traffic','scan','analyzers'],'viewport':[1920,1080],
                             'javascript_errors':browser_errors,'additional_target_gets':0}
        result['gateway_requests'] = len(receipts())
        result['gaps'] = ['issue97 automatic analysis/alert storage excluded',
                          'replay is API-only; operations UI has no replay input form',
                          'LLM is manually called with the same replay result; no operations model endpoint or AI explanation persistence/UI',
                          'scan approval is separate from replay/LLM; actor-to-test-account and object selection are manual',
                          'no automatic anomaly-to-Worker or model-based BOLA verdict',
                          f'{width}-second windows and three controlled normal periods are test settings, not production calibration or performance evidence']
        result['llm_explanation_success_verified'] = any(
            result.get(key, {}).get('status') == 'ok' for key in ('default_model', 'alternate_model'))
        if not result['llm_explanation_success_verified']:
            result['gaps'].append('No complete live-model explanation was obtained in this run; check model availability/output budget')
        secret_values = [password, *accounts['ops'].values()]
        for account in accounts['memos'].values():
            secret_values += [account['password'], account['cookie'], *[part.strip().split('=',1)[1] for part in account['cookie'].split(';') if '=' in part]]
        public = json.dumps(result, ensure_ascii=False) + log_path.read_text(encoding='utf-8')
        assert not any(secret and secret in public for secret in secret_values), 'Credential in public evidence'
        (OUT / 'gateway-metadata.jsonl').write_text(log_path.read_text(encoding='utf-8'), encoding='utf-8')
        result['status'] = 'manual_paths_verified_with_explicit_integration_gaps'
        print('Manual integration paths verified; automatic end-to-end completion not claimed', flush=True)
    except Exception as error:
        result['status'] = 'failed'
        result['failure_type'] = type(error).__name__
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
                ollama.wait(timeout=5)
        if state is not None:
            fixture.cleanup(state)
            state['status'] = 'stopped'
            fixture.write_json(fixture.CURRENT, state)
        found = subprocess.run(['docker','inspect',pg_name], capture_output=True,text=True)
        if found.returncode == 0:
            record = json.loads(found.stdout)[0]
            assert record['Config'].get('Labels',{}).get(label) == run_id
            docker('rm','-f',pg_name)
        current = set(docker('ps','-aq','--no-trunc').splitlines())
        result['cleanup'] = {'owned_test_resources_removed':True,'original_containers_preserved':original_containers <= current}
        save('validation.json', result)


if __name__ == '__main__':
    main()
