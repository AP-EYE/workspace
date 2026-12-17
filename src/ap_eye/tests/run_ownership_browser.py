"""Browser check of the owner field page (#286) against the real server and the separate *_test database.

From src/: python -m ap_eye.tests.run_ownership_browser [--output .runtime/ownership-browser]
Synthetic VulnShop/Memos logs only (ap_eye.tests.test_owner_suggest). Screenshots go to --output.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import threading
import time
from pathlib import Path
from unittest.mock import patch

import uvicorn
from psycopg.conninfo import conninfo_to_dict

from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN
from ap_eye.tests.test_ops import PASSWORD, OpsServerTests
from ap_eye.tests.test_ops_ownership_settings import RAW, evidence_only, log_text
from ap_eye.tests.test_owner_suggest import (COMMON, LOGIN_LINES, LOGINS, NAMES, USERS, OthersOwnedTests, SameValueTests,
                                            by_name, line, me, memos, payments, vulnshop)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('.runtime/ownership-browser'))
    args = parser.parse_args()
    if not conninfo_to_dict(DSN).get('dbname', '').endswith('_test'):
        raise SystemExit('Browser checks require a separate database whose name ends with _test')
    from playwright.sync_api import expect, sync_playwright

    args.output.mkdir(parents=True, exist_ok=True)
    OpsServerTests().setUp()  # empty *_test tables and the root/ana/view accounts
    logs = {'full': args.output / 'vulnshop-memos.log', 'evidence': args.output / 'evidence.log',
            'grouping': args.output / 'names-and-me.log'}
    logs['full'].write_text(log_text(vulnshop() + memos()), encoding='utf-8')
    logs['evidence'].write_text(log_text(evidence_only(vulnshop())), encoding='utf-8')
    logs['no-login'] = args.output / 'vulnshop-memos-no-login.log'  # no login line to infer one from (#309)
    logs['no-login'].write_text(log_text(vulnshop(logins=False) + memos()), encoding='utf-8')
    logs['same-value'] = args.output / 'memos-same-value.log'  # /creatorId and /creator/id (#309)
    logs['same-value'].write_text(log_text(SameValueTests().memos_twice()), encoding='utf-8')
    logs['board'] = args.output / 'board.log'  # users read each other's posts (#309)
    logs['board'].write_text(log_text(OthersOwnedTests().board()), encoding='utf-8')
    logs['echo'] = args.output / 'payments-echo.log'  # the requester's ID next to the owner, others' reads (#326 review)
    logs['echo'].write_text(log_text(payments(attacks=True)), encoding='utf-8')
    named = lambda u: {'user': {'username': NAMES[u], 'id': u}}
    logs['grouping'].write_text(log_text(LOGIN_LINES + by_name(4, named) + me(1)), encoding='utf-8')
    # #292 4th review: /me answering /ownerId next to names answering /id with four shared fields, and one
    # requester sweeping names next to the VulnShop/Memos log.
    logs['owner-field'] = args.output / 'names-and-me-owner-field.log'
    logs['owner-field'].write_text(log_text(LOGIN_LINES + by_name(4, lambda u: {**COMMON, 'id': u})
                                            + me(1, lambda u: {**COMMON, 'ownerId': u})), encoding='utf-8')
    sweep = [line(10 * t + i, 'GET', f'/api/users/{name}', token=USERS[5], body={'id': 50 + i})
             for t in range(4) for i, name in enumerate(('alice', 'bob', 'carol'))]
    logs['sweep'] = args.output / 'sweep.log'
    logs['sweep'].write_text(log_text(vulnshop() + memos() + sweep), encoding='utf-8')
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    base = f'http://127.0.0.1:{listener.getsockname()[1]}'
    errors, console, missing = [], [], []
    with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': '', 'AP_EYE_OWNERSHIP': ''}):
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

                def session(username, width=1440):
                    context = browser.new_context(viewport={'width': width, 'height': 1000}, accept_downloads=True)
                    response = context.request.post(base + '/api/login', data={'username': username, 'password': PASSWORD})
                    assert response.ok, response.text()
                    page = context.new_page()
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.on('console', lambda message: console.append(message.text) if message.type == 'error'
                            and 'Failed to load resource' not in message.text else None)
                    page.on('response', lambda response: missing.append(response.url) if response.status == 404 else None)
                    return context, page

                # Not an admin: the page says so and the rules page has no link.
                context, page = session('ana')
                page.goto(base + '/analyzers/ownership')
                expect(page.locator('#page')).to_contain_text('관리자만 소유자 필드를 관리할 수 있어요')
                context.close()

                context, page = session('root')
                page.goto(base + '/analyzers')
                page.get_by_role('link', name='소유자 필드').click()
                page.wait_for_url(base + '/analyzers/ownership')
                expect(page.locator('#owner-state')).to_contain_text('저장된 설정 없음')
                expect(page.locator('#owner-state')).to_contain_text('없음(소유자 판정 안 함)')  # #288 wording
                expect(page.locator('#owner-server')).to_be_disabled()
                expect(page.locator('nav [data-nav="/analyzers"]')).to_have_class('active')

                # The integrated service's evidence.js log has no bodies: the page says so.
                page.locator('#owner-file').set_input_files(str(logs['evidence']))
                expect(page.locator('#owner-table')).to_contain_text('응답 본문이 남은 줄이 없어')

                # A log.js log with no login rules and no login line: candidates show, none is confident.
                page.locator('#owner-file').set_input_files(str(logs['no-login']))
                expect(page.locator('#owner-table')).to_contain_text('GET /api/users/{id}')
                expect(page.locator('#owner-table')).to_contain_text('검토 필요 로그인 근거 없음')
                expect(page.locator('#owner-pick-confident')).to_have_count(0)
                expect(page.locator('[data-owner-logins]')).to_have_count(0)
                page.screenshot(path=str(args.output / 'no-login.png'), full_page=True)

                # #309: no login rules, but the log has login lines: the found location is used, shown and copied.
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('[data-owner-logins]')).to_contain_text('로그에서 찾은 로그인 위치')
                expect(page.locator('[data-owner-logins]')).to_contain_text('POST /api/auth/login')
                expect(page.locator('[data-owner-logins]')).to_contain_text('사용자 ID /user/id')
                expect(page.locator('#owner-pick-confident')).to_contain_text('2개')
                page.screenshot(path=str(args.output / 'inferred-login.png'), full_page=True)
                page.locator('#owner-use-logins').click()
                found = json.loads(page.locator('#owner-config').input_value())
                assert found['logins'] == LOGINS['logins'] and found['owners'] == {}, found
                expect(page.locator('#owner-use-logins')).to_have_count(0)
                expect(page.locator('[data-owner-logins]')).to_contain_text('logins에 들어 있어요')
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': {}}))
                page.locator('#owner-pick-confident').click()  # the picks bring the logins they counted on
                found = json.loads(page.locator('#owner-config').input_value())
                assert found['logins'] == LOGINS['logins'] and len(found['owners']) == 2, found
                expect(page.locator('#owner-status')).to_contain_text('로그인 위치도 logins에 넣었어요')
                # #326 review: a login rule edited by hand after the suggestion withdraws the old confidence,
                # is never replaced by the found one, and the suggestion is computed again with it.
                mine = {'POST /api/auth/login': {'token': '/token', 'user': '/user/uid'}}
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': mine}))
                page.locator('#owner-config').dispatch_event('change')
                expect(page.locator('#owner-rerun')).to_be_visible()
                expect(page.locator('#owner-pick-confident')).to_have_count(0)
                expect(page.locator('#owner-use-logins')).to_have_count(0)
                page.screenshot(path=str(args.output / 'stale-logins.png'), full_page=True)
                page.locator('#owner-rerun').click()
                expect(page.locator('#owner-rerun')).to_have_count(0)
                expect(page.locator('#owner-source')).to_contain_text('확신 있는 API')
                assert json.loads(page.locator('#owner-config').input_value())['logins'] == mine
                # Back to the rules the suggestion used: the confidence comes back without a new suggestion.
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': {}}))
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('#owner-pick-confident')).to_contain_text('2개')
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': mine}))
                page.locator('#owner-config').dispatch_event('change')
                expect(page.locator('#owner-pick-confident')).to_have_count(0)
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': {}}))
                page.locator('#owner-config').dispatch_event('change')
                expect(page.locator('#owner-pick-confident')).to_contain_text('2개')
                page.locator('#owner-config').fill(json.dumps({'owners': {}, 'logins': {}}))

                # Login rules in the JSON, suggest again: now both APIs are confident; picking is a click.
                page.locator('#owner-config').fill(json.dumps({'owners': {}, **LOGINS}))
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('#owner-pick-confident')).to_contain_text('2개')
                expect(page.locator('input[name="owner-0"][value="none"]')).to_be_checked()  # nothing chosen yet
                page.locator('#owner-pick-confident').click()
                picked = json.loads(page.locator('#owner-config').input_value())
                assert picked['owners'] == {'GET /api/memo': {'owner': '/creatorId', 'items': '/data'},
                                            'GET /api/users/{id}': {'owner': '/user/id'}}, picked
                assert picked['logins'] == LOGINS['logins'], picked
                expect(page.locator('input[name="owner-0"][value="0"]')).to_be_checked()
                # One API back to "not included" by hand.
                page.locator('input[name="owner-1"][value="none"]').check()
                after = json.loads(page.locator('#owner-config').input_value())
                assert after['owners'] == {'GET /api/memo': {'owner': '/creatorId', 'items': '/data'}}, after
                page.locator('input[name="owner-1"][value="0"]').check()

                # #309: two fields with the same value on every memo are one candidate; the other is named beside it.
                saved_config = page.locator('#owner-config').input_value()
                page.locator('#owner-file').set_input_files(str(logs['same-value']))
                expect(page.locator('#owner-table')).to_contain_text('값이 늘 같은 위치: /data[]/creator/id')
                expect(page.locator('#owner-table')).not_to_contain_text('다음 후보와 비슷')
                page.screenshot(path=str(args.output / 'same-value.png'), full_page=True)
                # #309: a board, user IDs of others everywhere: sent to review with the reason and the advice.
                page.locator('#owner-file').set_input_files(str(logs['board']))
                expect(page.locator('#owner-table')).to_contain_text('검토 필요 남의 것을 보는 게 정상인 API(공개 글)일 수 있음')
                expect(page.locator('#owner-table')).to_contain_text('/authorId의 값은 사용자 ID인데 대부분 요청자 본인이 아니에요')
                expect(page.locator('#owner-table')).to_contain_text('다른 사용자의 ID')
                page.screenshot(path=str(args.output / 'board.png'), full_page=True)
                # #326 review: the field an echo was told apart from goes to review, the echo named beside it.
                page.locator('#owner-file').set_input_files(str(logs['echo']))
                expect(page.locator('#owner-table')).to_contain_text('검토 필요 다른 필드를 요청자 ID로 보고 고른 1순위라 확인 필요')
                expect(page.locator('#owner-table')).to_contain_text('요청자 ID로 본 필드(/debug/looked_up_by/id)의 값이 달랐어요')
                expect(page.locator('#owner-table')).to_contain_text('요청자 ID로 본 필드와 값이 갈림')
                page.screenshot(path=str(args.output / 'echo.png'), full_page=True)
                page.locator('#owner-config').fill(saved_config)
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('#owner-pick-confident')).to_contain_text('2개')

                # #292 review: picking the same field again keeps the public exception the person wrote.
                memos_rule = {'owner': '/creatorId', 'items': '/data', 'visibility': '/visibility', 'public': ['PUBLIC']}
                page.locator('#owner-config').fill(json.dumps({'owners': {'GET /api/memo': memos_rule}, **LOGINS}))
                page.locator('#owner-pick-confident').click()
                kept = json.loads(page.locator('#owner-config').input_value())
                assert kept['owners']['GET /api/memo'] == memos_rule, kept
                # A field in another list drops the exception, and the page says so before a save.
                page.locator('#owner-config').fill(json.dumps({'owners': {'GET /api/memo': {**memos_rule, 'items': '/other'}}, **LOGINS}))
                page.locator('#owner-config').dispatch_event('change')  # a rule no candidate matches redraws the table
                page.locator('#owner-pick-confident').click()
                expect(page.locator('#owner-status')).to_contain_text('공개 글 예외')
                page.locator('#owner-config').fill(json.dumps(picked))

                content = page.content()
                for raw in RAW:
                    assert raw not in content, raw
                page.screenshot(path=str(args.output / 'picked.png'), full_page=True)

                # Save: a version is kept, nothing is applied.
                page.locator('#owner-save').click()
                expect(page.locator('#owner-status')).to_contain_text('저장했어요')
                expect(page.locator('#owner-state')).to_contain_text('적용 안 됨')  # #288: the switch is off

                # Download the configuration file.
                with page.expect_download() as caught:
                    page.locator('#owner-download').click()
                download = caught.value
                # #288: named by the download time (KST), e.g. ownership-2026-12-07-1405.json
                assert re.fullmatch(r'ownership-\d{4}-\d{2}-\d{2}-\d{4}\.json', download.suggested_filename), download.suggested_filename
                saved_file = json.loads(Path(download.path()).read_text(encoding='utf-8'))
                assert saved_file['owners'] == picked['owners'], saved_file

                # Reopening shows the saved configuration.
                page.reload()
                expect(page.locator('#owner-state')).to_contain_text('API 2개')
                assert json.loads(page.locator('#owner-config').input_value())['owners'] == picked['owners']

                # Broken JSON is reported instead of saved.
                page.locator('#owner-config').fill('{"owners": ')
                page.locator('#owner-save').click()
                expect(page.locator('#owner-config-error')).to_contain_text('설정 JSON을 읽을 수 없어요')
                # #292 review: an array section is refused on the page, not sent as {} (which emptied the saved rules).
                page.locator('#owner-config').fill(json.dumps({'owners': [], 'logins': picked['logins']}))
                page.locator('#owner-save').click()
                expect(page.locator('#owner-config-error')).to_contain_text('객체여야')

                # A rule the first stage cannot apply is refused by download and save (#292 review).
                page.locator('#owner-config').fill(json.dumps({'owners': {'GET /api/memo': {'owner': 'creatorId'}}}))
                page.locator('#owner-download').click()
                expect(page.locator('#owner-status')).to_contain_text('JSON Pointer')
                page.locator('#owner-status').evaluate('node => { node.textContent = ""; }')
                page.locator('#owner-save').click()
                expect(page.locator('#owner-status')).to_contain_text('JSON Pointer')
                page.reload()  # the saved version is still the one before
                expect(page.locator('#owner-state')).to_contain_text('API 2개')

                # #282 rules (query owner, owner_only, selves) survive a save and a reload.
                with282 = {'owners': {**picked['owners'], 'GET /api/getNote': {'query': 'username', 'owner_only': True}},
                           'logins': picked['logins'], 'selves': {'GET /api/profile': {'user': '/user/username'}}}
                page.locator('#owner-config').fill(json.dumps(with282))
                page.locator('#owner-save').click()
                expect(page.locator('#owner-status')).to_contain_text('저장했어요')
                page.reload()
                expect(page.locator('#owner-state')).to_contain_text('API 3개')
                assert json.loads(page.locator('#owner-config').input_value()) == with282

                # #313: selves are edited as rows, not only in the JSON.
                expect(page.locator('#owner-selves [data-self-user]')).to_have_value('/user/username')
                page.locator('#owner-selves-add').click()
                page.locator('#owner-selves [data-self-key]').nth(1).fill('GET /api/me')
                page.locator('#owner-selves [data-self-user]').nth(1).fill('/name')
                page.locator('#owner-selves [data-self-user]').nth(1).dispatch_event('change')
                assert json.loads(page.locator('#owner-config').input_value())['selves'] == {
                    'GET /api/profile': {'user': '/user/username'}, 'GET /api/me': {'user': '/name'}}
                page.locator('#owner-selves [data-self-remove]').nth(1).click()
                assert json.loads(page.locator('#owner-config').input_value()) == with282

                # A field added by a newer Ownership contract is not discarded when this screen edits `user`.
                future_self = json.loads(json.dumps(with282))
                future_self['selves']['GET /api/profile']['query_absent'] = True
                page.locator('#owner-config').fill(json.dumps(future_self))
                page.locator('#owner-config').dispatch_event('change')
                page.locator('#owner-selves [data-self-user]').fill('/user/name')
                page.locator('#owner-selves [data-self-user]').dispatch_event('change')
                assert json.loads(page.locator('#owner-config').input_value())['selves'] == {
                    'GET /api/profile': {'user': '/user/name', 'query_absent': True}}

                # #313: a query rule is picked on the table; no rule shows "소유자 신호 없음".
                page.locator('#owner-config').fill(json.dumps({'owners': {}, **LOGINS}))
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('[data-owner-none="1"]')).to_be_visible()
                page.locator('input[data-owner-query="1"]').fill('a b')
                page.locator('input[data-owner-query="1"]').dispatch_event('change')
                expect(page.locator('#owner-status')).to_contain_text('쿼리 이름을 적어 주세요')
                assert json.loads(page.locator('#owner-config').input_value())['owners'] == {}
                page.locator('input[data-owner-query="1"]').fill('userId')
                page.locator('input[data-owner-query="1"]').dispatch_event('change')
                expect(page.locator('input[name="owner-1"][value="query"]')).to_be_checked()
                expect(page.locator('[data-owner-none="1"]')).to_be_hidden()
                assert json.loads(page.locator('#owner-config').input_value())['owners'] == {'GET /api/users/{id}': {'query': 'userId'}}
                page.screenshot(path=str(args.output / 'query-rule.png'), full_page=True)
                page.locator('input[name="owner-1"][value="none"]').check()
                expect(page.locator('[data-owner-none="1"]')).to_be_visible()

                # #292 3rd review: /api/users/me (another structure) is not folded into the name lookups, the
                # group is left for review with the reason, and neither names nor /me show on the page.
                page.locator('#owner-config').fill(json.dumps({'owners': {}, **LOGINS}))
                page.locator('#owner-file').set_input_files(str(logs['grouping']))
                expect(page.locator('#owner-table')).to_contain_text('GET /api/users/{id}')
                expect(page.locator('#owner-table')).to_contain_text('같은 자리에 응답 구조가 다른 경로가 있음')
                expect(page.locator('#owner-table')).to_contain_text('뺀 경로 1개')
                expect(page.locator('#owner-pick-confident')).to_have_count(0)
                table = page.locator('#owner-table').inner_text()
                for raw in ('alice', 'bob', 'carol', '/api/users/me'):
                    assert raw not in table, raw
                page.screenshot(path=str(args.output / 'grouping.png'), full_page=True)

                # #292 4th review (1): the first candidate lacks the field on /me, folded in by four shared
                # fields. It goes to review and the candidate says on how many paths it is missing.
                page.locator('#owner-file').set_input_files(str(logs['owner-field']))
                expect(page.locator('#owner-table')).to_contain_text('1순위 필드가 없는 경로가 있음')
                expect(page.locator('#owner-table')).to_contain_text('이 필드가 없는 경로 1개')
                expect(page.locator('#owner-pick-confident')).to_have_count(0)
                table = page.locator('#owner-table').inner_text()
                for raw in ('alice', 'bob', 'carol', '/api/users/me'):
                    assert raw not in table, raw
                page.screenshot(path=str(args.output / 'missing-on-paths.png'), full_page=True)

                # #292 4th review (2): one requester sweeping names. The paths are counted, never named, and
                # the /api/users/{id} rule, which would read them too, goes to review from the log check.
                page.locator('#owner-file').set_input_files(str(logs['sweep']))
                expect(page.locator('[data-owner-hidden]')).to_contain_text('경로 3개(조회 12건)')
                expect(page.locator('#owner-table')).to_contain_text('소유자를 읽지 못하는 경로가 있음')
                expect(page.locator('#owner-pick-confident')).to_contain_text('1개')  # GET /api/memo only
                content = page.content()
                for raw in ('alice', 'bob', 'carol'):
                    assert raw not in content, raw
                page.screenshot(path=str(args.output / 'hidden-names.png'), full_page=True)
                context.close()

                # Mobile width: no sideways page scroll, table scrolls inside its wrapper.
                context, page = session('root', width=390)
                page.goto(base + '/analyzers/ownership')
                page.locator('#owner-file').set_input_files(str(logs['full']))
                expect(page.locator('#owner-table')).to_contain_text('GET /api/memo')
                overflow = page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')
                assert overflow <= 0, f'page scrolls sideways by {overflow}px'
                page.screenshot(path=str(args.output / 'mobile.png'), full_page=True)
                context.close()
                browser.close()
        finally:
            server.should_exit = True
            worker.join(timeout=10)
    assert not errors, errors
    assert not console, console
    # Only the browser's own favicon request may be missing; anything else the page asked for must exist.
    assert all(url.endswith('/favicon.ico') for url in missing), missing
    print(f'ownership browser check passed; screenshots in {args.output}')


if __name__ == '__main__':
    main()
