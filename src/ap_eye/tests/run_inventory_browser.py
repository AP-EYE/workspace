"""Verify inventory table against the owned persistent Memos test environment.

Run after run_memos_target start and ops. Installs this fixture's partial spec,
updates one operator annotation, tests escaped text, and captures screenshots.
"""
import json

from ap_eye.tests.run_memos_target import load_state, folder, credentials, public_status


def main():
    from playwright.sync_api import sync_playwright, expect
    state = load_state()
    accounts = credentials(state)
    run = folder(state)
    output = run / 'browser'
    spec_path = run / 'openapi.json'
    spec = json.loads(spec_path.read_text(encoding='utf-8'))
    summaries = {
        ('/api/status', 'get'): ('서버 상태 확인', '로컬 Memos 서버의 상태를 확인합니다.'),
        ('/api/auth/signin', 'post'): ('테스트 계정 로그인', '테스트 환경에서 만든 계정으로 로그인합니다.'),
        ('/api/memo', 'get'): ('메모 목록 조회', '메모 목록을 조회하고 객체와 소유자를 확인하는 테스트 경로입니다.'),
        ('/api/memo', 'post'): ('테스트 메모 생성', 'Memos에서 메모를 만드는 경로입니다. AP-EYE 읽기 검사에서는 호출하지 않습니다.'),
        ('/api/memo/{id}', 'get'): ('메모 단건 조회', '객체 ID에 해당하는 메모 하나를 조회합니다.'),
    }
    for (path, method), (summary, description) in summaries.items():
        spec['paths'][path][method].update(summary=summary, description=description)
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    base = public_status(state)['ops_url']
    with sync_playwright() as p:
        browser = p.chromium.launch()
        errors = []
        context = browser.new_context(viewport={'width': 1680, 'height': 1050})
        assert context.request.post(base + '/api/login', data={'username': 'admin', 'password': accounts['ops']['admin']}).ok
        assert context.request.post(base + '/api/inputs/spec', data={'text': json.dumps(spec)}).ok
        assert context.request.post(base + '/api/inputs/gateway-local', data={}).ok
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        try:
            # Markup in a specification must remain text, including in the dialog.
            unsafe = json.loads(json.dumps(spec))
            unsafe['paths']['/api/memo']['get']['description'] = '<img src=x onerror="window.inventoryInjected=true">'
            assert context.request.post(base + '/api/inputs/spec', data={'text': json.dumps(unsafe)}).ok
            page.goto(base + '/inventory')
            expect(page.locator('.inventory-table')).to_be_visible()
            row = page.locator('[data-inventory-id="GET /api/memo"]')
            expect(row).to_contain_text('<img src=x')
            assert row.locator('img').count() == 0
            row.locator('[data-mode=detail]').click()
            expect(page.locator('#inventory-dialog')).to_contain_text('<img src=x')
            assert page.locator('#inventory-dialog img').count() == 0
            assert page.evaluate('window.inventoryInjected === undefined')
            page.keyboard.press('Escape')
        finally:
            assert context.request.post(base + '/api/inputs/spec', data={'text': json.dumps(spec)}).ok
        page.reload()
        inventory = context.request.get(base + '/api/inventory').json()['apis']
        expect(page.locator('.inventory-table tbody tr[data-inventory-id]')).to_have_count(len(inventory))
        assert len(inventory) >= 5
        page.locator('#inventory-search').fill('메모 단건')
        expect(page.locator('.inventory-table tbody tr[data-inventory-id]')).to_have_count(1)
        expect(page.locator('.inventory-table tbody tr[data-inventory-id]')).to_contain_text('/api/memo/{id}')
        page.locator('#inventory-search').fill('')
        page.locator('#inventory-status').select_option('spec_only')
        if any(row['status'] == 'spec_only' for row in inventory):
            expect(page.locator('.inventory-table tbody')).to_contain_text('관측 기록 없음')
        else:
            expect(page.locator('.inventory-empty')).to_be_visible()
        page.locator('#inventory-review').select_option('stale')
        expect(page.locator('.inventory-empty')).to_have_text('조건에 맞는 API가 없습니다.')
        page.locator('#inventory-status').select_option('all')
        page.locator('#inventory-review').select_option('all')
        row = page.locator('[data-inventory-id="GET /api/memo/{id}"]')
        row.locator('[data-mode=edit]').click()
        form = page.locator('#inventory-dialog .inventory-form')
        form.locator('[name=owner]').fill('테스트 담당자')
        form.locator('[name=criticality]').select_option('high')
        form.locator('[name=sensitive_data]').fill('메모 내용')
        form.locator('[type=submit]').click()
        expect(form.locator('.save-status')).to_have_text('저장됨')
        page.get_by_role('button', name='상세 창 닫기').click()
        page.reload()
        expect(page.locator('[data-inventory-id="GET /api/memo/{id}"]')).to_contain_text('테스트 담당자')
        expect(page.locator('[data-inventory-id="GET /api/memo/{id}"]')).to_contain_text('높음')
        if page.get_by_role('button', name='안내 닫기').count():
            page.get_by_role('button', name='안내 닫기').click()
        assert not page.locator('.inventory-inputs').evaluate('(node) => node.open')
        page.locator('.inventory-inputs > summary').click()
        expect(page.locator('[data-input-kind=spec]')).to_be_visible()
        page.locator('.inventory-inputs > summary').click()
        page.screenshot(path=str(output / 'inventory-table.png'), full_page=True)
        page.locator('[data-inventory-id="GET /api/memo/{id}"] [data-mode=edit]').click()
        page.screenshot(path=str(output / 'inventory-edit.png'), full_page=True)
        page.keyboard.press('Escape')
        page.set_viewport_size({'width': 390, 'height': 844})
        page.reload()
        expect(page.locator('.inventory-table')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.locator('[data-inventory-id="GET /api/memo/{id}"] [data-mode=edit]').click()
        expect(page.locator('#inventory-dialog')).to_be_visible()
        assert page.evaluate('document.querySelector("#inventory-dialog").getBoundingClientRect().width <= innerWidth')
        page.screenshot(path=str(output / 'inventory-mobile.png'), full_page=True)
        page.keyboard.press('Escape')
        viewer = browser.new_context()
        assert viewer.request.post(base + '/api/login', data={'username': 'viewer', 'password': accounts['ops']['viewer']}).ok
        read_only = viewer.new_page()
        read_only.goto(base + '/inventory')
        expect(read_only.locator('.inventory-table')).to_be_visible()
        assert read_only.locator('[data-mode=edit]').count() == 0
        assert viewer.request.post(base + '/api/inventory/annotate', data={'api_id': 'GET /api/memo/{id}', 'owner': 'forbidden'}).status == 403
        read_only.locator('[data-mode=detail]').first.click()
        expect(read_only.locator('#inventory-dialog')).to_be_visible()
        assert not errors, errors
        browser.close()
    print('Inventory table: descriptions, escaped markup, search/filters, edit persistence, viewer denial, mobile/dialog and JS checks passed')


if __name__ == '__main__':
    main()
