import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

const initial = {version: 1, window_seconds: 300, min_normal_windows: 8,
  event_variables: {}, derived_metrics: {}, limits: {requests_high: {metric: 'requests', quantile: .95}},
  rules: {old: {enabled: true, alert: false, all: [{metric: 'requests', op: 'gt', limit: 'requests_high'}]}}};
assert.doesNotMatch(code, /opsBaselineForm|opsBindBaseline|id=\\"ops-baseline\\"/);
const observedOnly = {status: 'disabled', alert: null, signals: {},
  observed_variables: {recent_requests: {value: 2, window_seconds: 300},
    recent_errors: {value: 0, window_seconds: 300}}};
const observedEvidence = context.opsAnalysisEvidence(observedOnly);
assert.match(observedEvidence, /recent_requests/);
assert.match(observedEvidence, /300초/);
assert.match(observedEvidence, /recent_errors/);
assert.doesNotMatch(observedEvidence, /정상 기준/);
const observedCard = context.opsResults([{id: 'fixture', at: '2026-11-01T00:00:00Z', username: 'fixture',
  payload: {result: {api_id: 'GET /api', ...observedOnly}, origin: 'import_window'}}], 'analysis', {role: 'viewer'});
assert.match(observedCard, /관측 전용/);
assert.doesNotMatch(observedCard, /알림 없음/);
const builtins = ['requests', 'distinct_ids', 'distinct_ratio', 'median_gap_seconds', 'error_ratio',
  'fixed_status_401_count', 'fixed_status_403_count', 'fixed_status_404_count', 'fixed_status_5xx_count',
  'fixed_missing_object_id_count', 'fixed_distinct_status_count', 'fixed_request_span_seconds',
  'fixed_avg_status', 'fixed_min_status', 'fixed_max_status'];
assert.deepEqual([...vm.runInContext('Object.keys(opsMetricNames)', context)].sort(), [...builtins].sort());
assert.deepEqual([...vm.runInContext('Object.keys(opsBuiltinHelp)', context)].sort(), [...builtins].sort());
for (const name of builtins) {
  const help = context.opsMetricHelp(initial, name);
  assert.match(help, /계산|집계/);
  assert.match(help, /단위/);
  assert.match(help, /자료 부족/);
  assert.match(help, /API|요청자/);
}
assert.match(context.opsMetricHelp(initial, 'error_ratio'), /403·404.*÷.*요청 수/);
assert.match(context.opsMetricHelp(initial, 'distinct_ids'), /객체 ID.*식별되지 않으면.*유보/);
assert.match(context.opsMetricHelp(initial, 'median_gap_seconds'), /요청.*1건.*유보/);
assert.match(context.opsMetricHelp(initial, 'fixed_missing_object_id_count'), /객체 ID.*없는 요청/);
const withCustomHelp = JSON.parse(JSON.stringify(initial));
withCustomHelp.event_variables.missing_ids = {aggregate:'count_if', field:'record_id', compare:'eq', value:null};
withCustomHelp.derived_metrics.missing_rate = {op:'div', args:[{metric:'missing_ids'}, {metric:'requests'}]};
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_ids'), /객체 ID가 없는 요청/);
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_rate'), /missing_ids.*÷.*requests/);
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_rate'), /0.*유보/);
withCustomHelp.event_variables.hostile = {aggregate:'count_if', field:'actor', compare:'eq', value:'<img src=x onerror=alert(1)>'};
assert.doesNotMatch(context.opsMetricHelp(withCustomHelp, 'hostile'), /<img/);
assert.match(context.opsMetricHelp(withCustomHelp, 'hostile'), /&lt;img/);
assert.match(context.opsVariableList(initial, true), /data-metric-help="error_ratio"/);
assert.match(context.opsVariableList(withCustomHelp, true), /data-metric-help="missing_rate"/);
const withTimedCount = context.opsEventVariableUpdate(initial, 'last_five_minutes',
  {aggregate:'count', window_seconds:300});
assert.equal(withTimedCount.event_variables.last_five_minutes.window_seconds, 300);
assert.throws(() => context.opsEventVariableUpdate(initial, 'bad_window',
  {aggregate:'count', window_seconds:0}), /관측 기간/);
