"""Browser check of applying a saved ownership configuration (#288) against the real server and the *_test database.

From src/: python -m ap_eye.tests.run_ownership_apply_browser [--output .runtime/ownership-apply-browser]

VulnShop flow with synthetic logs (ap_eye.tests.test_owner_suggest shapes): pick the owner field from a suggestion,
save, see that saving alone changes nothing, turn the ownership switch on, see alice's read of bob's profile become a
semif suspicion on the traffic page, turn it off and see the earlier behaviour again. Screenshots go to --output.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import uvicorn
from psycopg.conninfo import conninfo_to_dict

from ap_eye.inventory.store import connect
from ap_eye.ops import auth
from ap_eye.ops.live_analysis import OWNER_REASON
from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN
from ap_eye.tests.test_ops import PASSWORD, OpsServerTests
from ap_eye.tests.test_ops_ownership_settings import log_text
from ap_eye.tests.test_owner_suggest import LOGINS, USERS, profile, vulnshop

API = 'GET /api/users/{id}'


def traffic(minutes_ago: int) -> str:
    """alice (5) logs in, reads her own profile twice, then bob's (6): one read-BOLA."""
    start = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)

    def at(seconds, method, path, *, token=None, body=None):
        response = {'headers': {'content-type': 'application/json'}, 'body': {'bytes': 80, 'logged': 'full', 'content': body}}
        return {'time': (start + timedelta(seconds=seconds)).isoformat(), 'method': method, 'path': path, 'status': 200,
                'duration_ms': 12, 'request': {'headers': {'authorization': token} if token else {}}, 'response': response}
    return log_text([at(0, 'POST', '/api/auth/login', body={'message': 'ok', 'token': USERS[5], 'user': {'id': 5}}),
                     at(5, 'GET', '/api/users/5', token=USERS[5], body=profile(5)),
                     at(10, 'GET', '/api/users/5', token=USERS[5], body=profile(5)),
                     at(15, 'GET', '/api/users/6', token=USERS[5], body=profile(6))])


