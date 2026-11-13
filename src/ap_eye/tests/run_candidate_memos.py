"""Opt-in #147 browser acceptance on the owned run_memos_target fixture.

Start fixture first, then run from src/: python -m ap_eye.tests.run_candidate_memos
Uses a separate fixture DB; writes only sanitized evidence under .runtime.
"""
import json
import argparse
import os
import threading
import time
from datetime import datetime, timezone

import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect

from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.server import create_app
from ap_eye.tests.run_memos_target import (load_state, credentials, folder, database_dsn,
                                          scan_environment, FixtureClient)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval-ms', type=int, default=500)
    parser.add_argument('--cancel', action='store_true')
    args = parser.parse_args()
    state = load_state(); accounts = credentials(state); run = folder(state)
    config = json.loads((run / 'target.json').read_text())
    os.environ.update(scan_environment(accounts))
    os.environ['AP_EYE_TARGET_PROFILE'] = str(run / 'target.json')
    os.environ['AP_EYE_GATEWAY_LOG'] = str(run / 'logs/access.log')
    dsn = database_dsn(state)
    app = create_app(dsn, test_source='Memos 0.9.0')
    with connect(dsn) as conn:
        auth.ensure_schema(conn)
        if not conn.execute("SELECT 1 FROM users WHERE username='admin'").fetchone():
            auth.create_user(conn, 'admin', accounts['ops']['admin'], 'admin')
    # Existing fixture credentials only; this GET is observation setup, before approval measurement.
    bob = FixtureClient(state['gateway_port'])
    bob.cookies = dict(part.split('=', 1) for part in accounts['memos']['bob']['cookie'].split('; '))
    obj = config['apis'][1]['objects'][0]
    bob.request('GET', f"/api/memo/{obj['id']}")
    log = run / 'logs/access.log'
    deadline = time.monotonic() + 5
    while not log.exists() or not log.stat().st_size:
        assert time.monotonic() < deadline
        time.sleep(.1)
    client = TestClient(app, base_url='http://127.0.0.1')
    assert client.post('/api/login', json={'username':'admin', 'password':accounts['ops']['admin']}).status_code == 200
    assert client.post('/api/inputs/spec', json={'text':(run / 'openapi.json').read_text()}).status_code == 200
    assert client.post('/api/inputs/gateway-local', json={}).status_code == 200
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=state['ops_port'], log_level='warning'))
    worker = threading.Thread(target=server.run, daemon=True); worker.start()
    while not server.started:
        assert worker.is_alive(); time.sleep(.05)
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={'width':1440, 'height':1080})
            page.on('pageerror', lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{state['ops_port']}"
            page.goto(base + '/login')
            page.locator('[name=username]').fill('admin'); page.locator('[name=password]').fill(accounts['ops']['admin'])
            page.locator('[type=submit]').click(); page.wait_for_url(base + '/')
            page.goto(base + '/scan')
            form = page.locator('#candidate-form')
            expect(form.locator('[name=origin]')).to_have_value(config['base_url'])
            expect(form.locator('[name=ownerAccount]')).to_have_value('bob')
            expect(form.locator('[name=readerAccount]')).to_have_value('alice')
            assert form.locator('[name=accounts]').count() == 0
            page.screenshot(path=str(run / 'candidate-layout-desktop.png'), full_page=True)
            columns = page.locator('.candidate-section').evaluate_all('(nodes) => nodes.map(n => n.getBoundingClientRect().x)')
            assert columns[1] > columns[0] + 100
            page.set_viewport_size({'width':390, 'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            mobile_columns = page.locator('.candidate-section').evaluate_all('(nodes) => nodes.map(n => n.getBoundingClientRect().x)')
            assert abs(mobile_columns[0] - mobile_columns[1]) < 2
            page.screenshot(path=str(run / 'candidate-layout-mobile.png'), full_page=True)
            page.set_viewport_size({'width':1440, 'height':1080})
            form.locator('.candidate-advanced').first.locator('summary').click()
            form.locator('[name=interval]').fill(str(args.interval_ms))
            form.locator('.candidate-advanced').first.locator('summary').click()
            before = len(log.read_text().splitlines())
            form.locator('#candidate-discover').click()
            expect(page.locator('[data-candidate]')).to_have_count(2)
            row = page.locator('[data-candidate]').filter(has=page.locator('legend', has_text='GET /api/memo/{id}'))
            row.locator('[name=selected]').check(); row.locator('[name=object]').fill(str(obj['id']))
            row.locator('[name=visibility]').select_option('private')
            row.locator('[name=source]').fill('run_memos_target fixture: Bob PRIVATE memo creation')
            row.locator('[name=confirmed]').check()
            page.locator('#candidate-preview').click()
            expect(page.locator('#candidate-plan')).to_contain_text('plan_id')
            assert len(log.read_text().splitlines()) == before, 'request before approval'
            page.screenshot(path=str(run / 'candidate-preview.png'), full_page=True)
            history = page.locator('#ops-scan-results')
            history_count = history.locator('[data-scan-row]').count()
            page.evaluate('window.candidateNoReloadCheck = true')
            page.locator('#candidate-approve').check()
            with page.expect_response(lambda r: r.url.endswith('/api/scans/run') and r.request.method == 'POST') as started:
                page.locator('#candidate-run').click()
            assert started.value.status == 202
            assert started.value.json()['status'] == 'running'
            expect(history.locator('[data-scan-state=running]')).to_have_count(1, timeout=10000)
            expect(history.locator('[data-scan-state=running]')).to_be_in_viewport(timeout=500)
            running_id = history.locator('[data-scan-state=running]').get_attribute('data-scan-row')
            page.screenshot(path=str(run / 'candidate-running-list.png'), full_page=True)
            if args.cancel:
                deadline = time.monotonic() + 5
                while len(log.read_text().splitlines()) < before + 1:
                    assert time.monotonic() < deadline; time.sleep(.02)
                page.locator('#candidate-cancel').click()
            expected_requests = 1 if args.cancel else 2
            expected_status = 'cancelled' if args.cancel else 'completed'
            expect(page.locator('#candidate-status')).to_contain_text(f'GET {expected_requests}', timeout=15000)
            expect(history.locator(f'[data-scan-row="{running_id}"]')).to_have_attribute('data-scan-state', expected_status)
            expect(history.locator('[data-scan-row]')).to_have_count(min(history_count + 1, 50))
            assert page.evaluate('window.candidateNoReloadCheck === true')
            assert history.locator('[data-scan-state=starting]').count() == 0
            saved = history.locator(f'[data-scan-row="{running_id}"]')
            saved.locator('summary', has_text='근거 보기').first.click()
            expect(saved).to_contain_text('중단' if args.cancel else '정상')
            if not args.cancel: expect(saved).to_contain_text('403')
            expect(page.locator('#candidate-plan')).to_contain_text('candidate-discovery')
            page.screenshot(path=str(run / 'candidate-result.png'), full_page=True)
            deadline = time.monotonic() + 5
            while len(log.read_text().splitlines()) < before + expected_requests:
                assert time.monotonic() < deadline; time.sleep(.1)
            received = [json.loads(line) for line in log.read_text().splitlines()[before:]]
            assert len(received) == expected_requests and all(r['method'] == 'GET' for r in received)
            records = client.get('/api/operations').json()['scans']
            result = records[0]['payload']['result']
            if args.cancel:
                assert result['incomplete'] is True and result['reason'] == 'run_cancelled'
                assert result['requests_sent'] == 1
            else:
                assert result['findings'][0]['verdict'] == '정상'
                assert [e['status'] for e in result['findings'][0]['evidence']] == [200, 403]
            assert not errors, errors
            evidence = {'verified_at':datetime.now(timezone.utc).isoformat(), 'environment':'test',
                        'preapproval_requests':0, 'receiver_requests':len(received),
                        'receiver_records': [{k:r.get(k) for k in ('time','method','path','status')} for r in received],
                        'result':result, 'browser_errors':errors}
            evidence_file = run / ('candidate-cancel-evidence.json' if args.cancel else 'candidate-evidence.json')
            evidence_file.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'requests':len(received), 'status':expected_status,
                              'browser_errors':errors, 'evidence':str(evidence_file)}, ensure_ascii=False))
            browser.close()
    finally:
        server.should_exit = True; worker.join(10)


if __name__ == '__main__':
    main()