assert.match(context.opsVariableList(withTimedCount, true), /5분/);
assert.match(context.opsMetricHelp(withTimedCount, 'last_five_minutes'), /최근 5분.*집계/);
assert.match(context.opsReplayForm({role:'admin'}, {rules:initial, rules_revision:null}, true), /id="ops-add-event-variable"/);
assert.match(context.opsEventMetricForm(initial), /name="window_minutes"/);
assert.match(context.opsEventMetricForm(withTimedCount, 'last_five_minutes'), /value="5"/);
const added = context.opsRuleEditorAdd(initial, 'new_burst', 'old');
assert.deepEqual(Object.keys(added.rules), ['old', 'new_burst']);
assert.notEqual(added.rules.old, added.rules.new_burst);
added.rules.new_burst.alert = true;
assert.equal(initial.rules.old.alert, false);
const withPurpose = JSON.parse(JSON.stringify(initial));
withPurpose.rules.old.description = '원본 규칙 설명';
assert.notEqual(context.opsRuleEditorAdd(withPurpose, 'new_copy', 'old').rules.new_copy.description, '원본 규칙 설명');
assert.throws(() => context.opsRuleEditorAdd(initial, 'old', 'old'), /이미/);
assert.throws(() => context.opsRuleEditorAdd(initial, 'invalid name', 'old'), /이름/);
const blank = context.opsRuleEditorAdd(initial, 'fresh', '__blank__');
assert.equal(blank.rules.fresh.enabled, false);
assert.equal(blank.rules.fresh.alert, false);
assert.equal(blank.rules.fresh.all[0].metric, 'requests');
assert.equal(blank.rules.fresh.all[0].value, null);
const filledBlank = context.opsRuleEditorUpdate(blank, 'fresh', {
  description: '새로 만든 감시 규칙', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'gte', source: 'fixed', value: 10}]});
assert.equal(filledBlank.rules.fresh.all[0].value, 10);
const deleted = context.opsRuleEditorDelete(added, 'new_burst');
assert.deepEqual(Object.keys(deleted.rules), ['old']);
assert.deepEqual(Object.keys(added.rules), ['old', 'new_burst']);
assert.match(context.opsRuleChanges(added, deleted), /삭제.*new_burst/);
const reordered = JSON.parse(JSON.stringify(initial, (_key, value) =>
  value && !Array.isArray(value) && typeof value === 'object'
    ? Object.fromEntries(Object.entries(value).reverse()) : value));
assert.equal(context.opsRuleChanges(initial, reordered),
  '추가: 없음 · 수정: 없음 · 삭제: 없음 · 기준값·변수·구간 설정: 동일');
