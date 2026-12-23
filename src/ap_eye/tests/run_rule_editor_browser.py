"""Optional real-browser check of the admin rule editor; no account or DB writes.

Run from src/: python -m ap_eye.tests.run_rule_editor_browser
Requires Playwright and Chrome. Uses an in-memory form fixture only.
"""
import json
import re
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.analyzers.behavior_rules import run_replay
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_behavior_rules import API
from ap_eye.tests.sample_rules import fixed_rules

SRC = Path(__file__).resolve().parents[2]
# Three fixed-value rules mirror the shape the editor renders (no calibrated baseline/limits).
RULES = validate_rules({
    'version': 1, 'window_seconds': 300, 'event_variables': {}, 'derived_metrics': {},
    'rules': {
        'many_objects': {'enabled': True, 'alert': True,
                         'all': [{'metric': 'distinct_ids', 'op': 'gte', 'value': 10}]},
        'burst': {'enabled': True, 'alert': False,
                  'all': [{'metric': 'requests', 'op': 'gte', 'value': 10},
                          {'metric': 'median_gap_seconds', 'op': 'lte', 'value': 2}]},
        'denials': {'enabled': True, 'alert': True,
                    'all': [{'metric': 'fixed_status_403_count', 'op': 'gte', 'value': 1}]}}})
