"""Exercise the rule backup page against the separate PostgreSQL test DB.

Run from src/: python -m ap_eye.tests.run_rule_backup_browser
No production account or rule is changed. Requires Chrome, Playwright, PostgreSQL.
"""
import json
import socket
import threading
import time
from copy import deepcopy
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright, expect

from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests.test_ops import OpsServerTests

if not database_up():
    raise RuntimeError('separate PostgreSQL test database is required')

case = OpsServerTests('test_pages_and_apis_need_login')
case.setUp()
client = case.login('root')
original_revision = client.get('/api/operations').json()['rules_revision']
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
sock.listen(128)
port = sock.getsockname()[1]
server = uvicorn.Server(uvicorn.Config(create_app(DSN), host='127.0.0.1', port=port, log_level='error'))
thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
thread.start()
try:
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    if not server.started:
        raise RuntimeError('test server failed to start')
    origin = f'http://127.0.0.1:{port}'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        context = browser.new_context(accept_downloads=True, viewport={'width': 1280, 'height': 900})
        context.add_cookies([{'name': 'ap_eye_session', 'value': client.cookies.get('ap_eye_session'), 'url': origin}])
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(origin + '/analyzers/backups')
        expect(page.locator('#page-title')).to_have_text('규칙 백업 관리')
        expect(page.locator('[data-nav="/analyzers"]')).to_have_class('active')
        expect(page.locator('[data-nav="/analyzers/backups"]')).to_have_count(0)
        expect(page.locator('#ops-create-backup')).to_have_text('백업 하기')
        expect(page.locator('#ops-open-restore')).to_have_text('백업 불러오기')
        expect(page.locator('#ops-backup-restore')).to_be_hidden()
        page.locator('#ops-create-backup').click()
        page.locator('#ops-open-restore').click()
        expect(page.locator('#ops-backup-restore')).to_be_visible()
        expect(page.locator('#ops-backup-restore')).to_contain_text('서버에 보관된 백업')
        expect(page.locator('#ops-backup-restore')).to_contain_text('파일 선택하기')
        expect(page.locator('#ops-backup-restore')).to_contain_text('끌어다 놓기')
        expect(page.locator('[data-backup-load]')).to_have_count(1)
        expect(page.locator('[data-backup-load]')).to_have_text('백업 불러오기')
        expect(page.locator('#ops-backup-status')).to_contain_text('서버에 저장')
        page.screenshot(path=str(Path(__file__).resolve().parents[2] / '.runtime/rule-backup-desktop.png'))
        with page.expect_download() as download_info:
            page.locator('.backup-row a[download]').click()
        expect(page.locator('.backup-row a[download]')).to_have_text('파일 다운로드')
        download = download_info.value
        assert download.suggested_filename.startswith('rules_') and download.suggested_filename.endswith('.json')
        config = json.loads(Path(download.path()).read_text(encoding='utf-8'))
        assert 'rules' in config and 'limits' in config
        page.locator('[data-backup-load]').click()
        expect(page).to_have_url(origin + '/analyzers/backups')
        expect(page.locator('#ops-backup-confirm')).to_be_visible()
        expect(page.locator('#ops-backup-confirm')).to_contain_text(download.suggested_filename)
        expect(page.locator('#ops-backup-confirm')).to_contain_text('현재 적용 중인 규칙은 바뀌지')
        page.screenshot(path=str(Path(__file__).resolve().parents[2] / '.runtime/rule-backup-warning.png'))
        page.locator('#ops-cancel-backup-load').click()
        expect(page.locator('#ops-backup-confirm')).to_be_hidden()
        page.locator('[data-backup-load]').click()
        page.locator('#ops-confirm-backup-load').click()
        expect(page).to_have_url(origin + '/analyzers')
        expect(page.locator('#ops-replay-status')).to_contain_text('검토용')
        expect(page.locator('#ops-loaded-backup')).to_contain_text(download.suggested_filename)
        expect(page.locator('#ops-loaded-backup')).to_contain_text('변경 없음')
        page.screenshot(path=str(Path(__file__).resolve().parents[2] / '.runtime/rule-backup-loaded.png'))
        expect(page.locator('#ops-save-rules')).to_be_enabled()
        assert client.get('/api/operations').json()['rules_revision'] is None
        expect(page.locator('.backup-shortcut a')).to_be_visible()
        assert page.locator('.backup-shortcut a').evaluate(
            '(el) => getComputedStyle(el).backgroundImage') != 'none'
        page.locator('.backup-shortcut a').click()
        expect(page).to_have_url(origin + '/analyzers/backups')
        page.locator('#ops-open-restore').click()
        page.locator('#ops-backup-file').set_input_files({'name': 'broken.json',
            'mimeType': 'application/json', 'buffer': b'{broken'})
        expect(page.locator('#ops-backup-file-name')).to_have_text('broken.json')
        page.locator('#ops-import-backup').click()
        expect(page.locator('#ops-backup-confirm')).to_contain_text('broken.json')
        page.locator('#ops-confirm-backup-load').click()
        expect(page.locator('#ops-backup-status')).to_contain_text('읽을 수 없어요')
        page.locator('#ops-import-backup').click()
        expect(page.locator('#ops-backup-confirm')).to_be_visible()
        changed = deepcopy(config)
        changed['rules']['burst']['alert'] = not changed['rules']['burst']['alert']
        page.locator('#ops-backup-dropzone').evaluate('''(zone, content) => {
            const transfer = new DataTransfer();
            transfer.items.add(new File([content], 'previous_rules.json', {type:'application/json'}));
            zone.dispatchEvent(new DragEvent('drop', {bubbles:true, cancelable:true, dataTransfer:transfer}));
        }''', json.dumps(changed))
        expect(page.locator('#ops-backup-file-name')).to_have_text('previous_rules.json')
        expect(page.locator('#ops-backup-confirm')).to_be_hidden()
        page.locator('#ops-import-backup').click()
        expect(page.locator('#ops-backup-confirm')).to_contain_text('previous_rules.json')
        page.locator('#ops-confirm-backup-load').click()
        expect(page).to_have_url(origin + '/analyzers')
        expect(page.locator('#ops-loaded-backup')).to_contain_text('previous_rules.json')
        expect(page.locator('#ops-loaded-backup')).to_contain_text('변경 사항')
        expect(page.locator('#ops-rule-changes')).to_contain_text('burst')
        assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.alert') == changed['rules']['burst']['alert']
        expect(page.locator('#ops-save-rules')).to_be_enabled()
        assert client.get('/api/operations').json()['rules_revision'] is None
        page.goto(origin + '/analyzers/backups')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.locator('#ops-open-restore').click()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'mobile horizontal overflow'
        expect(page.locator('[data-nav="/analyzers"]')).to_have_class('active')
        page.locator('[data-backup-load]').click()
        expect(page.locator('#ops-backup-confirm')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'mobile warning overflow'
        page.screenshot(path=str(Path(__file__).resolve().parents[2] / '.runtime/rule-backup-mobile.png'))
        page.locator('#ops-cancel-backup-load').click()
        page.locator('[data-backup-delete]').click()
        expect(page.locator('#ops-backup-delete-confirm')).to_be_visible()
        expect(page.locator('#ops-backup-delete-confirm')).to_contain_text(download.suggested_filename)
        expect(page.locator('#ops-backup-delete-confirm')).to_contain_text('되돌릴 수 없습니다')
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'mobile delete warning overflow'
        page.screenshot(path=str(Path(__file__).resolve().parents[2] / '.runtime/rule-backup-delete-warning.png'))
        page.locator('#ops-cancel-backup-delete').click()
        expect(page.locator('#ops-backup-delete-confirm')).to_be_hidden()
        expect(page.locator('[data-backup-delete]')).to_have_count(1)
        page.locator('[data-backup-delete]').click()
        page.locator('#ops-confirm-backup-delete').click()
        expect(page.locator('#ops-backups-list')).to_contain_text('백업이 없어요')
        assert not errors, errors
        browser.close()
    print('browser rule backups passed')
finally:
    server.should_exit = True
    thread.join(timeout=10)
    sock.close()