const sameConfig = vm.runInContext('opsSameConfig', context);
assert.equal(sameConfig(initial, reordered), true);
assert.equal(sameConfig(initial, {...reordered, version: 2}), false);
assert.throws(() => context.opsRuleEditorDelete(initial, 'old'), /마지막|최소/);
assert.match(context.opsRuleList(added, true), /data-rule-delete="new_burst"/);
const html = context.opsReplayForm({role: 'admin'}, {
  groups: [{api_id: 'GET /records/{id}', actor: 'anon', requests: 2}], rules: initial,
  rules_revision: null
}, true);
assert.match(html, /id="ops-add-rule"/);
assert.match(html, /value="__blank__"/);
assert.match(html, /id="ops-rule-changes"/);
assert.match(html, /현재 적용 규칙/);
assert.match(html, /id="ops-rule-list"/);
assert.doesNotMatch(html, /평소 트래픽 기준|검증할 트래픽|name="normal"|name="observed"|name="group"/);
assert.match(html, /id="ops-save-rules"[^>]*>규칙 적용/);
assert.match(html, /id="ops-rule-apply-confirm"[^>]*hidden/);
assert.match(html, /id="ops-confirm-rule-apply"[^>]*>적용 확인/);
assert.match(html, /id="ops-cancel-rule-apply"[^>]*>취소/);
assert.doesNotMatch(html, /id="ops-save-rules"[^>]*disabled/);
assert.match(html, /data-rule-edit="old"/);
assert.match(html, /요청 수/);
assert.doesNotMatch(html, /JSON|<textarea name="config"/);
const importedResult = context.opsResults([{id: 'window-1', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'import_window', source_name: 'actual-api', start: '2026-11-02T00:00:00Z',
  state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: true, signals: {}}
}}], 'analysis', {role: 'viewer'});
assert.match(importedResult, /수집 반영 시 평가/);
assert.match(importedResult, /actual-api/);
const autoResult = context.opsResults([{id: 'window-2', at: '2026-11-02T00:00:00Z', username: 'gateway-worker', payload: {
  origin: 'auto_window', source_name: 'trusted-gateway', start: '2026-11-02T00:00:00Z',
  state: 'open', result: {api_id: 'GET /records/{id}', status: 'insufficient_baseline', alert: null}
}}], 'analysis', {role: 'viewer'});
assert.match(autoResult, /자동 수집 평가/);
assert.match(autoResult, /평가 유보/);
const partiallyKnown = context.opsRuleReplayResult({status:'ok', alert:true, signals:{
  server_error: {matched:true, observed:{fixed_status_5xx_count:1}, limits:{}},
  gap_needed: {matched:null, observed:{}, limits:{}}
}});
assert.match(partiallyKnown, /server_error<\/strong><span>조건 일치/);
assert.match(partiallyKnown, /gap_needed<\/strong><span>판정 유보/);
assert.doesNotMatch(partiallyKnown, /gap_needed<\/strong><span>조건 미일치/);
const inputStatus = vm.runInContext('opsInputStatus', context);
const waiting = inputStatus({environment:'test', input:{spec:null, traffic:null}, ingest:{state:'gap', source_name:'trusted-gateway', failed:1}});
assert.match(waiting, /로그 누락·자동 수집 중단/);
assert.doesNotMatch(waiting, /자동 수집 중<\/span>/);
const running = inputStatus({environment:'test', input:{spec:null, traffic:{payload:{source_name:'trusted-gateway', received:2, parsed:2, failed:0, analyzable:2, events_retained:2, last_seen:'2026-11-03T01:00:00Z'}}}, ingest:{state:'running', source_name:'trusted-gateway', received:8, parsed:7, failed:1}});
assert.match(running, /data-input-count="received">8줄/);
assert.match(running, /data-input-count="parsed">7건/);
assert.match(running, /data-input-count="failed">1줄/);
assert.match(running, /보존된 분석용 입력/);
assert.match(running, /data-input-count="analyzable">2건/);
const deferred = context.opsResults([{id: 'window-2', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'import_window', state: 'open', result: {api_id: 'GET /records/{id}', status: 'insufficient_data', alert: null, reason: 'window coverage unconfirmed'}
}}], 'analysis', {role: 'viewer'});
assert.match(deferred, /구간 완결성 미확인/);
assert.doesNotMatch(deferred, /알림 없음/);
const automatic = context.opsResults([{id: 'window-3', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'auto_window', state: 'open', result: {api_id: 'GET /records/{id}', status: 'insufficient_data', alert: null}
}}], 'analysis', {role: 'viewer'});
assert.match(automatic, /자동 수집 평가/);
assert.doesNotMatch(automatic, /수동 검증/);
const manual = context.opsResults([{id: 'replay-1', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'manual_replay', state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: false}
}}], 'analysis', {role: 'viewer'});
assert.match(manual, /수동 재생 검증/);
assert.match(manual, /알림 없음/);
const unknownOrigin = context.opsResults([{id: 'legacy-1', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: false}
}}], 'analysis', {role: 'viewer'});
assert.match(unknownOrigin, /출처 미기록/);
const explained = context.opsResults([{id: 'replay-2', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'manual_replay', state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 1}, limits: {}}}},
  rule_info: {server_error: {enabled: true, alert: true, description: '서버 오류 관측', all: [
    {metric: 'fixed_status_5xx_count', op: 'gte', value: 1}]}}
}}], 'analysis', {role: 'analyst'}, [], {});
assert.match(explained, /서버 오류 관측/);
assert.match(explained, /LLM 상세 분석/);
const navigation = fs.readFileSync(new URL('../ops/web/index.html', import.meta.url), 'utf8');
assert.doesNotMatch(navigation, /href="\/analyzers\/backups"/);
assert.match(fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8'), /backup-shortcut/);
const emptyHtml = context.opsReplayForm({role: 'admin'}, {groups: [], rules: initial, rules_revision: null}, true);
assert.match(emptyHtml, /id="ops-save-rules"[^>]*>규칙 적용/);
assert.doesNotMatch(emptyHtml, /type="submit" disabled/);
assert.doesNotMatch(context.opsRuleList(initial, false, false), /id="ops-rule-list"/);
const backupRows = context.opsBackupRows([{id: 'abc', filename: 'rules_2026-11-02_153000_abcd1234.json',
  at: '2026-11-02T06:30:00Z', username: '<admin>', source_revision: null}]);
assert.match(backupRows, /파일 다운로드/);
assert.match(backupRows, /data-backup-load="abc"/);
assert.match(backupRows, /data-backup-delete="abc"/);
assert.doesNotMatch(backupRows, /<admin>/);
const staged = new Map();
context.sessionStorage = {
  getItem: (key) => staged.get(key) || null,
  setItem: (key, value) => staged.set(key, value),
  removeItem: (key) => staged.delete(key)
};
const stagedRules = JSON.parse(JSON.stringify(initial));
stagedRules.rules.old.alert = true;
context.sessionStorage.setItem('ops-rule-backup-draft', JSON.stringify({config: stagedRules, rules_revision: null}));
const imported = context.opsTakeBackupDraft({rules_revision: null});
assert.equal(imported.draft.rules.old.alert, true);
assert.equal(context.sessionStorage.getItem('ops-rule-backup-draft'), null);
assert.match(context.opsRuleChanges(initial, imported.draft), /수정: old/);
context.sessionStorage.setItem('ops-rule-backup-draft', JSON.stringify({config: stagedRules, rules_revision: 'old'}));
const staleImport = context.opsTakeBackupDraft({rules_revision: 'changed'});
assert.equal(staleImport.draft, null);
assert.match(staleImport.notice, /버전/);
const edited = context.opsRuleEditorUpdate(initial, 'old', {
  description: '요청 급증 감시', enabled: true, alert: true,
  conditions: [{limit: 'requests_high', op: 'lt'}]
});
assert.equal(edited.rules.old.description, '요청 급증 감시');
assert.equal(edited.rules.old.all[0].metric, 'requests');
assert.equal(edited.rules.old.all[0].op, 'lt');
assert.equal(initial.rules.old.alert, false);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: ' ', enabled: true, alert: true, conditions: [{limit: 'requests_high', op: 'gt'}]
}), /설명/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: 'ok', enabled: true, alert: true, conditions: []
}), /조건/);
const editHtml = context.opsRuleEditForm(initial, 'old');
assert.match(editHtml, /규칙 설명/);
assert.match(editHtml, /data-limit="requests_high"/);
assert.match(editHtml, /요청 수 \(requests\)/);
assert.match(editHtml, /요청 수 \(requests\).*95백분위/);
assert.doesNotMatch(editHtml, /새 기준 만들기|__new__/);
assert.match(editHtml, /data-quantile/);
assert.match(editHtml, /data-add-condition/);
assert.match(editHtml, /data-metric-help-current/);
assert.doesNotMatch(editHtml, /전체 조건 결합|name="join"/);
const orConditions = [
  {metric: 'requests', op: 'gt', source: 'normal', limit: 'requests_high', quantile: 95},
  {metric: 'requests', op: 'lt', source: 'fixed', value: 3}
];
const withOr = context.opsRuleEditorUpdate(initial, 'old', {
  description: '둘 중 하나 감시', enabled: true, alert: true, join: 'or', conditions: orConditions
});
assert.equal(withOr.rules.old.all, undefined);
assert.equal(withOr.rules.old.when.op, 'or');
assert.equal(withOr.rules.old.when.args.length, 2);
assert.equal(withOr.rules.old.when.args[0].args[0].metric, 'requests');
assert.equal(withOr.rules.old.when.args[0].args[1].limit, 'requests_high');
assert.equal(withOr.rules.old.when.args[1].args[1].const, 3);
assert.match(context.opsRuleList(withOr, true), /또는 \(OR\)/);
const orHtml = context.opsRuleEditForm(withOr, 'old');
assert.match(orHtml, /data-rule-link[\s\S]*value="or" selected/);
assert.doesNotMatch(orHtml, /모두 만족|전체 조건 결합/);
assert.equal((orHtml.match(/data-condition/g) || []).length, 2);
assert.doesNotMatch(orHtml, /별도 검토 필요/);
const preservedOr = context.opsRuleEditorUpdate(withOr, 'old', {
  description: '수정된 OR', enabled: true, alert: true, conditions: orConditions
});
assert.equal(preservedOr.rules.old.when.op, 'or');
const convertedAnd = context.opsRuleEditorUpdate(withOr, 'old', {
  description: 'AND로 전환', enabled: true, alert: true, join: 'and', conditions: orConditions
});
assert.equal(convertedAnd.rules.old.when, undefined);
assert.equal(convertedAnd.rules.old.all.length, 2);
assert.match(context.opsRuleList(convertedAnd, true), /그리고 \(AND\)/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '잘못된 OR', enabled: true, alert: true, join: 'or', conditions: orConditions.slice(0, 1)
}), /OR.*2개/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '잘못된 결합', enabled: true, alert: true, join: 'xor', conditions: orConditions
}), /결합/);
// (A OR B) AND C cannot be expressed by one flat rule-wide join.
const mixedTree = {join: 'and', children: [
  {join: 'or', children: orConditions},
  {metric: 'requests', op: 'gte', source: 'fixed', value: 10}
]};
const mixed = context.opsRuleEditorUpdate(initial, 'old', {
  description: '혼합 조건', enabled: true, alert: true, tree: mixedTree
});
assert.equal(mixed.rules.old.when.op, 'and');
assert.equal(mixed.rules.old.when.args[0].op, 'or');
assert.equal(mixed.rules.old.when.args[1].args[1].const, 10);
assert.match(context.opsRuleList(mixed, true), /\(.*또는 \(OR\).*\).*그리고 \(AND\)/);
const mixedHtml = context.opsRuleEditForm(mixed, 'old');
assert.match(mixedHtml, /data-add-group/);
assert.equal((mixedHtml.match(/data-rule-group/g) || []).length, 2);
assert.doesNotMatch(mixedHtml, /별도 검토 필요/);
const changedMixed = context.opsRuleEditorUpdate(mixed, 'old', {
  description: '다시 편집', enabled: true, alert: true, tree: mixedTree
});
assert.equal(JSON.stringify(changedMixed.rules.old.when), JSON.stringify(mixed.rules.old.when));
const perBlock = context.opsRuleEditorUpdate(initial, 'old', {
  description: '블록별 연결', enabled: true, alert: true,
  tree: {join:'and', children:[orConditions[0], {...orConditions[1], link:'or'},
    {...orConditions[1], value: 10, link:'and'}]}
});
assert.equal(perBlock.rules.old.when.op, 'and');
assert.equal(perBlock.rules.old.when.args[0].op, 'or');
assert.equal(perBlock.rules.old.when.args[1].args[1].const, 10);
assert.match(context.opsRuleList(perBlock, true), /또는 \(OR\).*그리고 \(AND\)/);
assert.doesNotMatch(context.opsRuleEditForm(perBlock, 'old'), /전체 조건 결합/);
const alternating = context.opsRuleEditorUpdate(initial, 'old', {
  description: '블록별 연결 보존', enabled: true, alert: true,
  tree: {join: 'and', children: Array.from({length: 9}, (_, index) => ({
    metric: 'requests', op: 'gt', source: 'fixed', value: index,
    ...(index ? {link: index % 2 ? 'or' : 'and'} : {})
  }))}
});
assert.equal((context.opsRuleEditForm(alternating, 'old').match(/data-condition/g) || []).length, 9);
const inverse = context.opsRuleEditorUpdate(initial, 'old', {
  description: '반대 중첩', enabled: true, alert: true,
  tree: {join:'or', children:[{join:'and', children:orConditions}, orConditions[1]]}
});
assert.equal(inverse.rules.old.when.op, 'or');
assert.equal(inverse.rules.old.when.args[0].op, 'and');
assert.match(context.opsRuleEditForm(inverse, 'old'), /data-rule-group/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '중첩 조건 없음', enabled: true, alert: true,
  tree: {join:'and', children:[]}
}), /조건|묶음/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '빈 하위 묶음', enabled: true, alert: true,
  tree: {join:'and', children:[{join:'or', children:orConditions.slice(0, 1)}, orConditions[1]]}
}), /묶음.*2개/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '잘못된 중첩', enabled: true, alert: true,
  tree: {join:'xor', children:orConditions}
}), /결합/);
const nested = JSON.parse(JSON.stringify(initial));
nested.rules.old = {enabled: true, alert: true, when: {op: 'or', args: [
  {op: 'gt', args: [{metric: 'requests'}, {const: 2}]},
  {op: 'not', args: [{op: 'lt', args: [{metric: 'requests'}, {const: 1}]}]}
]}};
assert.doesNotMatch(context.opsRuleEditForm(nested, 'old'), /name="join"/);
assert.match(context.opsRuleEditForm(nested, 'old'), /복합 조건/);
assert.equal(JSON.stringify(context.opsRuleEditorUpdate(nested, 'old', {
  description: '설명만 변경', enabled: true, alert: true
}).rules.old.when), JSON.stringify(nested.rules.old.when));
const calibrated = context.opsRuleEditorUpdate(initial, 'old', {
  description: '요청 급증 감시', enabled: true, alert: true,
  conditions: [{limit: 'requests_high', op: 'gt', quantile: 90}]
});
assert.equal(calibrated.limits.requests_high.quantile, .9);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: 'ok', enabled: true, alert: true,
  conditions: [{limit: 'requests_high', op: 'gt', quantile: 100}]
}), /백분위/);
const withVariables = JSON.parse(JSON.stringify(initial));
withVariables.event_variables.not_found = {aggregate: 'count_if', field: 'status', compare: 'eq', value: 404};
withVariables.derived_metrics.not_found_rate = {op: 'div', args: [{metric: 'not_found'}, {metric: 'requests'}]};
const fixed = context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '오류 비율 확인', enabled: true, alert: true,
  conditions: [{metric: 'not_found_rate', op: 'gte', source: 'fixed', value: .2},
    {metric: 'requests', op: 'eq', source: 'fixed', value: 20}]
});
assert.equal(fixed.rules.old.all[0].metric, 'not_found_rate');
assert.equal(fixed.rules.old.all[0].op, 'gte');
assert.equal(fixed.rules.old.all[0].value, .2);
assert.equal(fixed.rules.old.all[1].value, 20);
assert.match(context.opsRuleEditForm(fixed, 'old'), /not_found_rate/);
assert.match(context.opsRuleEditForm(fixed, 'old'), /value="gte" selected/);
assert.match(context.opsRuleConditionEditor(withVariables, {metric: 'not_found_rate', op: 'lte', value: .2}), /value="normal" disabled/);
assert.throws(() => context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '오류 비율 확인', enabled: true, alert: true,
  conditions: [{metric: 'not_found_rate', op: 'lte', source: 'normal', quantile: 90}]
}), /기존 평소 기준|평소 기준이 없/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: '별도 기준', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'gt', source: 'normal', limit: '__new__', quantile: 80}]
}), /기존 평소 기준|평소 기준이 없/);
assert.equal(initial.limits.requests_high.quantile, .95);
assert.throws(() => context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '오류 비율 확인', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'eq', source: 'fixed', value: Infinity}]
}), /고정값/);
assert.throws(() => context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '오류 비율 확인', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'ne', source: 'fixed', value: 0}]
}), /조건/);
const eventDefined = context.opsEventVariableUpdate(initial, 'not_found', {
  aggregate: 'count_if', field: 'status', compare: 'eq', value: 404});
