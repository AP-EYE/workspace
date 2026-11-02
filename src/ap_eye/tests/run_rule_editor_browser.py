"""Optional real-browser check of the admin rule editor; no account or DB writes.

Run from src/: python -m ap_eye.tests.run_rule_editor_browser
Requires Playwright and Chrome. Uses an in-memory form fixture only.
"""
import json
import re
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
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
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
    expect(page.locator('#ops-replay label:has([name=normal])')).to_contain_text('평소 트래픽 기준')
    expect(page.locator('#ops-normal-help')).to_contain_text('최소 8개')
    expect(page.locator('#ops-replay label:has([name=observed])')).to_contain_text('검증할 트래픽')
    informal = re.compile(r'(?:해요|돼요|있어요|없어요|바꿔요|만들어요|눌러요|드려요|좋아요|주세요|하세요|선택하세요|입력하세요|확인하세요|보세요|않아요|거예요|이에요|예요|했어|않아\.)')
    def assert_product_tone():
        text = page.locator('#page').inner_text()
        assert not informal.search(text), informal.findall(text)
    assert_product_tone()
    assert 'JSON' not in page.locator('#page').inner_text()
    page.locator('[data-rule-edit="many_objects"]').click()
    expect(page.locator('#ops-rule-edit-form')).to_be_visible()
    assert_product_tone()
    expect(page.locator('[data-condition]').first.locator('[data-rule-metric] option:checked')).to_have_text('서로 다른 객체 수 (distinct_ids)')
    expect(page.locator('[data-condition]').first.locator('[data-rule-limit] option:checked')).to_contain_text('서로 다른 객체 수 (distinct_ids)')
    expect(page.locator('[data-condition]').first.locator('[data-rule-limit] option[value="__new__"]')).to_have_count(0)
    page.locator('#ops-rule-edit-form [name=description]').fill('여러 객체 연속 조회')
    page.locator('#ops-rule-edit-form [data-quantile]').first.fill('90')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list')).to_contain_text('여러 객체 연속 조회')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).limits.distinct_ids_high.quantile') == .9
    page.locator('#ops-rule-name').fill('new_watch')
    page.locator('#ops-rule-template').select_option('burst')
    page.locator('#ops-add-rule').click()
    expect(page.locator('#ops-rule-edit-form')).to_be_visible()
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(3)
    page.locator('[data-cancel-rule]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.new_watch') is None
    page.locator('#ops-add-rule').click()
    page.locator('#ops-rule-edit-form [name=description]').fill('추가한 객체 조회 감시')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list')).to_contain_text('추가한 객체 조회 감시')
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(4)
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.new_watch.enabled') is False
    page.locator('#ops-rule-name').fill('scratch_watch')
    page.locator('#ops-rule-template').select_option('__blank__')
    page.locator('#ops-add-rule').click()
    expect(page.locator('#ops-rule-edit-form [data-rule-value]')).to_be_visible()
    expect(page.locator('#ops-rule-edit-form [data-rule-value]')).to_have_value('')
    page.locator('#ops-rule-edit-form [data-rule-metric]').select_option('error_ratio')
    expect(page.locator('#ops-rule-edit-form [data-rule-value]')).to_have_value('')
    page.locator('#ops-rule-edit-form [name=description]').fill('처음부터 만든 규칙')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-edit-form [role=status]')).to_contain_text('고정값')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.scratch_watch') is None
    page.locator('#ops-rule-edit-form [data-rule-value]').fill('3')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(5)
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.scratch_watch.all[0].value') == 3
    page.locator('[data-rule-delete="scratch_watch"]').click()
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(5)
    page.locator('[data-rule-delete="scratch_watch"]').click()
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(4)
    expect(page.locator('#ops-rule-changes')).to_contain_text('없음')
    assert 'JSON' not in page.locator('#page').inner_text()
    page.locator('[data-rule-edit="new_watch"]').click()
    page.evaluate('document.querySelector("#ops-replay").dispatchEvent(new Event("submit", {bubbles: true, cancelable: true}))')
    expect(page.locator('#ops-replay-status')).to_contain_text('먼저 반영')
    page.locator('[data-cancel-rule]').click()
    page.locator('[data-rule-edit="burst"]').click()
    row = page.locator('[data-condition]').first
    row.locator('[data-rule-metric]').select_option('fixed_status_404_count')
    row = page.locator('[data-condition]').first
    expect(row.locator('[data-rule-source]')).to_have_value('fixed')
    expect(row.locator('[data-rule-source] option[value=normal]')).to_have_attribute('disabled', '')
    expect(row.locator('[data-rule-value]')).to_have_value('')
    row.locator('[data-rule-metric]').select_option('requests')
    row = page.locator('[data-condition]').first
    row.locator('[data-rule-source]').select_option('fixed')
    expect(row.locator('[data-rule-value]')).to_be_visible()
    row.locator('[data-rule-metric]').select_option('requests')
    row.locator('[data-rule-op]').select_option('eq')
    row.locator('[data-rule-value]').fill('20')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.all[0]') == {
        'metric': 'requests', 'op': 'eq', 'value': 20}
    page.locator('[data-rule-edit="burst"]').click()
    expect(page.locator('[data-rule-join]')).to_have_count(0)
    links = page.locator('#ops-condition-list > [data-group-children] > [data-rule-block] > .rule-link [data-rule-link]')
    expect(links).to_have_count(1)
    links.first.select_option('or')
    page.locator('#ops-condition-list > .rule-group-actions [data-add-condition]').click()
    expect(page.locator('[data-condition]')).to_have_count(3)
    links.nth(1).select_option('or')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    or_config = page.evaluate('JSON.parse(document.querySelector("[name=config]").value)')
    assert 'all' not in or_config['rules']['burst']
    assert or_config['rules']['burst']['when']['op'] == 'or'
    assert len(or_config['rules']['burst']['when']['args']) == 3
    expect(page.locator('#ops-rule-list')).to_contain_text('또는 (OR)')
    validate_rules(or_config)
    page.locator('[data-rule-edit="burst"]').click()
    expect(links.first).to_have_value('or')
    expect(page.locator('[data-condition]')).to_have_count(3)
    links.nth(1).select_option('and')
    expect(links.first).to_have_value('or')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    per_block = page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.when')
    assert per_block['op'] == 'and' and per_block['args'][0]['op'] == 'or', per_block
    page.locator('[data-rule-edit="burst"]').click()
    page.locator('[data-condition]').nth(2).locator('[data-remove-condition]').click()
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    page.locator('[data-rule-edit="burst"]').click()
    links.first.select_option('and')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    restored = page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst')
    assert len(restored['all']) == 2 and 'when' not in restored
    page.locator('[data-rule-edit="burst"]').click()
    page.locator('#ops-condition-list [data-add-group]').first.click()
    expect(page.locator('[data-rule-group]')).to_have_count(2)
    nested_group = page.locator('[data-rule-group]').nth(1)
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-edit-form [role=status]')).to_contain_text('묶음에는 조건이 2개')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.when') is None
    nested_group.locator('[data-add-condition]').click()
    nested_group.locator('[data-rule-link]').select_option('or')
    nested_group.locator('[data-condition]').first.locator('[data-rule-source]').select_option('fixed')
    nested_group.locator('[data-condition]').first.locator('[data-rule-value]').fill('3')
    nested_group.locator('[data-condition]').nth(1).locator('[data-rule-source]').select_option('fixed')
    nested_group.locator('[data-condition]').nth(1).locator('[data-rule-value]').fill('20')
    page.locator('#ops-rule-edit-form').screenshot(path=str(SRC / '.runtime/rule-nested-desktop.png'))
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'nested rule mobile overflow'
    page.locator('#ops-rule-edit-form').screenshot(path=str(SRC / '.runtime/rule-nested-mobile.png'))
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    grouped = page.evaluate('JSON.parse(document.querySelector("[name=config]").value)')
    assert grouped['rules']['burst']['when']['op'] == 'and'
    assert grouped['rules']['burst']['when']['args'][2]['op'] == 'or'
    validate_rules(grouped)
    expect(page.locator('#ops-rule-list')).to_contain_text('또는 (OR)')
    page.locator('[data-rule-edit="burst"]').click()
    expect(page.locator('[data-rule-group]')).to_have_count(2)
    expect(page.locator('[data-rule-group]').nth(1).locator('[data-rule-link]')).to_have_value('or')
    page.locator('[data-rule-group]').nth(1).locator('[data-condition]').first.locator('[data-rule-value]').fill('4')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    edited_group = page.evaluate('JSON.parse(document.querySelector("[name=config]").value)')
    assert edited_group['rules']['burst']['when']['args'][2]['args'][0]['args'][1]['const'] == 4
    validate_rules(edited_group)
    page.locator('.ops-variable-panel summary').click()
    expect(page.locator('.ops-variable-panel')).to_contain_text('404 응답 수')
    expect(page.locator('.ops-variable-panel')).to_contain_text('지표로 계산하기')
    expect(page.locator('#ops-add-event-variable')).to_have_count(0)
    event_name = 'fixed_status_404_count'
    page.locator('#ops-add-derived-variable').click()
    expect(page.locator('#ops-variable-form')).to_contain_text('계산에 사용할 값')
    assert_product_tone()
    calc_name = 'not_found_rate'
    page.locator('#ops-variable-form [name=variable_name]').fill(calc_name)
    page.locator(f'[data-insert-metric="{event_name}"]').click()
    page.locator('[data-formula-key="÷"]').click()
    page.locator('[data-insert-metric="requests"]').click()
    expect(page.locator('#ops-variable-form [data-variable-preview]')).to_contain_text('404 응답 수 ÷ 요청 수')
    page.locator('#ops-variable-form [data-formula]').fill('requests + fake_metric')
    expect(page.locator('#ops-variable-form [data-formula-feedback]')).to_contain_text('알 수 없는 지표')
    assert_product_tone()
    page.locator('#ops-variable-form [data-formula]').fill(f'({event_name} + requests × 2) ÷ (requests + 1)')
    expect(page.locator('#ops-variable-form [data-formula-feedback]')).to_contain_text('완성')
    assert_product_tone()
    expect(page.locator('#ops-variable-form [data-variable-preview]')).to_contain_text('중첩 계산식')
    page.locator('#ops-variable-form').screenshot(path=str(SRC / '.runtime/rule-derived-variable-form.png'))
    page.locator('#ops-variable-form button[type=submit]').click()
    expression = page.evaluate('(name) => JSON.parse(document.querySelector("[name=config]").value).derived_metrics[name]', calc_name)
    assert expression['op'] == 'div' and expression['args'][0]['args'][1]['op'] == 'mul', expression
    page.locator(f'[data-variable-edit="derived_metrics"][data-name="{calc_name}"]').click()
    expect(page.locator('#ops-variable-form [data-formula]')).to_have_value(f'(({event_name} + (requests × 2)) ÷ (requests + 1))')
    expect(page.locator('#ops-variable-form [name=variable_name]')).to_have_value(calc_name)
    page.locator('#ops-variable-form button[type=submit]').click()
    assert page.evaluate('(name) => JSON.parse(document.querySelector("[name=config]").value).derived_metrics[name]', calc_name) == expression
    page.locator('#ops-add-derived-variable').click()
    page.locator('#ops-variable-form [name=variable_name]').fill(calc_name)
    page.locator('#ops-variable-form [data-formula]').fill('requests + 1')
    expect(page.locator('#ops-variable-form [data-formula-feedback]')).to_contain_text('이미 사용 중')
    page.locator('#ops-variable-form button[type=submit]').click()
    expect(page.locator('#ops-variable-form .rule-edit-actions + [role=status]')).to_contain_text('이미 사용 중')
    assert page.evaluate('(name) => JSON.parse(document.querySelector("[name=config]").value).derived_metrics[name]', calc_name) == expression
    page.locator('[data-variable-cancel]').click()
    page.locator('[data-rule-edit="burst"]').click()
    page.locator('[data-condition]').first.locator('[data-rule-metric]').select_option(calc_name)
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.when.args[0].args[0].metric') == calc_name
    page.locator(f'[data-variable-delete="derived_metrics"][data-name="{calc_name}"]').click()
    expect(page.locator('#ops-variable-status')).to_contain_text('사용 중')
    config = page.evaluate('JSON.parse(document.querySelector("[name=config]").value)')
    validate_rules(config)
    batch = event_batch()
    result = run_replay(batch['events'], api_id=API, actor='alice',
                        normal_starts=batch['normal_starts'], observed_start=batch['observed_start'], config=config)
    assert result['status'] == 'ok', result
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#ops-add-derived-variable').click()
    expect(page.locator('.variable-keypad button').first).to_be_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'mobile horizontal overflow'
    page.locator('#ops-variable-form').screenshot(path=str(SRC / '.runtime/rule-derived-variable-mobile.png'))
    page.locator('[data-variable-cancel]').click()
    page.screenshot(path=str(SRC / '.runtime/rule-editor-check.png'), full_page=True)
    assert not errors, errors
    browser.close()
print('browser rule editor passed')