def owner_suspicions(batch_id: str) -> list[str]:
    with connect(DSN) as conn:
        rows = conn.execute("SELECT payload FROM ops_records WHERE kind='analysis' AND payload->>'batch_id'=%s",
                            (batch_id,)).fetchall()
    return [row['payload']['result'].get('reason', '') for row in rows
            if str(row['payload']['result'].get('reason', '')).startswith(OWNER_REASON)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('.runtime/ownership-apply-browser'))
    args = parser.parse_args()
    if not conninfo_to_dict(DSN).get('dbname', '').endswith('_test'):
        raise SystemExit('Browser checks require a separate database whose name ends with _test')
    from playwright.sync_api import expect, sync_playwright

    args.output.mkdir(parents=True, exist_ok=True)
    share = (args.output / 'share').resolve()
    share.mkdir(exist_ok=True)
    (share / 'active.json').unlink(missing_ok=True)
    OpsServerTests().setUp()  # empty *_test tables and the root/ana/view accounts
    suggest_log = args.output / 'vulnshop.log'
    suggest_log.write_text(log_text(vulnshop()), encoding='utf-8')
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    errors, console, checked = [], [], []
    environ = {'AP_EYE_GATEWAY_LOG': '', 'AP_EYE_OWNERSHIP': '', 'AP_EYE_FIRST_STAGE': 'semif',
               'AP_EYE_OWNERSHIP_SHARE': str(share / 'active.json')}
    with patch.dict(os.environ, environ):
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
                context = browser.new_context(viewport={'width': 1440, 'height': 1000})
                assert context.request.post(base + '/api/login', data={'username': 'root', 'password': PASSWORD}).ok
                page = context.new_page()
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.on('console', lambda message: console.append(message.text) if message.type == 'error'
                        and 'Failed to load resource' not in message.text else None)

                def upload(minutes_ago):
                    response = context.request.post(base + '/api/inputs/gateway', data={
                        'text': traffic(minutes_ago), 'source_name': 'ownership-apply-browser', 'confirmed_real': True})
                    assert response.ok, response.text()
                    return response.json()['id']

                # Nothing saved: the switch cannot be turned on.
                page.goto(base + '/analyzers/ownership')
                expect(page.locator('#owner-badge')).to_have_text('꺼짐')
                expect(page.locator('#owner-state')).to_contain_text('소유자 판정 사용: 꺼짐')
                expect(page.locator('#owner-state')).to_contain_text('없음(소유자 판정 안 함)')
                expect(page.locator('#owner-switch')).to_be_disabled()
                expect(page.locator('#owner-check')).to_contain_text('지금 쓰는 소유자 설정이 없어')
                checked.append('switch off by default, disabled without a saved version')

                # Pick: login rules, suggest, pick the confident candidate, tick "own objects only" (owner_only, #301).
                page.locator('#owner-config').fill(json.dumps({'owners': {}, **LOGINS}))
                page.locator('#owner-file').set_input_files(str(suggest_log))
                expect(page.locator('#owner-pick-confident')).to_contain_text('1개')
                owner_only = page.locator('input[data-owner-only="0"]')
                expect(owner_only).to_be_disabled()  # nothing picked yet
                page.locator('#owner-pick-confident').click()
                assert json.loads(page.locator('#owner-config').input_value())['owners'][API] == {'owner': '/user/id'}
                expect(owner_only).to_be_enabled()
                owner_only.check()
                picked = json.loads(page.locator('#owner-config').input_value())
                assert picked['owners'][API] == {'owner': '/user/id', 'owner_only': True}, picked
                page.locator('input[name="owner-0"][value="none"]').check()  # "넣지 않음" clears and disables it
                expect(owner_only).to_be_disabled()
                expect(owner_only).not_to_be_checked()
                page.locator('#owner-pick-confident').click()
                owner_only.check()
                page.screenshot(path=str(args.output / 'pick.png'), full_page=True)
                page.locator('#owner-save').click()
                expect(page.locator('#owner-status')).to_contain_text('저장했어요. 적용하려면 위에서 소유자 판정을 켜세요')
                expect(page.locator('#owner-badge')).to_have_text('꺼짐')
                expect(page.locator('#owner-state')).to_contain_text('적용 안 됨')
                expect(page.locator('#owner-switch')).to_be_enabled()
                checked.append('pick and save: saved, not applied')

                # Saving alone changes nothing: alice's read of bob is not an owner suspicion.
                before = upload(30)
                assert owner_suspicions(before) == [], owner_suspicions(before)
                assert not (share / 'active.json').exists()
                checked.append('import before the switch: no owner suspicion, no gateway share file')

                # Turn on: asks once, then applies without a restart.
                page.locator('#owner-switch').click()
                expect(page.locator('#owner-switch-question')).to_contain_text('1차 선별에 적용할까요')
                page.screenshot(path=str(args.output / 'confirm.png'), full_page=True)
                page.locator('#owner-switch-yes').click()
                expect(page.locator('#owner-switch-status')).to_contain_text('켰어요')
                expect(page.locator('#owner-badge')).to_have_text('적용 중')
                expect(page.locator('#owner-state')).to_contain_text('소유자 판정 사용: 켜짐')
                expect(page.locator('#owner-summary')).to_contain_text('1번째 저장본')
                expect(page.locator('#owner-state')).to_contain_text('적용 중')
                shared = json.loads((share / 'active.json').read_text(encoding='utf-8'))
                assert shared['owners'][API]['owner_only'] is True, shared
                checked.append('switch on: applied, gateway share file holds the saved version')

                during = upload(20)
                reasons = owner_suspicions(during)
                assert reasons, 'the read of bob should be an owner suspicion'
                page.goto(base + '/traffic')
                expect(page.locator('#page')).to_contain_text('SemIf 소유자 규칙에서 의심 신호가 나와 2차 분석 대상으로 넘겼어요')
                page.screenshot(path=str(args.output / 'traffic-suspect.png'), full_page=True)
                checked.append(f'import with the switch on: owner suspicion ({reasons[0][:80]})')

                page.goto(base + '/analyzers/ownership')
                expect(page.locator('#owner-check')).to_contain_text(API)
                expect(page.locator('#owner-check')).to_contain_text('판단 보류')
                expect(page.locator('#owner-check')).to_contain_text('성공 조회 10건 미만')
                page.screenshot(path=str(args.output / 'ownership-on.png'), full_page=True)
                checked.append('post-apply check lists the API (too little traffic for warnings)')

                # Turn off: back to no owner rule for the next import, the share file is gone.
                page.locator('#owner-switch').click()
                expect(page.locator('#owner-switch-status')).to_contain_text('껐어요')
                expect(page.locator('#owner-badge')).to_have_text('꺼짐')
                expect(page.locator('#owner-state')).to_contain_text('소유자 판정 사용: 꺼짐')
                assert not (share / 'active.json').exists()
                after = upload(10)
                assert owner_suspicions(after) == [], owner_suspicions(after)
                checked.append('switch off: next import has no owner suspicion, share file removed')

                with connect(DSN) as conn:
                    actions = [row['action'] for row in reversed(auth.list_audit(conn))
                               if row['action'].startswith('ownership.')]
                assert actions == ['ownership.save', 'ownership.enable', 'ownership.disable'], actions
                checked.append(f'audit: {actions}')

                # 390px: the state, switch and check table fit without sideways scrolling.
                mobile = browser.new_context(viewport={'width': 390, 'height': 900})
                assert mobile.request.post(base + '/api/login', data={'username': 'root', 'password': PASSWORD}).ok
                small = mobile.new_page()
                small.on('pageerror', lambda error: errors.append(str(error)))
                small.goto(base + '/analyzers/ownership')
                expect(small.locator('#owner-state')).to_contain_text('소유자 판정 사용: 꺼짐')
                overflow = small.evaluate('document.scrollingElement.scrollWidth - document.scrollingElement.clientWidth')
                small.screenshot(path=str(args.output / 'mobile-390.png'), full_page=True)
                assert overflow <= 0, f'horizontal overflow {overflow}px at 390px'
                checked.append('390px: no horizontal overflow')
                browser.close()
        finally:
            server.should_exit = True
            worker.join(timeout=10)
    assert not errors, errors
    assert not console, console
    print(json.dumps({'checked': checked, 'screenshots': sorted(path.name for path in args.output.glob('*.png'))},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