assert.equal(eventDefined.event_variables.not_found.value, 404);
assert.deepEqual(Object.keys(initial.event_variables), []);
assert.throws(() => context.opsEventVariableUpdate(initial, 'actor', {aggregate: 'count'}), /이름/);
assert.throws(() => context.opsEventVariableUpdate(initial, 'bad_field', {
  aggregate: 'distinct', field: 'authorization'}), /필드/);
assert.throws(() => context.opsEventVariableUpdate(initial, 'bad_compare', {
  aggregate: 'count_if', field: 'record_id', compare: 'gte', value: 1}), /비교/);
assert.throws(() => context.opsEventVariableUpdate(initial, 'bad_extra', {
  aggregate: 'count', value: 5}), /집계|필드/);
const derivedDefined = context.opsDerivedMetricUpdate(eventDefined, 'not_found_rate', {
  op: 'div', args: [{metric: 'not_found'}, {metric: 'requests'}]});
assert.equal(derivedDefined.derived_metrics.not_found_rate.op, 'div');
const formula = '(not_found + requests * 2) / (requests + 1)';
const parsedFormula = context.opsParseFormula(formula, eventDefined, 'weighted_rate');
assert.equal(parsedFormula.op, 'div');
assert.equal(parsedFormula.args[0].op, 'add');
assert.equal(parsedFormula.args[0].args[1].op, 'mul');
assert.equal(parsedFormula.args[1].op, 'add');
const complexDefined = context.opsDerivedMetricUpdate(eventDefined, 'weighted_rate', parsedFormula);
assert.equal(complexDefined.derived_metrics.weighted_rate.args[0].args[1].args[1].const, 2);
assert.deepEqual(JSON.parse(JSON.stringify(context.opsParseFormula(context.opsFormulaText(parsedFormula), eventDefined, 'weighted_rate'))),
  JSON.parse(JSON.stringify(parsedFormula)));
