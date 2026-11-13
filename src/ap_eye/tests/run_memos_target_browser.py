"""Optional acceptance check of the currently running, owned Memos test environment.

Run after start and ops: python -m ap_eye.tests.run_memos_target_browser
Requires separately installed Playwright/Chromium. Uses only this fixture's test DB.
"""
import json
from datetime import datetime, timezone
import time

from ap_eye.tests.run_memos_target import credentials, folder, load_state, public_status

def empty_window_replay(api_id: str, actor: str, config: dict, now: datetime) -> dict:
    """Ask for an empty future observation, not a fabricated normal baseline."""
    seconds = config['window_seconds']
    start = datetime.fromtimestamp((int(now.timestamp()) // seconds + 1) * seconds, timezone.utc)
    return {'api_id': api_id, 'actor': actor, 'config': config,
            'observed_start': start.isoformat()}


def main():
    from playwright.sync_api import sync_playwright, expect
    state = load_state()
    accounts = credentials(state)
    run = folder(state)
    output = run / 'browser'
    output.mkdir(exist_ok=True)
    base = public_status(state)['ops_url']
    gateway = public_status(state)['memos_url']
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={'width': 1440, 'height': 1000})
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(base + '/login')
        expect(page.locator('#test-environment')).to_contain_text('테스트 환경')
        page.locator('[name=username]').fill('admin')
        page.locator('[name=password]').fill(accounts['ops']['admin'])
        page.locator('[type=submit]').click()
        page.wait_for_url(base + '/')
        expect(page.locator('#chart-summary')).to_contain_text('Memos 0.9.0 시험 요청')
        before = context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()['total']
        for name in ('bob', 'alice'):
            memo = browser.new_context()
            account = accounts['memos'][name]
            assert memo.request.post(gateway + '/api/auth/signin', data={
                'username': account['username'], 'password': account['password']}).ok
            assert memo.request.get(gateway + '/api/memo?creatorId=2&visibility=PRIVATE').ok
            detail = memo.request.get(gateway + '/api/memo/6')
            assert detail.status == (200 if name == 'bob' else 403)
            memo.close()
        deadline = time.monotonic() + 5
        while True:
            chart = context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()
            if chart['total'] >= before + 6:
                break
            assert time.monotonic() < deadline
            time.sleep(.1)
        assert chart['environment'] == 'test'
        assert context.request.post(base + '/api/inputs/spec', data={'text': (run / 'openapi.json').read_text(encoding='utf-8')}).ok
        assert context.request.post(base + '/api/inputs/gateway-local', data={}).ok
        data = context.request.get(base + '/api/operations').json()
        assert data['input']['traffic']['payload']['confirmed_real'] is False
        group = data['groups'][0]
        rules = {**data['rules'], 'window_seconds': 300,
                 'rules': {'fixture_burst': {'enabled': True, 'alert': True,
                           'all': [{'metric': 'requests', 'op': 'gte', 'value': 10}]}}}
        replay = empty_window_replay(group['api_id'], group['actor'], rules, datetime.now(timezone.utc))
        response = context.request.post(base + '/api/analyzers/replay', data=replay)
        assert response.ok, response.status
        result = response.json()
        assert result['result']['status'] == 'insufficient_data'
        assert result['result']['alert'] is None

        for path, name in [('/', 'dashboard'), ('/inventory', 'inventory'), ('/traffic', 'traffic')]:
            page.goto(base + path)
            expect(page.locator('#test-environment')).to_contain_text('테스트 환경')
            expect(page.locator('#page .card').first).to_be_visible()
            page.screenshot(path=str(output / (name + '.png')), full_page=True)
        page.goto(base + '/scan')
        expect(page.locator('#ops-scan')).to_be_visible()
        start = context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()['total']
        page.locator('#ops-scan [type=file]').set_input_files(run / 'target.json')
        page.locator('#ops-scan [type=submit]').click()
        expect(page.locator('#ops-scan-status')).to_contain_text('승인하세요')
        assert context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()['total'] == start
        page.locator('#ops-approve').check()
        with page.expect_navigation(wait_until='domcontentloaded'):
            page.locator('#ops-run-scan').click()
        expect(page.locator('#page article').first).to_contain_text('BOLA')
        scans = context.request.get(base + '/api/operations').json()['scans']
        assert scans[0]['payload']['environment'] == 'test'
        assert scans[0]['payload']['result']['requests_sent'] == 10
        verdicts = [finding['verdict'] for finding in scans[0]['payload']['result']['findings']]
        assert verdicts == ['BOLA', '정상', '정상', '정상', '보류']
        after = context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()['total']
        assert after == start + 10
        page.reload()
        expect(page.locator('#page article').first).to_contain_text('BOLA')
        assert context.request.get(base + '/api/traffic/chart?source=local&minutes=0').json()['total'] == after
        page.screenshot(path=str(output / 'scan.png'), full_page=True)
        page.set_viewport_size({'width': 390, 'height': 844})
        page.goto(base + '/')
        expect(page.locator('#chart-summary')).to_contain_text('시험 요청')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(output / 'mobile.png'), full_page=True)
        for role in ('analyst', 'viewer'):
            other = browser.new_context()
            assert other.request.post(base + '/api/login', data={'username': role, 'password': accounts['ops'][role]}).ok
            assert other.request.post(base + '/api/scans/preview', data={'config': json.loads((run / 'target.json').read_text(encoding='utf-8'))}).status == 403
            if role == 'viewer':
                assert other.request.post(base + '/api/inputs/gateway-local', data={}).status == 403
            other.close()
        # 시험 환경 안내: ×로 닫으면 같은 탭의 새로고침·이동에서 다시 뜨지 않고, 새 탭에서는 다시 보인다.
        # 안내는 환경 확인 뒤에 만들어지므로 먼저 확인이 끝나기를 기다린다
        notice_context = browser.new_context(viewport={'width': 1440, 'height': 900})
        tab = notice_context.new_page()
        tab.on('pageerror', lambda error: errors.append(str(error)))
        tab.goto(base + '/login')
        tab.evaluate('window.opsEnvironmentReady')
        expect(tab.locator('#test-environment')).to_be_visible()
        tab.get_by_role('button', name='안내 닫기').click()
        expect(tab.locator('#test-environment')).to_have_count(0)
        for reopen in (tab.reload, lambda: tab.goto(base + '/login')):
            reopen()
            assert tab.evaluate('window.opsEnvironmentReady.then(() => window.opsTestMode)') is True
            expect(tab.locator('#test-environment')).to_have_count(0)
        fresh = notice_context.new_page()
        fresh.goto(base + '/login')
        fresh.evaluate('window.opsEnvironmentReady')
        expect(fresh.locator('#test-environment')).to_be_visible()  # 새 탭은 sessionStorage가 별도라 다시 보인다
        notice_context.close()
        # 안내를 닫아도 입력 배치 자체의 시험 출처는 숨겨지지 않는다.
        page.set_viewport_size({'width': 1440, 'height': 1000})
        page.goto(base + '/inventory')
        expect(page.locator('#test-environment')).to_be_visible()
        page.get_by_role('button', name='안내 닫기').click()
        page.get_by_text('명세·로그 반영 및 연결 상태', exact=True).click()
        expect(page.locator('#ops-input-status')).to_be_visible()
        expect(page.locator('#ops-input-status')).to_contain_text('시험 요청')
        page.screenshot(path=str(output / 'input-status.png'), full_page=True)
        raw = (run / 'logs/access.log').read_text(encoding='utf-8')
        for value in [*(a['password'] for a in accounts['memos'].values()),
                      *(a['cookie'] for a in accounts['memos'].values()), *accounts['ops'].values()]:
            assert value not in raw
        assert 'creatorId=' not in raw and 'alice-PRIVATE-test' not in raw
        assert not errors, errors
        browser.close()
    print(json.dumps({'environment': 'test', 'approved_gets': 10, 'refresh_additional_gets': 0,
                      'verdicts': verdicts, 'empty_window': 'insufficient_data',
                      'screenshots': str(output), 'page_errors': errors}, ensure_ascii=False))


if __name__ == '__main__':
    main()
