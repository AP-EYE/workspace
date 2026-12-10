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

HTML_NAME = '<img src=x onerror="window.mlInjected=true">'


def ml_models_acceptance(base, context, page, expect, output, errors, role_checks):
    """Admin named-model flow against the real server + *_test DB (synthetic local fixtures only)."""
    from ap_eye.tests.test_ops_ml_models import make_request_bundle
    api_id = 'GET /api/records/{recordId}'  # the fixture inventory API served by this run
    iforest, hbos = make_request_bundle('iforest', api_id), make_request_bundle('hbos', api_id)
    api = base + '/api/analyzers/ml-models'
    console = []
    page.on('console', lambda message: console.append(message.text) if message.type == 'error'
            and 'Failed to load resource' not in message.text else None)
    page.set_viewport_size({'width': 1280, 'height': 1000})

    def upload(name, data, filename='m.skops', detector=None):
        page.locator('#ml-models-file').set_input_files(
            {'name': filename, 'mimeType': 'application/octet-stream', 'buffer': data})
        page.locator('#ml-models-name').fill(name)
        if detector:
            page.locator('#ml-models-detector').select_option(detector)
        page.locator('#ml-models-submit').click()

    def rows():
        return page.locator('[data-ml-model-row]')

    page.goto(base + '/analyzers')
    expect(page.locator('.backup-shortcut a[href="/analyzers/ml-models"]')).to_be_visible()
    page.goto(base + '/analyzers/backups')  # existing backup UI still renders
    expect(page.locator('#ops-create-backup')).to_be_visible()
    page.goto(base + '/analyzers/ml-models')
    expect(page.locator('#ml-models-empty')).to_be_visible()
    expect(page.locator('#ml-models-current')).to_contain_text('활성 모델 없음')
    expect(page.locator('#ml-models-default')).to_be_hidden()
    expect(page.locator('[data-nav="/analyzers"]')).to_have_class('active')

    # rejected files: oversized (client-side) and corrupt (server-side); nothing stored
    upload('too big', b'x' * 6_000_001)
    expect(page.locator('#ml-models-status')).to_contain_text('6MB 이하')
    upload('corrupt', b'garbage bytes', detector='iforest')
    expect(page.locator('#ml-models-status')).to_contain_text('모델 파일을 사용할 수 없습니다')
    expect(rows()).to_have_count(0)

    # two models with the same HTML-shaped name; upload never auto-activates
    upload(HTML_NAME, iforest, detector='iforest')
    expect(rows()).to_have_count(1)
    expect(page.locator('#ml-models-status')).to_contain_text('아직 활성화되지 않았어요')
    page.locator('#ml-models-file').set_input_files(
        {'name': '<svg onload=window.mlInjected=true>.skops', 'mimeType': 'application/octet-stream', 'buffer': hbos})
    page.locator('#ml-models-name').fill(HTML_NAME)
    page.locator('#ml-models-detector').select_option('hbos')
    page.locator('#ml-models-submit').click()
    expect(rows()).to_have_count(2)
    expect(page.locator('.ml-model-name').first).to_have_text(HTML_NAME)
    expect(page.locator('.ml-model-name').nth(1)).to_have_text(HTML_NAME)
    assert page.locator('#page img, #page svg[onload]').count() == 0
    assert page.evaluate('window.mlInjected === undefined')
    expect(page.locator('.ml-model-active')).to_have_count(0)
    assert context.request.get(api).json()['active_model_id'] is None
    page.screenshot(path=str(output / 'ml-models-uploaded.png'), full_page=True)

    # activate: cancel changes nothing, confirm activates, reload keeps the badge
    ids = [row.get_attribute('data-ml-model-row') for row in rows().all()]
    first = page.locator(f'[data-ml-model-row="{ids[0]}"]')
    first.locator('[data-ml-activate]').click()
    expect(page.locator('#ml-models-confirm')).to_be_visible()
    expect(page.locator('#ml-models-confirm-body')).to_contain_text('다음 평가부터')
    page.locator('#ml-models-confirm-cancel').click()
    assert context.request.get(api).json()['active_model_id'] is None
    first.locator('[data-ml-activate]').click()
    page.locator('#ml-models-confirm-ok').click()
    expect(page.locator('#ml-models-status')).to_contain_text('활성화했어요')
    expect(page.locator('.ml-model-active')).to_have_count(1)
    expect(first.locator('.ml-model-active')).to_be_visible()
    expect(first.locator('[data-ml-delete]')).to_be_disabled()
    page.reload()
    expect(page.locator(f'[data-ml-model-row="{ids[0]}"] .ml-model-active')).to_be_visible()

    # a newly evaluated import records the uploaded model's provenance and shows it escaped
    # /2 serving scores only after a valid rule clear and needs measured request evidence (gateway evidence.js shape:
    # counts only, no bodies). Twenty reads of one object in one 5-minute window: the rules stay clear, so ML runs for real.
    def evidence_line(index):
        return json.dumps({'time': f'2026-10-02T00:{index * 10 // 60:02d}:{index * 10 % 60:02d}Z', 'method': 'GET', 'path': '/api/records/7', 'status': 200,
                           'duration_ms': 12, 'request': {'headers': {'authorization': 'source-fingerprint'}, 'body': {'bytes': 0, 'logged': 'derived'}},
                           'response': {'body': {'bytes': 64, 'logged': 'derived'}},
                           'evidence': {'schema': 'ap-eye.request-evidence/1', 'request': {'query_params': 0}, 'response': {'objects': 1},
                                        'owners': {'status': 'not_configured', 'ids': []}, 'login': None}})
    evidence_log = chr(10).join(evidence_line(index) for index in range(20))
    imported = context.request.post(base + '/api/inputs/gateway', data=real_gateway_body(evidence_log))
    assert imported.ok, imported.text()
    page.goto(base + '/traffic')
    expect(page.locator('#analysis-results')).to_contain_text('업로드 모델')
    expect(page.locator('#analysis-results')).to_contain_text('<img src=x')
    assert page.locator('#analysis-results img').count() == 0
    assert page.evaluate('window.mlInjected === undefined')
    page.screenshot(path=str(output / 'ml-models-signal.png'), full_page=True)

    # stale revision: another admin session changes the pointer; the old view's action gets a 409 and refreshes
    page.goto(base + '/analyzers/ml-models')
    expect(rows()).to_have_count(2)
    current = context.request.get(api).json()
    assert context.request.post(f'{api}/default', data={'active_revision': current['active_revision']}).ok
    page.locator(f'[data-ml-model-row="{ids[1]}"] [data-ml-activate]').click()
    page.locator('#ml-models-confirm-ok').click()
    expect(page.locator('#ml-models-status')).to_contain_text('활성 모델이 바뀌었습니다')
    expect(page.locator('.ml-model-active')).to_have_count(0)  # list refreshed from the server

    # switch between named models, back to default, then delete an inactive model
    page.locator(f'[data-ml-model-row="{ids[1]}"] [data-ml-activate]').click()
    page.locator('#ml-models-confirm-ok').click()
    expect(page.locator(f'[data-ml-model-row="{ids[1]}"] .ml-model-active')).to_be_visible()
    page.locator(f'[data-ml-model-row="{ids[0]}"] [data-ml-activate]').click()
    page.locator('#ml-models-confirm-ok').click()
    expect(page.locator(f'[data-ml-model-row="{ids[0]}"] .ml-model-active')).to_be_visible()
    expect(page.locator('#ml-models-default')).to_be_visible()
    page.locator('#ml-models-default').click()
    page.locator('#ml-models-confirm-ok').click()
    expect(page.locator('#ml-models-current')).to_contain_text('활성 모델 없음')
    expect(page.locator('.ml-model-active')).to_have_count(0)
    page.locator(f'[data-ml-model-row="{ids[1]}"] [data-ml-delete]').click()
    expect(page.locator('#ml-models-confirm-title')).to_contain_text('삭제')
    page.locator('#ml-models-confirm-ok').click()
    expect(rows()).to_have_count(1)
    assert [m['id'] for m in context.request.get(api).json()['models']] == [ids[0]]
    page.screenshot(path=str(output / 'ml-models-final.png'), full_page=True)

    # an active model's delete is refused by the server as well
    revision = context.request.get(api).json()['active_revision']
    assert context.request.post(f'{api}/{ids[0]}/activate', data={'active_revision': revision}).ok
    assert context.request.delete(f'{api}/{ids[0]}').status == 409
    assert context.request.post(f'{api}/default', data={'active_revision': context.request.get(api).json()['active_revision']}).ok
    assert not console, console
    errors.extend(role_checks)