assert.match(context.opsDerivedMetricForm(complexDefined, 'weighted_rate'), /data-formula/);
assert.throws(() => context.opsParseFormula('requests + fake_metric', eventDefined, 'bad'), /알 수 없는 지표/);
assert.throws(() => context.opsParseFormula('requests + window.alert(1)', eventDefined, 'bad'), /수식|문자/);
assert.throws(() => context.opsParseFormula('requests + (not_found', eventDefined, 'bad'), /괄호|수식/);
assert.throws(() => context.opsParseFormula('weighted_rate + 1', eventDefined, 'weighted_rate'), /순환|자기/);
assert.throws(() => context.opsDerivedMetricUpdate(eventDefined, 'self_ref', {
  op: 'add', args: [{metric: 'self_ref'}, {const: 1}]}), /순환|자기/);
assert.throws(() => context.opsVariableDelete(derivedDefined, 'event_variables', 'not_found'), /사용 중/);
const removedDerived = context.opsVariableDelete(derivedDefined, 'derived_metrics', 'not_found_rate');
assert.equal(removedDerived.derived_metrics.not_found_rate, undefined);
assert.match(context.opsReplayForm({role: 'admin'}, {groups: [], rules: initial}, true), /규칙에 쓸 지표/);
assert.match(context.opsDerivedMetricForm(eventDefined), /계산 지표 이름/);
assert.match(context.opsReplayForm({role: 'admin'}, {groups: [], rules: initial}, true), /ops-add-event-variable/);
assert.match(context.opsDerivedMetricForm(eventDefined), /name="variable_name"/);
assert.match(context.opsDerivedMetricForm(eventDefined, 'not_found_rate'), /value="not_found_rate"/);
assert.match(context.opsVariableList(initial, true), /fixed_status_404_count/);
assert.doesNotMatch(context.opsVariableList(initial, true), /data-variable-edit="event_variables"/);
assert.match(context.opsVariableList(eventDefined, true), /not_found/);
assert.doesNotMatch(context.opsVariableList(eventDefined, true), /data-variable-delete="event_variables"/);
const fixedFormula = context.opsParseFormula('fixed_status_404_count / requests', initial, 'not_found_rate');
assert.equal(fixedFormula.args[0].metric, 'fixed_status_404_count');
assert.match(context.opsEventVariablePreview('not_found', {aggregate:'count_if', field:'status', compare:'eq', value:404}), /404인 요청을 세어/);
assert.match(context.opsEventVariablePreview('all_requests', {aggregate:'count'}), /모든 요청을 세어/);
assert.match(context.opsEventVariablePreview('large_error', {aggregate:'count_if', field:'status', compare:'gt', value:499}), /499보다 큰 요청을 세어/);
assert.match(context.opsEventVariablePreview('known_ids', {aggregate:'count_if', field:'record_id', compare:'ne', value:null}), /객체 ID가 있는 요청을 세어/);
assert.match(context.opsDerivedVariablePreview(eventDefined, 'not_found_rate', {op:'div', args:[{metric:'not_found'}, {metric:'requests'}]}), /not_found ÷ 요청 수/);
assert.match(context.opsDerivedVariablePreview(eventDefined, 'ratio', {op:'div', args:[{metric:'not_found'}, {const:0}]}), /0이면 평가를 유보/);
assert.match(context.opsDerivedVariablePreview(eventDefined, 'nested', {op:'div', args:[{op:'add', args:[{metric:'requests'}, {const:1}]}, {metric:'requests'}]}), /중첩 계산식/);
assert.doesNotMatch(context.opsEventVariablePreview('<script>', {aggregate:'count'}), /<script>/);
const previewHtml = context.opsRuleReplayResult({status: 'ok', alert: true,
  signals: {old: {matched: true, observed: {requests: 20}, limits: {requests: 10}}}});
