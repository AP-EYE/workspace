"""Optional browser acceptance check. Uses and clears only the configured *_test DB.

Run from src/: python -m ap_eye.tests.run_ops_browser --output .runtime/ops-browser
Requires Playwright and an installed Chromium browser, separately from npm test.
All API and scan traffic in this script is a local synthetic fixture, not a detection benchmark.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from psycopg.conninfo import conninfo_to_dict
import uvicorn

from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN
from ap_eye.tests.test_ops import PASSWORD
from ap_eye.tests.test_ops_integration import OpsIntegrationTests, SPEC, gateway_log, real_gateway_body
from ap_eye.tests.test_configured_scan import configuration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('.runtime/ops-browser'))
    args = parser.parse_args()
    if not conninfo_to_dict(DSN).get('dbname', '').endswith('_test'):
        raise SystemExit('Browser checks require a separate database whose name ends with _test')
    from playwright.sync_api import sync_playwright, expect

    args.output.mkdir(parents=True, exist_ok=True)
    case = OpsIntegrationTests()
    case.setUp()
    fixture_client, replay = case.prepare()
    inventory_spec = json.loads(json.dumps(SPEC))
    operation = inventory_spec['paths']['/api/records/{recordId}']['get']
    operation['summary'] = '객체 단건 조회'
    operation['description'] = '<img src=x onerror="window.inventoryInjected=true">'
    assert fixture_client.post('/api/inputs/spec', json={'text': json.dumps(inventory_spec)}).status_code == 200
    calls = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            body = json.dumps({'data': {'id': 9, 'creatorId': '42', 'content': 'fixture-private-body'}}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
    target_worker = threading.Thread(target=target.serve_forever, daemon=True)
    target_worker.start()
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    errors = []
    with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': '', 'AP_EYE_TARGET_WRITER': 'fixture-owner',
                                'AP_EYE_TARGET_READER': 'fixture-reader'}):
        server = uvicorn.Server(uvicorn.Config(create_app(DSN), log_level='error'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline:
                    raise RuntimeError('Browser test server did not start')
                time.sleep(.05)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel='chrome', headless=True)

                def session(username):
                    context = browser.new_context(viewport={'width': 1920, 'height': 1080})
                    response = context.request.post(base + '/api/login', data={'username': username, 'password': PASSWORD})
                    assert response.ok, response.text()
                    page = context.new_page()
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    return context, page

                context, page = session('root')
                page.goto(base + '/analyzers')
                expect(page.locator('#ops-replay')).to_be_visible()
                expect(page.locator('#ops-replay [name=group], #ops-replay [name=normal], #ops-replay [name=observed]')).to_have_count(0)
                page.locator('#ops-save-rules').click()
                expect(page.locator('#ops-rule-apply-confirm')).to_be_visible()
                expect(page.locator('#ops-replay-status')).to_be_empty()
                page.locator('#ops-cancel-rule-apply').click()
                expect(page.locator('#ops-rule-apply-confirm')).to_be_hidden()
                page.locator('#ops-save-rules').click()
                page.locator('#ops-confirm-rule-apply').click()
                expect(page.locator('#ops-replay-status')).to_contain_text('감사 이력')
                saved_revision = context.request.get(base + '/api/operations').json()['rules_revision']
                expect(page.locator('#ops-rule-current-revision')).to_have_text(saved_revision)
                expect(page.locator('#ops-rule-history')).to_contain_text('root')
                page.screenshot(path=str(args.output / 'rules.png'), full_page=True)
                assert context.request.post(base + '/api/analyzers/replay', data=replay).ok
                hold = {**replay, 'normal_starts': replay['normal_starts'][:1]}
                assert context.request.post(base + '/api/analyzers/replay', data=hold).ok

                page.goto(base + '/traffic')
                expect(page.locator('#analysis-count')).to_have_text('3 / 3회')
                page.locator('#analysis-results details').first.locator('summary').click()
                expect(page.locator('#analysis-results details').first).to_contain_text('many_objects')
                expect(page.locator('#analysis-results details').first).to_contain_text('여러 객체 조회')
                expect(page.locator('#analysis-results details').first).not_to_contain_text('"signals"')
                assert page.locator('#analysis-results details').first.locator('pre').count() == 0
                page.screenshot(path=str(args.output / 'traffic-rule-evidence.png'), full_page=True)
                assert page.locator('#ops-replay, [data-input-kind]').count() == 0
                page.locator('#analysis-outcome').select_option('hold')
                expect(page.locator('#analysis-count')).to_have_text('2 / 3회')
                page.locator('#analysis-outcome').select_option('alert')
                page.locator('#analysis-results details').first.locator('summary').click()
                expect(page.locator('#analysis-results details').first).to_contain_text('서로 다른 객체 비율')
                expect(page.locator('#analysis-results details').first).to_contain_text('정상 기준')
                expect(page.locator('#analysis-results details').first).to_contain_text('%')
                state = page.locator('[data-result-state]').first
                state.select_option('reviewing')
                expect(page.locator('#analysis-results .save-status').first).to_have_text('저장됨')
                page.set_viewport_size({'width': 1280, 'height': 900})
                page.screenshot(path=str(args.output / 'traffic.png'), full_page=True)
                baseline = page.locator('#ops-baseline')
                expect(baseline).to_be_visible()
                baseline.locator('[name=group]').select_option(label=replay['api_id'] + ' · ' + replay['actor'] + ' · 60회')
                baseline.locator('[name=normal]').fill('\n'.join(replay['normal_starts']))
                baseline.locator('[name=complete_windows_confirmed]').check()
                baseline.locator('[type=submit]').click()
                expect(page.locator('#ops-baseline-status')).to_contain_text('정상 기준 8구간 저장')
                page.screenshot(path=str(args.output / 'traffic-baseline-saved.png'), full_page=True)
                imported = context.request.post(base + '/api/inputs/gateway', data=real_gateway_body(gateway_log()))
                assert imported.ok, imported.text()
                assert imported.json()['evaluations'] >= 1
                page.reload()
                expect(page.locator('#analysis-results')).to_contain_text('수집 반영 시 평가')
                page.screenshot(path=str(args.output / 'traffic-auto.png'), full_page=True)
                page.set_viewport_size({'width': 1920, 'height': 1080})

                page.goto(base + '/inventory')
                expect(page.locator('#inventory-list tbody tr')).not_to_have_count(0)
                page.locator('#inventory-status').select_option('both')
                expect(page.locator('#inventory-list tbody tr')).to_have_count(1)
                expect(page.locator('#inventory-list')).to_contain_text('객체 단건 조회')
                expect(page.locator('#inventory-list')).to_contain_text('<img src=x')
                assert page.locator('#inventory-list img').count() == 0
                page.locator('#inventory-list [data-mode=detail]').first.click()
                expect(page.locator('#inventory-dialog')).to_contain_text('<img src=x')
                assert page.locator('#inventory-dialog img').count() == 0
                assert page.evaluate('window.inventoryInjected === undefined')
                page.keyboard.press('Escape')
                page.locator('#inventory-list [data-mode=edit]').first.click()
                form = page.locator('.inventory-form').first
                form.locator('[name=owner]').fill('integration-test owner')
                form.locator('[type=submit]').click()
                expect(form.locator('.save-status')).to_have_text('저장됨')
                page.get_by_role('button', name='상세 창 닫기').click()
                operation['description'] = '명세와 트래픽을 대조하는 합성 테스트 API입니다.'
                assert context.request.post(base + '/api/inputs/spec', data={'text': json.dumps(inventory_spec)}).ok
                page.reload()
                expect(page.locator('#inventory-list')).to_contain_text('integration-test owner')
                page.locator('#inventory-search').fill('객체 단건')
                expect(page.locator('#inventory-list tbody tr')).to_have_count(1)
                page.locator('#inventory-search').fill('')
                expect(page.locator('[data-inventory-review=shadow]')).to_contain_text('Shadow 후보')
                expect(page.locator('[data-inventory-review=stale]')).to_contain_text('Zombie 후보')
                assert not page.locator('.inventory-inputs').evaluate('(node) => node.open')
                page.locator('.inventory-inputs > summary').click()
                expect(page.locator('[data-input-kind=spec]')).to_be_visible()
                expect(page.locator('[data-input-count=apis]')).to_have_text('1개')
                expect(page.locator('[data-input-count=received]')).to_have_text('60줄')
                expect(page.locator('[data-input-count=failed]')).to_have_text('0줄')
                upload = page.locator('[data-input-kind=gateway]')
                upload.locator('textarea').fill(gateway_log().splitlines()[0] + '\n{')
                upload.locator('[name=source_name]').fill('browser-input-status-fixture')
                upload.locator('[name=confirmed_real]').check()
                upload.locator('[type=submit]').click()
                expect(page.locator('[data-input-count=received]')).to_have_text('2줄')
                expect(page.locator('[data-input-count=parsed]')).to_have_text('1건')
                expect(page.locator('[data-input-count=failed]')).to_have_text('1줄')
                upload.locator('textarea').fill('{')
                upload.locator('[type=submit]').click()
                expect(upload.locator('.save-status')).to_contain_text('해석 가능한 요청')
                expect(page.locator('[data-input-count=received]')).to_have_text('2줄')
                expect(page.locator('[data-input-count=failed]')).to_have_text('1줄')
                page.reload()
                page.locator('.inventory-inputs > summary').click()
                expect(page.locator('[data-input-count=received]')).to_have_text('2줄')
                expect(page.locator('[data-input-count=failed]')).to_have_text('1줄')
                page.screenshot(path=str(args.output / 'input-status.png'), full_page=True)
                assert context.request.post(base + '/api/inputs/gateway', data=real_gateway_body(gateway_log())).ok
                page.locator('.inventory-inputs > summary').click()
                page.screenshot(path=str(args.output / 'inventory.png'), full_page=True)

                page.goto(base + '/scan')
                expect(page.locator('#ops-run-scan')).to_be_disabled()
                config = configuration(target.server_port)
                for account in config['accounts']:
                    account['auth']['env'] = 'AP_EYE_TARGET_' + account['name'].upper()
                page.locator('#ops-scan [name=config]').fill(json.dumps(config))
                page.locator('#ops-scan [type=submit]').click()
                expect(page.locator('#ops-scan-status')).to_contain_text('승인하세요')
                assert calls == []
                page.locator('#ops-approve').check()
                with page.expect_response(lambda response: response.url.endswith('/api/scans/run')) as response:
                    page.locator('#ops-run-scan').click()
                assert response.value.ok
                expect(page.locator('[data-result-state]')).to_have_count(1)
                assert len(calls) == 2
                page.locator('details summary').last.click()
                page.screenshot(path=str(args.output / 'scan.png'), full_page=True)
                page.reload()
                expect(page.locator('#ops-scan')).to_be_visible()
                assert len(calls) == 2

                page.goto(base + '/')
                expect(page.locator('#chart-summary')).to_contain_text('요청 60건')
                before = page.locator('#now').inner_text()
                page.wait_for_function('(old) => document.querySelector("#now").textContent !== old', arg=before)
                expect(page.locator('#page-title')).to_have_class('sr-only')
                assert page.locator('#page-title').bounding_box()['width'] == 1
                page.screenshot(path=str(args.output / 'dashboard.png'), full_page=True)
                page.locator('[data-chart-range="360"]').click()
                expect(page.locator('[data-chart-range="360"]')).to_have_attribute('aria-pressed', 'true')
                page.set_viewport_size({'width': 390, 'height': 844})
                for route in ['/', '/traffic', '/inventory', '/analyzers', '/scan']:
                    page.goto(base + route)
                    expect(page.locator('#page')).not_to_be_empty()
                    overflow = page.evaluate('''() => ({width: innerWidth, scroll: document.documentElement.scrollWidth, containers: ['html', 'body', '.topbar', '.topbar nav', '.page'].map(s => {const e=document.querySelector(s); const r=e.getBoundingClientRect();return [s, r.x,r.width,r.right,e.scrollWidth,getComputedStyle(e).overflowX]}),
                      offenders: [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && getComputedStyle(e).position !== 'fixed').slice(0, 20).map(e => [e.outerHTML.slice(0, 150), Math.round(e.getBoundingClientRect().right), e.scrollWidth]), wide: [...document.querySelectorAll('.page *')].filter(e => e.scrollWidth > e.clientWidth + 2).slice(0, 20).map(e => [e.tagName, e.className, e.clientWidth, e.scrollWidth, getComputedStyle(e).overflowX])})''')
                    assert overflow['scroll'] <= overflow['width'], (route, overflow)
                page.screenshot(path=str(args.output / 'mobile.png'), full_page=True)
                context.close()

                for username in ['ana', 'view']:
                    role_context, role_page = session(username)
                    role_page.goto(base + '/')
                    expect(role_page.locator('[data-role=admin]')).to_be_hidden()
                    assert role_context.request.get(base + '/api/audit').status == 403
                    role_page.goto(base + '/scan')
                    assert role_page.locator('#ops-scan').count() == 0
                    assert role_context.request.post(base + '/api/scans/preview', data={'config': config}).status == 403
                    role_page.goto(base + '/inventory')
                    role_page.locator('.inventory-inputs > summary').click()
                    expect(role_page.locator('[data-input-count=received]')).to_have_text('60줄')
                    if username == 'view':
                        assert role_page.locator('[data-input-kind]').count() == 0
                    role_page.goto(base + '/analyzers')
                    assert role_page.locator('#ops-replay').count() == 0
                    assert role_page.locator('#ops-save-rules').count() == 0
                    role_context.close()
                browser.close()
            assert not errors, errors
            print('Browser OK: admin/analyst/viewer, direct rule apply, API replay, result filter/state, inventory edit,')
            print('approved local GET x2/no refresh rerun, chart/range, KST clock, mobile 390px; no JS errors.')
            print('Screenshots use the separate test DB and synthetic local fixtures:', args.output)
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            listener.close()
            target.shutdown()
            target.server_close()
            target_worker.join(timeout=5)
            fixture_client.close()


if __name__ == '__main__':
    main()