def ml_models_denied(base, session_page, role_context):
    """analyst/viewer: direct URL shows a notice and never calls the management API."""
    calls = []
    session_page.on('request', lambda request: calls.append(request.url) if '/api/analyzers/ml-models' in request.url else None)
    session_page.goto(base + '/analyzers/ml-models')
    session_page.wait_for_selector('#page')
    assert '관리자만' in session_page.locator('#page').inner_text()
    assert not [url for url in calls if url.split('?')[0].endswith('/ml-models')], calls
    assert role_context.request.get(base + '/api/analyzers/ml-models').status == 403
    assert role_context.request.post(base + '/api/analyzers/ml-models/default', data={'active_revision': None}).status == 403
    session_page.goto(base + '/analyzers')
    assert session_page.locator('a[href="/analyzers/ml-models"]').count() == 0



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
                # A future empty observation is a hold, not a missing baseline.
                hold = {**replay, 'observed_start': '2099-01-01T00:00:00Z'}
                held = context.request.post(base + '/api/analyzers/replay', data=hold)
                assert held.ok and held.json()['result']['status'] == 'insufficient_data'

                page.goto(base + '/traffic')
                expect(page.locator('#analysis-count')).to_have_text('평가 3건 · ML 이상 0건')
                page.locator('#analysis-results details').first.locator('summary').first.click()
                expect(page.locator('#analysis-results details').first).to_contain_text('many_objects')
                expect(page.locator('#analysis-results details').first).to_contain_text('여러 객체 조회')
                expect(page.locator('#analysis-results details').first).not_to_contain_text('"signals"')
                assert page.locator('#analysis-results details').first.locator('pre').count() == 0
                page.screenshot(path=str(args.output / 'traffic-rule-evidence.png'), full_page=True)
                assert page.locator('#ops-replay, [data-input-kind]').count() == 0
                page.locator('#analysis-outcome').select_option('hold')
                expect(page.locator('#analysis-count')).to_have_text('1건 표시 · 전체 3건 · ML 이상 0건')
                page.locator('#analysis-outcome').select_option('alert')
                expect(page.locator('#analysis-count')).to_have_text('2건 표시 · 전체 3건 · ML 이상 0건')
                page.locator('#analysis-results details').first.locator('summary').first.click()
                expect(page.locator('#analysis-results details').first).to_contain_text('서로 다른 객체')
                expect(page.locator('#analysis-results details').first).to_contain_text('10')
                state = page.locator('[data-result-state]').first
                state.select_option('reviewing')
                expect(page.locator('#analysis-results .save-status').first).to_have_text('저장됨')
                page.set_viewport_size({'width': 1280, 'height': 900})
                page.screenshot(path=str(args.output / 'traffic.png'), full_page=True)
                expect(page.get_by_role('heading', name='정상 기준 선택')).to_have_count(0)
                expect(page.locator('#ops-baseline')).to_have_count(0)
                imported = context.request.post(base + '/api/inputs/gateway', data=real_gateway_body(gateway_log()))
                assert imported.ok, imported.text()
                assert imported.json()['evaluations'] >= 1
                page.reload()
                expect(page.locator('#analysis-results')).to_contain_text('수집 반영 시 평가')
                expect(page.locator('#traffic-security')).to_contain_text('경로 탐색 시도')
                expect(page.locator('#traffic-security')).to_contain_text('취약점 확정이 아닙니다')
                page.screenshot(path=str(args.output / 'traffic-auto.png'), full_page=True)
                page.set_viewport_size({'width': 1920, 'height': 1080})

                page.goto(base + '/inventory')
                expect(page.locator('#inventory-list tbody tr[data-inventory-id]')).not_to_have_count(0)
                page.locator('#inventory-status').select_option('both')
                expect(page.locator('#inventory-list tbody tr[data-inventory-id]')).to_have_count(1)
                expect(page.locator('#inventory-list')).to_contain_text('객체 단건 조회')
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
                expect(page.locator('#inventory-list tbody tr[data-inventory-id]')).to_have_count(1)
                page.locator('#inventory-search').fill('')
                expect(page.locator('[data-inventory-review=shadow]')).to_contain_text('명세 미확인')
                expect(page.locator('[data-inventory-review=stale]')).to_contain_text('오래 관측되지 않음')
                assert not page.locator('.inventory-inputs').evaluate('(node) => node.open')
                page.locator('.inventory-inputs > summary').click()
                expect(page.locator('[data-input-kind=spec]')).to_be_visible()
                expect(page.locator('[data-input-count=apis]')).to_have_text('1개')
                expect(page.locator('[data-input-count=received]')).to_have_text('20줄')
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
                page.locator('.candidate-manual > summary').click()  # develop #169: manual form is in a closed <details>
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
                page.locator('details summary:visible').last.click()
                page.screenshot(path=str(args.output / 'scan.png'), full_page=True)
                page.reload()
                expect(page.locator('#ops-scan')).to_be_hidden()  # closed .candidate-manual after reload
                page.locator('.candidate-manual > summary').click()
                expect(page.locator('#ops-scan')).to_be_visible()
                assert len(calls) == 2

                page.goto(base + '/')
                expect(page.locator('#chart-summary')).to_contain_text('요청 20 ·')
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
                page.set_viewport_size({'width': 1920, 'height': 1080})
                ml_models_acceptance(base, context, page, expect, args.output, errors, [])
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
                    expect(role_page.locator('[data-input-count=received]')).to_have_text('20줄')
                    if username == 'view':
                        assert role_page.locator('[data-input-kind]').count() == 0
                    ml_models_denied(base, role_page, role_context)
                    role_page.goto(base + '/analyzers')
                    assert role_page.locator('#ops-replay').count() == 0
                    assert role_page.locator('#ops-save-rules').count() == 0
                    role_context.close()
                browser.close()
            assert not errors, errors
            print('Browser OK: admin/analyst/viewer, direct rule apply, API replay, result filter/state, inventory edit,')
            print('approved local GET x2/no refresh rerun, chart/range, KST clock, mobile 390px; no JS errors.')
            print('ML models: upload/list/activate(confirm+cancel)/switch/default/delete, stale revision, escaping, role denial.')
            print('Screenshots use the separate test DB and synthetic local fixtures:', args.output)
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            listener.close()
            target.shutdown()
            target.server_close()
            target_worker.join(timeout=5)
            fixture_client.close()
            case.doCleanups()


if __name__ == '__main__':
    main()