assert.match(previewHtml, /이상 징후/);
assert.match(previewHtml, /요청 수/);
assert.doesNotMatch(previewHtml, /\{|"matched"|JSON/);
assert.match(context.opsRuleChanges(initial, added), /추가.*new_burst/);
const adjusted = JSON.parse(JSON.stringify(initial));
adjusted.limits.requests_high.quantile = .9;
assert.match(context.opsRuleChanges(initial, adjusted), /기준값.*변경/);
const row = context.opsResults([{id: 'x', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rules_revision: 'revision-123', rules_digest: 'digest-abc', state: 'open',
  result: {api_id: 'GET /records/{id}', status: 'ok', alert: true}
}}], 'analysis', {role: 'viewer'});
assert.match(row, /revision-123/);
assert.match(row, /digest-abc/);
const evidenceConfig = {rules: {server_error: {description: '서버 오류 감시', enabled: true, alert: true},
  skipped: {description: '비활성 규칙', enabled: false, alert: false}}};
const ruleHistory = [{id: 'older-revision', payload: {config: evidenceConfig}}];
const evidenceRows = [{id: 'evidence', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  origin: 'auto_window', rules_revision: 'older-revision', result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 2},
      limits: {fixed_status_5xx_count: 0}}}}}}];
const evidenceHtml = context.opsResults(evidenceRows, 'analysis', {role: 'viewer'}, ruleHistory);
assert.match(evidenceHtml, /server_error/);
assert.match(evidenceHtml, /서버 오류 감시/);
assert.match(evidenceHtml, /조건 일치/);
assert.match(evidenceHtml, /5xx 서버 오류 수.*2/);
assert.doesNotMatch(evidenceHtml, /비활성 규칙|<pre|"signals"|"matched"/);
const manualUnpinned = context.opsResults([{id: 'preview', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rules_revision: 'older-revision', result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {requests: 1}, limits: {}}}}}}],
  'analysis', {role: 'viewer'}, ruleHistory);
