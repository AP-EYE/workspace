"""Opt-in real gateway -> automatic local LLM -> DB -> browser acceptance (#176).

Requires a fresh run_memos_target fixture and a local Ollama model. Uses that
fixture's dedicated *_test DB. Never inserts fake LLM results or rewrites request
timestamps. Keeps evidence and DB; stop the fixture separately afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import threading
import time
from datetime import datetime, timezone

import httpx
import uvicorn

from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.tests.run_memos_integration import FixtureClient
from ap_eye.tests.run_memos_target import active, credentials, database_dsn, folder, load_state


def wait_for(fn, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(.5)
    raise RuntimeError('stage2 acceptance deadline exceeded')


def run(args):
    state = load_state()
    if state['run_id'] != args.run_id or state['status'] != 'ready':
        raise ValueError('run-id must match a ready local Memos fixture')
    active(state)
    dsn = database_dsn(state)
    accounts = credentials(state)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    os.environ.update(AP_EYE_AUTO_INGEST='1', AP_EYE_GATEWAY_LOG=str(folder(state) / 'logs/access.log'),
                      AP_EYE_TRAFFIC_SOURCE='stage2-memos-e2e', AP_EYE_STAGE2_CONFIG=str(args.config.resolve()))
    with connect(dsn) as conn:
        auth.ensure_schema(conn)
        for role, password in accounts['ops'].items():
            if not conn.execute('SELECT 1 FROM users WHERE username=%s', (role,)).fetchone():
                auth.create_user(conn, role, password, role)
    app = create_app(dsn, test_source='Memos 0.9.0')
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=state['ops_port'], log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{state['ops_port']}"
    try:
        wait_for(lambda: server.started)
        with httpx.Client(base_url=base, timeout=15) as client:
            assert client.post('/api/login', json={'username': 'admin', 'password': accounts['ops']['admin']}).status_code == 200
            spec = (folder(state) / 'openapi.json').read_text(encoding='utf-8')
            assert client.post('/api/inputs/spec', json={'text': spec}).status_code == 200
            overview = client.get('/api/operations').json()
            # Five seconds is a test-only configured window, not a new product default.
            rules = {**overview['rules'], 'window_seconds': 5, 'rules': {
                'fixture_burst': {'enabled': True, 'alert': True,
                                  'all': [{'metric': 'requests', 'op': 'gte', 'value': 2}]}}}
            if rules != overview['rules']:
                assert client.post('/api/analyzers/rules/apply', json={
                    'config': rules, 'rules_revision': overview['rules_revision']}).status_code == 200
            if 5 - time.time() % 5 < 1.5:
                time.sleep(5 - time.time() % 5 + .1)
            target = FixtureClient(state['gateway_port'])
            # The authentic cookie is used in memory; it never enters artifacts.
            from http.cookies import SimpleCookie
            cookie = SimpleCookie(accounts['memos']['alice']['cookie'])
            target.cookies = {key: entry.value for key, entry in cookie.items()}
            request_start = datetime.fromtimestamp(int(time.time()) // 5 * 5, timezone.utc).isoformat().replace('+00:00', 'Z')
            for _ in range(3):
                assert target.request('GET', '/api/memo/1')['data']['id'] == 1

            def candidate():
                value = client.get('/api/operations').json()
                return next((row for row in value['analyses'] if row['payload']['result'].get('alert') is True
                             and '/memo/' in row['payload']['result'].get('api_id', '')
                             and row['payload'].get('start') == request_start), None)
            row = wait_for(candidate)
            key = row['id']
            endpoint = f'/api/results/{key}/stage2'
            job = client.get(endpoint).json()['current']
            assert job and job['state'] in ('pending', 'running', 'completed')
            (output / 'pending.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')

            from playwright.sync_api import sync_playwright, expect
            browser_errors = []
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda error: browser_errors.append(str(error)))
                page.goto(base + '/login')
                page.locator('[name=username]').fill('admin')
                page.locator('[name=password]').fill(accounts['ops']['admin'])
                page.locator('button[type=submit]').click()
                page.wait_for_url(base + '/')
                page.goto(base + '/traffic')
                section = page.locator(f'[data-stage2-section="{key}"]')
                initial_status = section.locator('.stage2-status').inner_text()
                page.screenshot(path=str(output / 'progress.png'), full_page=True)
                expect(section).to_contain_text('분석 완료', timeout=660000)
                job = client.get(endpoint).json()['current']
                assert job['model_calls'] == 1 and job['result']['status'] == 'ok'
                assert job['result']['analysis']['decision'] == '보류'
                assert job['result']['model'] == json.loads(args.config.read_text(encoding='utf-8'))['model']
                (output / 'result.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
                with connect(dsn) as conn:
                    stored = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='stage2_job'", (job['id'],)).fetchone()['payload']
                    assert stored['result'] == job['result']
                expect(section).to_contain_text('보류')
                expect(section).to_contain_text('분석 완료')
                expect(section).to_contain_text('qwen3:8b')
                section.locator('details').evaluate('(e) => e.open = true')
                page.screenshot(path=str(output / 'desktop.png'), full_page=True)
                page.reload()
                expect(page.locator(f'[data-stage2-section="{key}"]')).to_contain_text('분석 완료')
                page.set_viewport_size({'width': 390, 'height': 844})
                page.screenshot(path=str(output / 'mobile.png'), full_page=True)
                assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
                assert not browser_errors, browser_errors
                browser.close()
            again = client.get(endpoint).json()['current']
            assert again['id'] == job['id'] and again['model_calls'] == 1
            result = {'run_id': args.run_id, 'environment': 'test', 'analysis_id': key, 'job_id': job['id'],
                      'request_window_start': request_start, 'real_http_requests': 3, 'actual_model_calls_for_candidate': 1,
                      'decision': job['result']['analysis']['decision'], 'model': job['result']['model'],
                      'model_version': job['result']['model_version'], 'elapsed_seconds': job['elapsed_seconds'],
                      'initial_ui_status': initial_status, 'completed_without_reload': True, 'db_persistence': True, 'browser_reload_persistence': True, 'mobile_layout': True,
                      'browser_errors': browser_errors, 'policy_supplied': False,
                      'scope': 'local Memos gateway integration, not detection accuracy'}
            (output / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            return result
    finally:
        server.should_exit = True
        thread.join(15)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args), ensure_ascii=False))


if __name__ == '__main__':
    main()
