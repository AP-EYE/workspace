"""Optional real-browser check of the admin rule editor; no account or DB writes.

Run from src/: python -m ap_eye.tests.run_rule_editor_browser
Requires Playwright and Chrome. Uses an in-memory form fixture only.
"""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from ap_eye.analyzers.rule_config import validate_rules
from ap_eye.analyzers.behavior_rules import run_replay
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_behavior_rules import API

SRC = Path(__file__).resolve().parents[2]
RULES = json.loads((SRC / 'ap_eye/analyzers/rules.json').read_text(encoding='utf-8'))
JS = SRC / 'ap_eye/ops/web/operations.js'
CSS = SRC / 'ap_eye/ops/web/app.css'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='chrome', headless=True)
    page = browser.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_content('<main id="page" class="page"></main>')
    page.add_style_tag(path=str(CSS))
    page.add_script_tag(content=r'''
      const $ = (selector) => document.querySelector(selector);
      const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
      const card = (_title, content) => content;
      const kst = String;
      const api = async () => ({rules_revision: null});
    ''')
    page.add_script_tag(path=str(JS))
    data = {'rules': RULES, 'rules_revision': None, 'groups': []}
    page.evaluate('''(data) => {
      document.querySelector('#page').innerHTML = opsReplayForm({role:'admin'}, data, true);
      opsBindReplay(data, true);
    }''', data)
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(3)
    assert 'JSON' not in page.locator('#page').inner_text()
    page.locator('[data-rule-edit="many_objects"]').click()
    expect(page.locator('#ops-rule-edit-form')).to_be_visible()
    page.locator('#ops-rule-edit-form [name=description]').fill('여러 객체 연속 조회')
    page.locator('#ops-rule-edit-form [data-quantile]').first.fill('90')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list')).to_contain_text('여러 객체 연속 조회')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).limits.distinct_ids_high.quantile') == .9
    page.locator('#ops-rule-name').fill('new_watch')
    page.locator('#ops-add-rule').click()
    expect(page.locator('#ops-rule-edit-form')).to_be_visible()
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(4)
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.new_watch.enabled') is False
    page.locator('#ops-rule-edit-form [name=description]').fill('추가한 객체 조회 감시')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list')).to_contain_text('추가한 객체 조회 감시')
    assert 'JSON' not in page.locator('#page').inner_text()
    page.locator('[data-rule-edit="new_watch"]').click()
    page.evaluate('document.querySelector("#ops-replay").dispatchEvent(new Event("submit", {bubbles: true, cancelable: true}))')
    expect(page.locator('#ops-replay-status')).to_contain_text('먼저 반영')
    page.locator('[data-cancel-rule]').click()
    page.locator('[data-rule-edit="burst"]').click()
    row = page.locator('[data-condition]').first
    row.locator('[data-rule-source]').select_option('fixed')
    expect(row.locator('[data-rule-value]')).to_be_visible()
    row.locator('[data-rule-metric]').select_option('requests')
    row.locator('[data-rule-op]').select_option('eq')
    row.locator('[data-rule-value]').fill('20')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.all[0]') == {
        'metric': 'requests', 'op': 'eq', 'value': 20}
    page.locator('.ops-variable-panel summary').click()
    page.locator('#ops-add-event-variable').click()
    page.locator('#ops-variable-form [name=variable_name]').fill('not_found')
    page.locator('#ops-variable-form [name=mode]').select_option('count_if:status')
    page.locator('#ops-variable-form [name=filter_value]').fill('404')
    page.locator('#ops-variable-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).event_variables.not_found.value') == 404
    page.locator('#ops-add-derived-variable').click()
    page.locator('#ops-variable-form [name=variable_name]').fill('not_found_rate')
    page.locator('#ops-variable-form [name=left_metric]').select_option('not_found')
    page.locator('#ops-variable-form [name=operation]').select_option('div')
    page.locator('#ops-variable-form [name=right_kind]').select_option('metric')
    page.locator('#ops-variable-form [name=right_metric]').select_option('requests')
    page.locator('#ops-variable-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).derived_metrics.not_found_rate.op') == 'div'
    page.locator('[data-rule-edit="burst"]').click()
    page.locator('[data-condition]').first.locator('[data-rule-metric]').select_option('not_found_rate')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.all[0].metric') == 'not_found_rate'
    page.locator('[data-variable-delete="event_variables"][data-name="not_found"]').click()
    expect(page.locator('#ops-variable-status')).to_contain_text('사용 중')
    config = page.evaluate('JSON.parse(document.querySelector("[name=config]").value)')
    validate_rules(config)
    batch = event_batch()
    result = run_replay(batch['events'], api_id=API, actor='alice',
                        normal_starts=batch['normal_starts'], observed_start=batch['observed_start'], config=config)
    assert result['status'] == 'ok', result
    page.screenshot(path=str(SRC / '.runtime/rule-editor-check.png'), full_page=True)
    assert not errors, errors
    browser.close()
print('browser rule editor passed')