assert.match(manualUnpinned, /server_error/);
assert.doesNotMatch(manualUnpinned, /서버 오류 감시/);
const disabledSignal = context.opsResults([{id: 'disabled', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {skipped: {name: '비활성 규칙', enabled: false, alert: false}},
  result: {api_id: 'GET /notes', status: 'ok', alert: false,
    signals: {skipped: {matched: false, observed: {}, limits: {}}}}}}], 'analysis', {role: 'viewer'});
assert.doesNotMatch(disabledSignal, /비활성 규칙|<code>skipped<\/code>/);
const pendingHtml = context.opsResults([{id: 'pending', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  origin: 'auto_window', rules_revision: 'older-revision', result: {api_id: 'GET /notes', status: 'insufficient_baseline',
    alert: null, signals: {}}}}], 'analysis', {role: 'viewer'}, ruleHistory);
assert.match(pendingHtml, /server_error.*서버 오류 감시|서버 오류 감시.*server_error/s);
assert.match(pendingHtml, /정상 기준 부족|판정 유보/);
assert.doesNotMatch(pendingHtml, /비활성 규칙|<pre|&quot;status&quot;/);
const escaped = context.opsResults([{id: 'unsafe', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {server_error: {name: '<img src=x onerror=alert(1)>', enabled: true, alert: true}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {requests: 1}, limits: {}}}}}}], 'analysis', {role: 'viewer'});
assert.match(escaped, /&lt;img/);
assert.doesNotMatch(escaped, /<img|<pre/);
const quantitative = context.opsResults([{id: 'quantitative', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {
    percent: {name: '오류 응답 감시', enabled: true, alert: true,
      all: [{metric: 'error_ratio', op: 'gte', value: .2}]},
    count: {name: '서버 오류 감시', enabled: true, alert: true,
      all: [{metric: 'fixed_status_5xx_count', op: 'gte', value: 1}]},
    calibrated: {name: '오류 정상 기준', enabled: true, alert: true,
      all: [{metric: 'error_ratio', op: 'gt', limit: 'error_ratio_high'}],
      limit_definitions: {error_ratio_high: {metric: 'error_ratio', quantile: .95}}}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true, signals: {
    percent: {matched: true, observed: {error_ratio: .25}, limits: {}},
    count: {matched: true, observed: {fixed_status_5xx_count: 2}, limits: {}},
    calibrated: {matched: true, observed: {error_ratio: .25}, limits: {error_ratio: .125}}}}}}],
  'analysis', {role: 'viewer'});