JS = SRC / 'ap_eye/ops/web/operations.js'
CSS = SRC / 'ap_eye/ops/web/app.css'
# This isolated editor fixture does not load the app.js shell.
EDITOR_PAGE = '<!doctype html><main id="page" class="page"></main>'
MOTION = 'const opsMotionQuery = {matches: true}; function opsMotionEntry() {}'

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel='chrome', headless=True)
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.set_content(EDITOR_PAGE)
    page.add_style_tag(path=str(CSS))
    page.add_script_tag(content=r'''
      const $ = (selector) => document.querySelector(selector);
      const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
      const card = (_title, content) => content;
      const kst = String;
      const api = async () => ({rules_revision: null});
    ''')
    page.add_script_tag(content=MOTION)
    page.add_script_tag(path=str(JS))
    page.evaluate('''() => {
      document.querySelector('#page').innerHTML = opsSecurityStatus({security:{
        evaluated:2, alert_count:1, unavailable:0,
        alerts:[{timestamp:'2026-11-13T00:00:00Z', method:'GET', http_status:200,
                 path:'<script>bad</script>'}]}});
    }''')
    expect(page.locator('#page')).to_contain_text('경로 탐색 시도 1건')
    expect(page.locator('#page')).to_contain_text('취약점 확정이 아닙니다')
    expect(page.locator('#page script')).to_have_count(0)
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'security status mobile overflow'
    page.set_viewport_size({'width': 1280, 'height': 900})
    data = {'rules': RULES, 'rules_revision': None, 'groups': []}
    page.evaluate('''(data) => {
      document.querySelector('#page').innerHTML = opsReplayForm({role:'admin'}, data, true);
      opsBindReplay(data, true);
    }''', data)
    expect(page.locator('#ops-rule-list .rule-row')).to_have_count(3)
    expect(page.locator('#ops-replay [name=normal], #ops-replay [name=observed], #ops-replay [name=group]')).to_have_count(0)
    expect(page.locator('#ops-save-rules')).to_be_enabled()
    informal = re.compile(r'(?:해요|돼요|있어요|없어요|바꿔요|만들어요|눌러요|드려요|좋아요|주세요|하세요|선택하세요|입력하세요|확인하세요|보세요|않아요|거예요|이에요|예요|했어|않아\.)')
    def assert_product_tone():
        text = page.locator('#page').inner_text()
        assert not informal.search(text), informal.findall(text)
    assert_product_tone()
    assert 'JSON' not in page.locator('#page').inner_text()
    page.locator('.ops-variable-panel summary').click()
    page.locator('[data-metric-help="error_ratio"]').first.click()
    expect(page.locator('#ops-metric-dialog')).to_be_visible()
    expect(page.locator('#ops-metric-dialog')).to_contain_text('403·404인 요청 수 ÷ 구간 요청 수')
    expect(page.locator('#ops-metric-dialog')).to_contain_text('집계 범위')
    page.locator('#ops-metric-dialog').screenshot(path=str(SRC / '.runtime/rule-metric-help-desktop.png'))
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'metric help mobile overflow'
    page.locator('#ops-metric-dialog').screenshot(path=str(SRC / '.runtime/rule-metric-help-mobile.png'))
    page.keyboard.press('Escape')
    expect(page.locator('#ops-metric-dialog')).not_to_be_visible()
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.locator('.ops-variable-panel summary').click()
    page.locator('[data-rule-edit="many_objects"]').click()
    expect(page.locator('#ops-rule-edit-form')).to_be_visible()
    scope = page.locator('#ops-rule-edit-form [name=scope_type]')
    expect(scope.locator('option:checked')).to_have_text('공통 시간 구간 (300초)')
    for width in (390, 320):
        page.set_viewport_size({'width': width, 'height': 844})
        assert scope.evaluate('''select => {
            const tools = select.closest('.inventory-tools');
            const style = getComputedStyle(select);
            const ctx = document.createElement('canvas').getContext('2d');
            ctx.font = style.font;
            const textWidth = ctx.measureText(select.selectedOptions[0].text).width;
            const available = select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
            // Reserve 20px for the native dropdown arrow.
            return select.offsetWidth >= tools.clientWidth - 1 && textWidth + 20 <= available;
        }'''), f'rule scope should show its full label at {width}px'
    page.set_viewport_size({'width': 1280, 'height': 900})
    page.locator('#ops-rule-edit-form [name=scope_type]').select_option('last_requests')
    page.locator('#ops-rule-edit-form [name=scope_value]').fill('1')
    page.locator('#ops-rule-edit-form [name=description]').fill('단일 요청 감시')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.many_objects.scope') == {
        'type': 'last_requests', 'count': 1}
    rendered = page.evaluate('''() => opsRuleReplayResult({alert:true, signals:{many_objects:{
      matched:true, observed:{requests:1}, scope:{type:'last_requests', count:1},
      evidence:{requests:1, start:'2026-10-01T00:01:00Z', end:'2026-10-01T00:01:00Z'}}}})''')
    assert '최근 1건' in rendered and '2026-10-01T00:01:00Z' in rendered
    page.locator('[data-rule-edit="many_objects"]').click()
    expect(page.locator('#ops-rule-edit-form [name=scope_type]')).to_have_value('last_requests')
    page.locator('#ops-rule-edit-form [name=scope_type]').select_option('time_window')
    page.locator('#ops-rule-edit-form [name=scope_value]').fill('600')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.many_objects.scope') == {
        'type': 'time_window', 'seconds': 600}
    page.locator('[data-rule-edit="many_objects"]').click()
    page.locator('[data-condition]').first.locator('[data-metric-help-current]').click()
    expect(page.locator('#ops-metric-dialog')).to_contain_text('객체 ID가 식별되지 않으면')
    page.locator('#ops-metric-dialog form button').click()
    expect(page.locator('#ops-metric-dialog')).not_to_be_visible()
    assert_product_tone()
    expect(page.locator('[data-condition]').first.locator('[data-rule-metric] option:checked')).to_have_text('서로 다른 객체 수 (distinct_ids)')
    page.locator('#ops-rule-edit-form [name=description]').fill('여러 객체 연속 조회')
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-list')).to_contain_text('여러 객체 연속 조회')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.many_objects.all[0].metric') == 'distinct_ids'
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
    row.locator('[data-rule-metric]').select_option('requests')
    row = page.locator('[data-condition]').first
    expect(row.locator('[data-rule-value]')).to_be_visible()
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
    expect(page.locator('[data-rule-metric]').last).to_be_focused()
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
    expect(nested_group.locator('[data-rule-metric]')).to_be_focused()
    nested_group.locator('[data-remove-group]').click()
    expect(page.locator('[data-rule-group]')).to_have_count(1)
    expect(links).to_have_count(1)
    page.locator('#ops-condition-list [data-add-group]').first.click()
    page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(page.locator('#ops-rule-edit-form [role=status]')).to_contain_text('묶음에는 조건이 2개')
    assert page.evaluate('JSON.parse(document.querySelector("[name=config]").value).rules.burst.when') is None
    nested_group.locator('[data-add-condition]').click()
    nested_group.locator('[data-rule-link]').select_option('or')
    nested_group.locator('[data-condition]').first.locator('[data-rule-value]').fill('3')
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
    expect(page.locator('#ops-variable-form [data-variable-preview]')).to_contain_text('계산식을 완성하면')
    assert_product_tone()
    page.locator('#ops-variable-form [data-formula]').fill(f'({event_name} + requests × 2) ÷ (requests + 1)')
    expect(page.locator('#ops-variable-form [data-formula-feedback]')).to_contain_text('완성')
    assert_product_tone()
    expect(page.locator('#ops-variable-form [data-variable-preview]')).to_contain_text('중첩 계산식')
    page.locator('#ops-variable-form').screenshot(path=str(SRC / '.runtime/rule-derived-variable-form.png'))
    page.locator('#ops-variable-form button[type=submit]').click()
    expression = page.evaluate('(name) => JSON.parse(document.querySelector("[name=config]").value).derived_metrics[name]', calc_name)
    assert expression['op'] == 'div' and expression['args'][0]['args'][1]['op'] == 'mul', expression
    page.locator(f'[data-metric-help="{calc_name}"]').click()
    expect(page.locator('#ops-metric-dialog')).to_contain_text('fixed_status_404_count')
    expect(page.locator('#ops-metric-dialog')).to_contain_text('나누는 값이 0')
    page.keyboard.press('Escape')
    page.locator(f'[data-variable-edit="derived_metrics"][data-name="{calc_name}"]').click()
    expect(page.locator('#ops-variable-form [data-formula]')).to_have_value(f'(({event_name} + (requests × 2)) ÷ (requests + 1))')
    expect(page.locator('#ops-variable-form [name=variable_name]')).to_have_value(calc_name)
    page.locator('#ops-variable-form button[type=submit]').click()
    assert page.evaluate('(name) => JSON.parse(document.querySelector("[name=config]").value).derived_metrics[name]', calc_name) == expression
    page.locator('#ops-add-derived-variable').click()
    page.locator('#ops-variable-form [name=variable_name]').fill(calc_name)
    page.locator('#ops-variable-form [data-formula]').fill('requests + 1')
    expect(page.locator('#ops-variable-form [data-variable-preview]')).to_contain_text('계산식을 완성하면')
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
                        observed_start=batch['observed_start'], config=config)
    assert result['status'] == 'ok', result
    page.set_viewport_size({'width': 390, 'height': 844})
    page.locator('#ops-add-derived-variable').click()
    expect(page.locator('.variable-keypad button').first).to_be_visible()
    for width in (320, 390):
        page.set_viewport_size({'width': width, 'height': 844})
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), 'mobile horizontal overflow'
        assert page.locator('#ops-variable-form').evaluate('''form => {
            const targets = [...form.querySelectorAll('button')].filter(el => el.getClientRects().length)
                .map(el => el.getBoundingClientRect());
            return targets.every((a, i) => a.width >= 48 && a.height >= 48 && targets.slice(i + 1).every(b =>
                Math.max(a.left - b.right, b.left - a.right, a.top - b.bottom, b.top - a.bottom) >= 8));
        }'''), f'variable editor button size or spacing at {width}px'
    page.locator('#ops-variable-form').screenshot(path=str(SRC / '.runtime/rule-derived-variable-mobile.png'))
    page.locator('[data-variable-cancel]').click()
    page.screenshot(path=str(SRC / '.runtime/rule-editor-check.png'), full_page=True)
    assert not errors, errors

    saved_page = browser.new_page(viewport={'width': 1280, 'height': 900})
    saved_errors = []
    saved_page.on('pageerror', lambda error: saved_errors.append(str(error)))
    saved_page.set_content(EDITOR_PAGE)
    saved_page.add_script_tag(content=r'''
      const $ = (selector) => document.querySelector(selector);
      const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
      const card = (_title, content) => content;
      const kst = String;
      const api = async () => window.freshRules;
      window.applyRequests = [];
      window.deferApply = false;
      window.mockPost = async (path, body) => {
        if (path === '/api/analyzers/rules/apply') {
          window.applyRequests.push(body);
          if (window.deferApply) await new Promise(resolve => { window.releaseApply = resolve; });
          const id = 'saved-revision-' + window.applyRequests.length;
          window.freshRules = {rules_revision: id, rules: body.config,
            rule_history: [{at: '2026-11-03T00:00:00Z', username: 'root', payload: {config: body.config}}]};
          return {id};
        }
        throw new Error('unexpected path ' + path);
      };
    ''')
    saved_page.add_script_tag(content=MOTION)
    saved_page.add_script_tag(path=str(JS))
    saved_page.evaluate('(() => { opsPost = window.mockPost; })()')
    saved_page.evaluate('''(rules) => {
      window.ruleData = {rules, rules_revision: 'initial-revision', groups: []};
      document.querySelector('#page').innerHTML = '<div id="ops-loaded-backup">아직 적용되지 않았습니다</div>'
        + opsReplayForm({role: 'admin'}, ruleData, true) + '<div id="ops-rule-history"></div>';
      opsBindReplay(ruleData, true);
    }''', RULES)
    saved_page.locator('[data-rule-edit="burst"]').click()
    saved_page.locator('#ops-rule-edit-form [name=description]').fill('저장한 급증 규칙')
    saved_page.locator('#ops-rule-edit-form button[type=submit]').click()
    expect(saved_page.locator('#ops-save-rules')).to_be_enabled()
    saved_page.locator('#ops-save-rules').click()
    expect(saved_page.locator('#ops-save-rules')).to_have_text('규칙 적용')
    expect(saved_page.locator('#ops-rule-apply-confirm')).to_be_visible()
    expect(saved_page.locator('#ops-rule-apply-confirm')).to_contain_text('수정: burst')
    assert saved_page.evaluate('applyRequests.length') == 0
    saved_page.locator('#ops-cancel-rule-apply').click()
    expect(saved_page.locator('#ops-rule-apply-confirm')).to_be_hidden()
    assert saved_page.evaluate('applyRequests.length') == 0
    saved_page.locator('#ops-save-rules').click()
    saved_page.locator('#ops-confirm-rule-apply').click()
    expect(saved_page.locator('#ops-replay-status')).to_contain_text('규칙을 적용')
    expect(saved_page.locator('#ops-rule-list')).to_contain_text('저장한 급증 규칙')
    expect(saved_page.locator('#ops-rule-changes')).not_to_contain_text('수정: burst')
    expect(saved_page.locator('#ops-rule-current-revision')).to_have_text('saved-revision-1')
    expect(saved_page.locator('#ops-rule-history')).to_contain_text('저장한 급증 규칙')
    expect(saved_page.locator('#ops-loaded-backup')).to_have_count(0)
    assert saved_page.evaluate('ruleData.rules_revision') == 'saved-revision-1'
    assert saved_page.evaluate('applyRequests[0].rules_revision') == 'initial-revision'
    assert saved_page.evaluate('applyRequests[0].normal_starts') is None
    saved_page.locator('#ops-save-rules').click()
    assert saved_page.evaluate('applyRequests.length') == 1
    saved_page.evaluate('window.deferApply = true')
    saved_page.locator('#ops-confirm-rule-apply').click()
    expect(saved_page.locator('#ops-cancel-rule-apply')).to_be_disabled()
    expect(saved_page.locator('#ops-save-rules')).to_be_disabled()
    assert saved_page.evaluate('applyRequests.length') == 2
    saved_page.evaluate('window.releaseApply()')
    expect(saved_page.locator('#ops-replay-status')).to_contain_text('규칙을 적용')
    assert saved_page.evaluate('applyRequests.length') == 2
    assert saved_page.evaluate('applyRequests[1].rules_revision') == 'saved-revision-1'
    assert saved_page.evaluate('applyRequests[1].config.rules.burst.description') == '저장한 급증 규칙'
    assert not saved_errors, saved_errors

    # Rule creation regressions: repeated blank IDs, draft preservation, nested new rule, failed saves.
    create_page = browser.new_page(viewport={'width': 1280, 'height': 900})
    create_errors = []
    create_page.on('pageerror', lambda error: create_errors.append(str(error)))
    create_page.set_content(EDITOR_PAGE)
    create_page.add_script_tag(content=r'''
      const $ = (selector) => document.querySelector(selector);
      const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
        ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
      const card = (_title, content) => content;
      const kst = String;
      window.freshRules = {rules_revision: 'r0', rules: null, rule_history: []};
      window.applyRequests = [];
      window.nextFailure = null;
      const failure = () => { const f = window.nextFailure; window.nextFailure = null; return f; };
      const api = async () => window.freshRules;
      window.mockPost = async (path, body) => {
        window.applyRequests.push(body);
        const fail = failure();
        if (fail && fail.status) throw new Error(fail.message);
        const id = fail && fail.mismatch ? 'other' : 'r' + window.applyRequests.length;
        window.freshRules = {rules_revision: fail && fail.mismatch ? 'unexpected' : id, rules: body.config, rule_history: []};
        return {id};
      };
    ''')
    create_page.add_script_tag(content=MOTION)
    create_page.add_script_tag(path=str(JS))
    create_page.evaluate('(() => { opsPost = window.mockPost; })()')
    create_page.evaluate('''(rules) => {
      freshRules.rules = rules;
      window.ruleData = {rules, rules_revision: 'r0', groups: []};
      document.querySelector('#page').innerHTML = opsReplayForm({role: 'admin'}, ruleData, true) + '<div id="ops-rule-history"></div>';
      opsBindReplay(ruleData, true);
    }''', RULES)
    cfg = 'JSON.parse(document.querySelector("[name=config]").value)'
    def make_blank(description, value='3'):
        create_page.locator('#ops-rule-template').select_option('__blank__')
        create_page.locator('#ops-add-rule').click()
        expect(create_page.locator('#ops-rule-edit-form')).to_be_visible()
        create_page.locator('#ops-rule-edit-form [name=description]').fill(description)
        create_page.locator('#ops-rule-edit-form [data-rule-value]').fill(value)
        create_page.locator('#ops-rule-edit-form button[type=submit]').click()
    # (1) blank ID twice in a row must yield rule_1 then rule_2, with no duplicate error.
    make_blank('첫 규칙')
    expect(create_page.locator('#ops-rule-list .rule-row')).to_have_count(4)
    make_blank('둘째 규칙')
    expect(create_page.locator('#ops-rule-list .rule-row')).to_have_count(5)
    names = create_page.evaluate(f'Object.keys({cfg}.rules)')
    assert 'rule_1' in names and 'rule_2' in names, names
    # (2) an edit click while a new-rule form is open must not discard that unsaved form.
    create_page.locator('#ops-rule-template').select_option('__blank__')
    create_page.locator('#ops-add-rule').click()
    create_page.locator('#ops-rule-edit-form [name=description]').fill('보존할 초안')
    create_page.locator('[data-rule-edit="burst"]').click()
    expect(create_page.locator('#ops-rule-edit-form')).to_have_attribute('data-name', 'rule_3')
    expect(create_page.locator('#ops-rule-edit-form [name=description]')).to_have_value('보존할 초안')
    expect(create_page.locator('#ops-replay-status')).to_contain_text('먼저 반영')
    # (3) nested group on a new blank rule serialises and validates.
    create_page.locator('#ops-condition-list [data-add-group]').first.click()
    group = create_page.locator('[data-rule-group]').nth(1)
    group.locator('[data-add-condition]').click()
    group.locator('[data-rule-link]').select_option('or')
    group.locator('[data-condition]').first.locator('[data-rule-value]').fill('4')
    group.locator('[data-condition]').nth(1).locator('[data-rule-value]').fill('5')
    create_page.locator('#ops-rule-edit-form [data-rule-value]').first.fill('3')
    create_page.locator('#ops-rule-edit-form button[type=submit]').click()
    nested = create_page.evaluate(f'{cfg}')
    assert nested['rules']['rule_3']['enabled'] is False
    assert nested['rules']['rule_3']['when']['args'][1]['op'] == 'or', nested['rules']['rule_3']
    validate_rules(nested)
    # (4) failed saves keep the draft and show the error; no request is made before confirmation.
    assert create_page.evaluate('applyRequests.length') == 0
    for failure_case, text in (({'status': 400, 'message': '규칙 검증 실패'}, '규칙 검증 실패'),
                               ({'status': 409, 'message': '규칙이 이미 변경됨'}, '이미 변경'),
                               ({'mismatch': True}, '저장 후 버전')):
        create_page.evaluate('(f) => { window.nextFailure = f; }', failure_case)
        create_page.locator('#ops-save-rules').click()
        create_page.locator('#ops-confirm-rule-apply').click()
        expect(create_page.locator('#ops-replay-status')).to_contain_text(text)
        expect(create_page.locator('#ops-rule-list .rule-row')).to_have_count(6)
        assert create_page.evaluate(f'{cfg}.rules.rule_3') is not None
        assert create_page.evaluate('ruleData.rules_revision') == 'r0'
    assert create_page.evaluate('applyRequests.length') == 3
    create_page.locator('#ops-save-rules').click()
    create_page.locator('#ops-confirm-rule-apply').click()
    expect(create_page.locator('#ops-replay-status')).to_contain_text('규칙을 적용')
    assert create_page.evaluate('applyRequests[3].config.rules.rule_3.enabled') is False
    assert not create_errors, create_errors
    browser.close()
print('browser rule editor passed')