assert.match(quantitative, /오류 응답 비율 25% ≥ 고정 기준 20%/);
assert.match(quantitative, /5xx 서버 오류 수 2건 ≥ 고정 기준 1건/);
assert.match(quantitative, /오류 응답 비율 25% &gt; 정상 기준 12\.5% \(95백분위\)/);
assert.doesNotMatch(quantitative, /오류 응답 비율 0\.25|&quot;signals&quot;|<pre/);
const undefinedPercent = context.opsResults([{id: 'undefined-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {percent: {name: '오류 응답 감시', enabled: true, alert: true,
    all: [{metric: 'error_ratio', op: 'gte', value: .2}]}},
  result: {api_id: 'GET /notes', status: 'insufficient_data', alert: null,
    signals: {percent: {matched: null, observed: {}, limits: {}}}}}}], 'analysis', {role: 'viewer'});
assert.match(undefinedPercent, /판정 유보/);
assert.match(undefinedPercent, /오류 응답 비율.*관측값 없음.*고정 기준 20%/);
assert.doesNotMatch(undefinedPercent, /오류 응답 비율 0%|오류 응답 비율.*≥.*고정 기준/);
const pendingCalibrated = context.opsResults([{id: 'pending-calibrated', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {ratio: {name: '비율 감시', enabled: true, alert: true,
    all: [{metric: 'error_ratio', op: 'gt', limit: 'error_ratio_high'}],
    limit_definitions: {error_ratio_high: {metric: 'error_ratio', quantile: .95}}}},
  result: {api_id: 'GET /notes', status: 'insufficient_baseline', alert: null, signals: {}}}}],
  'analysis', {role: 'viewer'});
assert.match(pendingCalibrated, /오류 응답 비율.*관측값 없음.*정상 기준 미산출.*95백분위/);
assert.doesNotMatch(pendingCalibrated, /정상 기준 0%|정상 기준 95%|<pre/);
const oldSnapshotWithRules = context.opsResults([{id: 'old-snapshot', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  origin: 'auto_window', rules_revision: 'old-with-rules',
  rule_info: {ratio: {name: '당시 이름', enabled: true, alert: true}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {ratio: {matched: true, observed: {error_ratio: .125}, limits: {}}}}}}],
  'analysis', {role: 'viewer'}, [{id: 'old-with-rules', payload: {config: {
    limits: {}, rules: {ratio: {description: '현재 이름 아님', enabled: true, alert: true,
      all: [{metric: 'error_ratio', op: 'gte', value: .1}]}}}}}]);
assert.match(oldSnapshotWithRules, /당시 이름.*오류 응답 비율 12\.5% ≥ 고정 기준 10%/s);
assert.doesNotMatch(oldSnapshotWithRules, /현재 이름 아님/);
const oldPercent = context.opsResults([{id: 'old-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  origin: 'auto_window', rules_revision: 'percent-revision',
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {ratio: {matched: true, observed: {distinct_ratio: .375}, limits: {distinct_ratio: .25}}}}}}],
  'analysis', {role: 'viewer'}, [{id: 'percent-revision', payload: {config: {
    limits: {distinct_ratio_high: {metric: 'distinct_ratio', quantile: .95}},
    rules: {ratio: {description: '객체 비율 감시', enabled: true, alert: true,
      all: [{metric: 'distinct_ratio', op: 'gt', limit: 'distinct_ratio_high'}]}}}}}]);
assert.match(oldPercent, /객체 비율 감시/);
assert.match(oldPercent, /서로 다른 객체 비율 37\.5% &gt; 정상 기준 25% \(95백분위\)/);
const whenPercent = context.opsResults([{id: 'when-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {ratio: {name: '오류율 확인', enabled: true, alert: true,
    when: {op: 'gte', args: [{metric: 'error_ratio'}, {const: .1}]}, limit_definitions: {}}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {ratio: {matched: true, observed: {error_ratio: .125}, limits: {}}}}}}],
  'analysis', {role: 'viewer'});
assert.match(whenPercent, /오류 응답 비율 12\.5% ≥ 고정 기준 10%/);
const joinedPercent = context.opsResults([{id: 'joined-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {mix: {name: '복합 규칙', enabled: true, alert: true,
    when: {op: 'or', args: [
      {op: 'gte', args: [{metric: 'requests'}, {const: 10}]},
      {op: 'gt', args: [{metric: 'error_ratio'}, {limit: 'error_ratio_high'}]}]},
    limit_definitions: {error_ratio_high: {metric: 'error_ratio', quantile: .9}}}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {mix: {matched: true, observed: {requests: 12, error_ratio: .3},
      limits: {error_ratio_high: .2}}}}}}], 'analysis', {role: 'viewer'});
assert.match(joinedPercent, /요청 수 12건 ≥ 고정 기준 10건/);
assert.match(joinedPercent, /오류 응답 비율 30% &gt; 정상 기준 20% \(90백분위\)/);
assert.doesNotMatch(context.opsReplayForm({role: 'viewer'}, {groups: [], rules: initial}, false), /ops-add-rule/);
