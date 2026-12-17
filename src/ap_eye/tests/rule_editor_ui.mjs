import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

const ownerApi = {api_id:'GET /api/users/{id}', status:'ok', actors:2, reads:10, candidates:[]};
assert.match(context.opsOwnerRow(ownerApi, 0, {owner:'/user/id', read_access:'authenticated'}, null),
  /value="authenticated" selected/);
assert.match(context.opsOwnerRow(ownerApi, 0, {owner:'/user/id', owner_only:true}, null),
  /value="owner_only" selected/);
assert.match(context.opsOwnerRow(ownerApi, 0, {owner:'/user/id', owner_only:false}, null),
  /value="" selected/);
assert.equal(context.opsOwnerPick({owner:'/old', read_access:'authenticated'}, {owner:'/new'}).rule.read_access,
  'authenticated');
assert.equal(context.opsOwnerQuery({owner:'/old', read_access:'authenticated'}, 'userId').rule.read_access,
  'authenticated');
const orderedA = {logins:{'POST /a':{token:'/a'}, 'POST /b':{token:'/b'}}, selves:{}};
const orderedB = {logins:{'POST /b':{token:'/b'}, 'POST /a':{token:'/a'}}, selves:{}};
const basis = (value) => vm.runInContext(`opsOwnerBasis(${JSON.stringify(value)})`, context);
assert.notEqual(basis(orderedA), basis(orderedB));
const mixedLoginSuggestions = {source:'inferred', suggested:[
  {route:'POST /ok', rule:{token:'/token', user:'/user/id'}, logins:3, user_candidates:[]},
  {route:'POST /choose', rule:{token:'/token'}, logins:3, user_ambiguous:true,
   user_candidates:[{user:'/user/id'}, {user:'/account/id'}]},
]};
const mixedLogins = vm.runInContext(`opsOwnerLogins(${JSON.stringify(mixedLoginSuggestions)}, false)`, context);
assert.match(mixedLogins, /POST \/ok/);
assert.match(mixedLogins, /POST \/choose/);
assert.match(mixedLogins, /\/user\/id.*\/account\/id/);

// #141: the rule editor uses fixed numeric conditions only; no calibrated baseline/limits.
const initial = {version: 1, window_seconds: 300,
  event_variables: {}, derived_metrics: {},
  rules: {old: {enabled: true, alert: false, all: [{metric: 'requests', op: 'gt', value: 10}]}}};
assert.doesNotMatch(code, /opsBaselineForm|opsBindBaseline|id=\\"ops-baseline\\"/);
const observedOnly = {status: 'disabled', alert: null, signals: {},
  observed_variables: {recent_requests: {value: 2, window_seconds: 300},
    recent_errors: {value: 0, window_seconds: 300}}};
const observedEvidence = context.opsAnalysisEvidence(observedOnly);
assert.equal(context.opsHoldReason({status:'insufficient_baseline', reason:'needs 12 earlier non-empty windows of this actor and API, found 3'}),
  '같은 요청자와 API의 이전 요청 구간이 12개 필요하지만 3개만 확인됐습니다.');
assert.equal(context.opsHoldReason({status:'insufficient_baseline', reason:'baseline unusable: invalid'}),
  '비교할 이전 요청 구간이 부족하거나 기준 자료를 사용할 수 없습니다.');
const pendingRow = (id, actor, start, count) => ({id, at:start, username:'fixture', payload:{
  api_id:'GET /api/memo', actor, start, origin:'auto_window',
  result:{api_id:'GET /api/memo', status:'insufficient_baseline', alert:null,
    reason:`needs 12 earlier non-empty windows of this actor and API, found ${count}`}}});
const grouped = context.opsAnalysisResults([
  pendingRow('one', 'actor-one', '2026-11-01T00:00:00Z', 0),
  pendingRow('two', 'actor-one', '2026-11-01T00:05:00Z', 3),
  pendingRow('three', 'actor-two', '2026-11-01T00:05:00Z', 1),
], {role:'viewer'}, [], {}, {});
assert.match(grouped, /분석 준비 중/);
assert.match(grouped, /2개 대상/);
assert.match(grouped, /3 \/ 12 구간/);
assert.match(grouped, /1 \/ 12 구간/);
assert.match(grouped, /기준 기록 부족 평가 3건 보기/);
assert.doesNotMatch(grouped, /0 \/ 12 구간/);
assert.equal(context.opsBaselineProgress({status:'insufficient_baseline', reason:'baseline unusable: invalid'}), null);
const later = pendingRow('later', 'actor-one', '2026-11-01T00:10:00Z', 12);
later.payload.result = {api_id:'GET /api/memo', status:'ok', alert:true};
const historyOnly = context.opsAnalysisResults([pendingRow('one', 'actor-one', '2026-11-01T00:00:00Z', 0)],
  {role:'viewer'}, [], {}, {}, [later, pendingRow('one', 'actor-one', '2026-11-01T00:00:00Z', 0)]);
assert.match(grouped, /<table class="analysis-preparing-table">/);
assert.doesNotMatch(grouped, /analysis-preparing-list/);
const preparingOrder = context.opsAnalysisResults([later, pendingRow('three', 'actor-two', '2026-11-01T00:05:00Z', 1)],
  {role:'viewer'}, [], {}, {});
assert.ok(preparingOrder.indexOf("analysis-preparing") > preparingOrder.indexOf('GET /api/memo'), 'waiting note sits below results');
assert.match(historyOnly, /이전 기준 기록 부족/);
assert.doesNotMatch(historyOnly, /<strong>분석 준비 중<\/strong>/);
assert.match(observedEvidence, /recent_requests/);
assert.match(observedEvidence, /최근 5분/);
assert.match(observedEvidence, /recent_errors/);
assert.doesNotMatch(observedEvidence, /정상 기준/);
const observedCard = context.opsResults([{id: 'fixture', at: '2026-11-01T00:00:00Z', username: 'fixture',
  payload: {result: {api_id: 'GET /api', ...observedOnly}, origin: 'import_window'}}], 'analysis', {role: 'viewer'});
assert.match(observedCard, /관측 전용/);
assert.doesNotMatch(observedCard, /신호 없음/);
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
assert.match(context.opsMetricHelp(initial, 'distinct_ids'), /객체 ID.*식별되지 않으면.*평가할 수 없/);
assert.match(context.opsMetricHelp(initial, 'median_gap_seconds'), /요청.*1건.*평가할 수 없/);
assert.match(context.opsMetricHelp(initial, 'fixed_missing_object_id_count'), /객체 ID.*없는 요청/);
const withCustomHelp = JSON.parse(JSON.stringify(initial));
withCustomHelp.event_variables.missing_ids = {aggregate:'count_if', field:'record_id', compare:'eq', value:null};
withCustomHelp.derived_metrics.missing_rate = {op:'div', args:[{metric:'missing_ids'}, {metric:'requests'}]};
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_ids'), /객체 ID가 없는 요청/);
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_rate'), /missing_ids.*÷.*requests/);
assert.match(context.opsMetricHelp(withCustomHelp, 'missing_rate'), /0.*평가할 수 없/);
withCustomHelp.event_variables.hostile = {aggregate:'count_if', field:'actor', compare:'eq', value:'<img src=x onerror=alert(1)>'};
assert.doesNotMatch(context.opsMetricHelp(withCustomHelp, 'hostile'), /<img/);
assert.match(context.opsMetricHelp(withCustomHelp, 'hostile'), /&lt;img/);
assert.match(context.opsVariableList(initial, true), /data-metric-help="error_ratio"/);
assert.match(context.opsVariableList(withCustomHelp, true), /data-metric-help="missing_rate"/);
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
  '추가: 없음 · 수정: 없음 · 삭제: 없음 · 변수·구간 설정: 동일');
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
  state: 'open', result: {api_id: 'GET /records/{id}', status: 'insufficient_data', alert: null}
}}], 'analysis', {role: 'viewer'});
assert.match(autoResult, /자동 수집 평가/);
assert.match(autoResult, /추가 확인 필요/);
const partiallyKnown = context.opsRuleReplayResult({status:'ok', alert:true, signals:{
  server_error: {matched:true, observed:{fixed_status_5xx_count:1}},
  gap_needed: {matched:null, observed:{}}
}});
assert.match(partiallyKnown, /server_error<\/strong><span>조건 일치/);
assert.match(partiallyKnown, /gap_needed<\/strong><span>확인 필요/);
assert.doesNotMatch(partiallyKnown, /gap_needed<\/strong><span>조건 미일치/);
const inputStatus = vm.runInContext('opsInputStatus', context);
const waiting = inputStatus({environment:'test', input:{spec:null, traffic:null}, ingest:{state:'gap', source_name:'trusted-gateway', failed:1}});
assert.match(waiting, /로그 누락, 자동 수집 중단/);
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
assert.match(deferred, /구간 전체를 포함했는지 확인할 수 없어/);
assert.doesNotMatch(deferred, /신호 없음/);
const automatic = context.opsResults([{id: 'window-3', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'auto_window', state: 'open', result: {api_id: 'GET /records/{id}', status: 'insufficient_data', alert: null}
}}], 'analysis', {role: 'viewer'});
assert.match(automatic, /자동 수집 평가/);
assert.doesNotMatch(automatic, /수동 검증/);
const manual = context.opsResults([{id: 'replay-1', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'manual_replay', state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: false}
}}], 'analysis', {role: 'viewer'});
assert.match(manual, /수동 재생 검증/);
assert.match(manual, /신호 없음/);
const unknownOrigin = context.opsResults([{id: 'legacy-1', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: false}
}}], 'analysis', {role: 'viewer'});
assert.match(unknownOrigin, /출처 미기록/);
const explained = context.opsResults([{id: 'replay-2', at: '2026-11-02T00:00:00Z', username: 'analyst', payload: {
  origin: 'manual_replay', state: 'open', result: {api_id: 'GET /records/{id}', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 1}}}},
  rule_info: {server_error: {enabled: true, alert: true, description: '서버 오류 관측', all: [
    {metric: 'fixed_status_5xx_count', op: 'gte', value: 1}]}}
}}], 'analysis', {role: 'analyst'}, [], {});
assert.match(explained, /서버 오류 관측/);
assert.match(explained, /2차 LLM 판단/);
assert.match(explained, /data-stage2="replay-2"/);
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
// Fixed-value rule editing: description, enable, alert and numeric conditions only.
const edited = context.opsRuleEditorUpdate(initial, 'old', {
  description: '요청 급증 감시', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'lt', source: 'fixed', value: 5}]
});
assert.equal(edited.rules.old.description, '요청 급증 감시');
assert.equal(edited.rules.old.all[0].metric, 'requests');
assert.equal(edited.rules.old.all[0].op, 'lt');
assert.equal(edited.rules.old.all[0].value, 5);
assert.equal(initial.rules.old.alert, false);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: ' ', enabled: true, alert: true, conditions: [{metric: 'requests', op: 'gt', value: 5}]
}), /설명/);
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: 'ok', enabled: true, alert: true, conditions: []
}), /조건|묶음/);
const editHtml = context.opsRuleEditForm(initial, 'old');
assert.match(editHtml, /규칙 설명/);
assert.match(editHtml, /요청 수 \(requests\)/);
assert.match(editHtml, /고정값/);
assert.doesNotMatch(editHtml, /기준값·변수|95백분위|data-quantile|새 기준 만들기|__new__|정상 기준/);
assert.match(editHtml, /data-add-condition/);
assert.match(editHtml, /data-metric-help-current/);
assert.doesNotMatch(editHtml, /전체 조건 결합|name="join"/);
const orConditions = [
  {metric: 'requests', op: 'gt', source: 'fixed', value: 1},
  {metric: 'requests', op: 'lt', source: 'fixed', value: 3}
];
const withOr = context.opsRuleEditorUpdate(initial, 'old', {
  description: '둘 중 하나 감시', enabled: true, alert: true, join: 'or', conditions: orConditions
});
assert.equal(withOr.rules.old.all, undefined);
assert.equal(withOr.rules.old.when.op, 'or');
assert.equal(withOr.rules.old.when.args.length, 2);
assert.equal(withOr.rules.old.when.args[0].args[0].metric, 'requests');
assert.equal(withOr.rules.old.when.args[0].args[1].const, 1);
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
assert.throws(() => context.opsRuleEditorUpdate(initial, 'old', {
  description: 'ok', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'eq', source: 'fixed', value: Infinity}]
}), /고정값/);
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
assert.throws(() => context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '알 수 없는 지표', enabled: true, alert: true,
  conditions: [{metric: 'unknown_metric', op: 'gte', source: 'fixed', value: .2}]
}), /지표/);
const eventDefined = JSON.parse(JSON.stringify(initial));
eventDefined.event_variables.not_found = {aggregate: 'count_if', field: 'status', compare: 'eq', value: 404};
assert.equal(eventDefined.event_variables.not_found.value, 404);
assert.deepEqual(Object.keys(initial.event_variables), []);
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
assert.match(context.opsDerivedVariablePreview(eventDefined, 'ratio', {op:'div', args:[{metric:'not_found'}, {const:0}]}), /0이면 평가할 수 없/);
assert.match(context.opsDerivedVariablePreview(eventDefined, 'nested', {op:'div', args:[{op:'add', args:[{metric:'requests'}, {const:1}]}, {metric:'requests'}]}), /중첩 계산식/);
assert.doesNotMatch(context.opsEventVariablePreview('<script>', {aggregate:'count'}), /<script>/);
const previewHtml = context.opsRuleReplayResult({status: 'ok', alert: true,
  signals: {old: {matched: true, observed: {requests: 20}}}});
assert.match(previewHtml, /이상 징후/);
assert.match(previewHtml, /요청 수/);
assert.doesNotMatch(previewHtml, /\{|"matched"|JSON/);
assert.match(context.opsRuleChanges(initial, added), /추가.*new_burst/);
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
    signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 2}}}}}}];
const evidenceHtml = context.opsResults(evidenceRows, 'analysis', {role: 'viewer'}, ruleHistory);
assert.match(evidenceHtml, /server_error/);
assert.match(evidenceHtml, /서버 오류 감시/);
assert.doesNotMatch(evidenceHtml, /비활성 규칙|<pre|"signals"|"matched"/);
const manualUnpinned = context.opsResults([{id: 'preview', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rules_revision: 'older-revision', result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {requests: 1}}}}}}],
  'analysis', {role: 'viewer'}, ruleHistory);
assert.match(manualUnpinned, /server_error/);
assert.doesNotMatch(manualUnpinned, /서버 오류 감시/);
const disabledSignal = context.opsResults([{id: 'disabled', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {skipped: {name: '비활성 규칙', enabled: false, alert: false}},
  result: {api_id: 'GET /notes', status: 'ok', alert: false,
    signals: {skipped: {matched: false, observed: {}}}}}}], 'analysis', {role: 'viewer'});
assert.doesNotMatch(disabledSignal, /비활성 규칙|<code>skipped<\/code>/);
const escaped = context.opsResults([{id: 'unsafe', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {server_error: {name: '<img src=x onerror=alert(1)>', enabled: true, alert: true}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {server_error: {matched: true, observed: {requests: 1}}}}}}], 'analysis', {role: 'viewer'});
assert.match(escaped, /&lt;img/);
assert.doesNotMatch(escaped, /<img|<pre/);
const quantitative = context.opsResults([{id: 'quantitative', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {
    percent: {name: '오류 응답 감시', enabled: true, alert: true,
      all: [{metric: 'error_ratio', op: 'gte', value: .2}]},
    count: {name: '서버 오류 감시', enabled: true, alert: true,
      all: [{metric: 'fixed_status_5xx_count', op: 'gte', value: 1}]}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true, signals: {
    percent: {matched: true, observed: {error_ratio: .25}},
    count: {matched: true, observed: {fixed_status_5xx_count: 2}}}}}}],
  'analysis', {role: 'viewer'});
assert.match(quantitative, /오류 응답 비율 25% ≥ 고정 기준 20%/);
assert.match(quantitative, /5xx 서버 오류 수 2건 ≥ 고정 기준 1건/);
assert.doesNotMatch(quantitative, /오류 응답 비율 0\.25|"signals"|<pre|정상 기준/);
const undefinedPercent = context.opsResults([{id: 'undefined-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {percent: {name: '오류 응답 감시', enabled: true, alert: true,
    all: [{metric: 'error_ratio', op: 'gte', value: .2}]}},
  result: {api_id: 'GET /notes', status: 'insufficient_data', alert: null,
    signals: {percent: {matched: null, observed: {}}}}}}], 'analysis', {role: 'viewer'});
assert.match(undefinedPercent, /확인 필요/);
assert.match(undefinedPercent, /오류 응답 비율.*관측값 없음.*고정 기준 20%/);
assert.doesNotMatch(undefinedPercent, /오류 응답 비율 0%|오류 응답 비율.*≥.*고정 기준/);
const whenPercent = context.opsResults([{id: 'when-percent', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  rule_info: {ratio: {name: '오류율 확인', enabled: true, alert: true,
    when: {op: 'gte', args: [{metric: 'error_ratio'}, {const: .1}]}}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {ratio: {matched: true, observed: {error_ratio: .125}}}}}}],
  'analysis', {role: 'viewer'});
assert.match(whenPercent, /오류 응답 비율 12\.5% ≥ 고정 기준 10%/);
const oldSnapshotWithRules = context.opsResults([{id: 'old-snapshot', at: '2026-11-01T00:00:00Z', username: 'u', payload: {
  origin: 'auto_window', rules_revision: 'old-with-rules',
  rule_info: {ratio: {name: '당시 이름', enabled: true, alert: true}},
  result: {api_id: 'GET /notes', status: 'ok', alert: true,
    signals: {ratio: {matched: true, observed: {error_ratio: .125}}}}}}],
  'analysis', {role: 'viewer'}, [{id: 'old-with-rules', payload: {config: {
    rules: {ratio: {description: '현재 이름 아님', enabled: true, alert: true,
      all: [{metric: 'error_ratio', op: 'gte', value: .1}]}}}}}]);
assert.match(oldSnapshotWithRules, /당시 이름.*오류 응답 비율 12\.5% ≥ 고정 기준 10%/s);
assert.doesNotMatch(oldSnapshotWithRules, /현재 이름 아님/);
assert.doesNotMatch(context.opsReplayForm({role: 'viewer'}, {groups: [], rules: initial}, false), /ops-add-rule/);
// ---- ML 참고 신호 (UI 계약 fixture; 실제 탐지 성능 검증이 아님) ----
const mlFmt = (value) => context.opsMlNumber(value);
assert.equal(mlFmt(0.11032830428114293), '0.1103');
assert.equal(mlFmt(5.410168840702667e-17), '5.41 × 10⁻¹⁷');
assert.equal(mlFmt(-5.410168840702667e-17), '-5.41 × 10⁻¹⁷');
assert.equal(mlFmt(0), '0');
assert.equal(mlFmt(-0), '0');
assert.equal(mlFmt(1234567), '1.235 × 10⁶');
assert.equal(mlFmt(12.5000), '12.5');
assert.equal(mlFmt(0.0001), '0.0001');
for (const bad of [null, undefined, '1.5', NaN, Infinity, -Infinity]) assert.equal(mlFmt(bad), '값 없음');
assert.match(context.opsMlNumberHtml(5.410168840702667e-17), /5\.41 곱하기 10의 -17승/);
const stateOf = (ml) => context.opsMlState(ml);
const okMl = (extra = {}) => ({analyzer: 'pyod-screening', version: '0.1.0', api_id: 'ops-default-window-screening',
  status: 'ok', score: 0.11032830428114293, threshold: 0.11032830428114, anomalous: false,
  detail: {detector_name: 'iforest', trained_windows: 24, threshold_source: 'synthetic', threshold_validated: false,
    caveat: '미검증 임계값·탐지품질 평가 아님, BOLA 판정 아님'}, ...extra});
assert.deepEqual([stateOf(okMl({anomalous: true})).key, stateOf(okMl({anomalous: true})).color], ['anomalous', 'red']);
assert.deepEqual([stateOf(okMl()).key, stateOf(okMl()).color], ['clear', 'teal']);
assert.equal(stateOf(okMl({anomalous: 'true'})).key, 'unknown');
assert.equal(stateOf(okMl({anomalous: 1})).key, 'unknown');
assert.equal(stateOf(okMl({anomalous: undefined})).key, 'unknown');
assert.equal(stateOf({status: 'weird'}).key, 'unknown');
assert.equal(stateOf({status: 'error', anomalous: true, error: 'x'}).key, 'error');
assert.equal(stateOf({status: 'insufficient_data', anomalous: true}).key, 'insufficient_data');
assert.equal(stateOf({status: 'unavailable'}).key, 'unavailable');
for (const none of [undefined, null, 'ok', []]) assert.equal(stateOf(none).key, 'missing');
assert.equal(stateOf(okMl()).label, 'ML 이상 신호 없음');
assert.doesNotMatch(Object.values(vm.runInContext('opsMlStates', context)).map((state) => state.label).join('|'), /정상|안전/);

const mlRow = (id, payload) => ({id, at: '2026-11-01T00:00:00Z', username: 'u', payload});
const preparingWithMlAlert = pendingRow('ml-pending', 'actor-one', '2026-11-01T00:00:00Z', 0);
preparingWithMlAlert.payload.ml_result = okMl({anomalous: true});
const alertOutsideGroup = context.opsAnalysisResults([preparingWithMlAlert], {role:'viewer'}, [], {}, {});
assert.match(alertOutsideGroup, /data-ml-state="anomalous"/);
assert.doesNotMatch(alertOutsideGroup, /data-preparing-history/);
const ruleResult = {api_id: 'GET /notes', status: 'disabled', alert: null, signals: {}, observed_variables: {}};
const mlCases = {
  anomalous: okMl({anomalous: true}), clear: okMl(),
  insufficient_data: {status: 'insufficient_data'},
  error: {status: 'error', error: 'RuntimeError: <b>boom</b>', anomalous: true},
  unavailable: {status: 'unavailable', error: 'PyOD missing'},
  unknown: okMl({anomalous: undefined}), missing: undefined,
};
const labels = {anomalous: 'ML 이상 신호', clear: 'ML 이상 신호 없음', insufficient_data: 'ML 자료 부족',
  error: 'ML 분석 오류', unavailable: 'ML 사용 불가', unknown: 'ML 상태 확인 필요', missing: 'ML 기록 없음'};
const colors = {anomalous: 'red', clear: 'teal'};
for (const [key, ml] of Object.entries(mlCases)) {
  const payload = {origin: 'auto_window', result: ruleResult};
  if (ml !== undefined) payload.ml_result = ml;
  const before = JSON.stringify(payload);
  const html = context.opsResults([mlRow(key, payload)], 'analysis', {role: 'viewer'});
  assert.equal(JSON.stringify(payload), before, `${key}: input mutated`);
  assert.match(html, new RegExp(`<section class="ml-signal" data-ml-result data-ml-state="${key}" aria-label="ML 참고 신호"`));
  assert.match(html, new RegExp(`<span class="ml-badge ${colors[key] || 'gray'}">${labels[key]}</span>`));
  assert.equal((html.match(/data-ml-result/g) || []).length, 1);
  assert.match(html, /합성 모델 · 미검증/);
  assert.match(html, /관측 전용/);              // 규칙 제목/상태 불변
  assert.match(html, /data-stage2-section/);
  assert.doesNotMatch(html, /ML 신호 · |role="alert"|aria-live/);
  assert.doesNotMatch(html, /aria-describedby/);   // 옵션 없이는 존재하지 않는 ID를 참조하지 않는다
  assert.match(html, /ML 참고 신호 근거/);
  const measured = key === 'anomalous' || key === 'clear';
  assert.equal(/class="ml-metrics"/.test(html), measured, `${key}: metrics visibility`);
  if (!measured) assert.doesNotMatch(html.split('ML 참고 신호 근거')[0], /0\.1103/);
}
assert.match(context.opsResults([mlRow('d', {result: ruleResult, ml_result: okMl()})], 'analysis', {role: 'viewer'}, [], {}, {mlNotice: true}),
  /aria-describedby="ml-screening-notice"/);
// 반올림 결과가 같아도 anomalous 원값을 따른다.
const sameRounded = (anomalous) => context.opsResults([mlRow('r', {result: ruleResult,
  ml_result: okMl({anomalous, score: 0.110328304281, threshold: 0.110328304282})})], 'analysis', {role: 'viewer'});
assert.match(sameRounded(true), /data-ml-state="anomalous"[\s\S]*?점수[\s\S]*?0\.1103[\s\S]*?임계값[\s\S]*?0\.1103/);
assert.match(sameRounded(false), /data-ml-state="clear"/);
// 극소 임계값 표시와 접근성 이름, 원본 보존
const tiny = context.opsResults([mlRow('t', {result: ruleResult, ml_result: okMl({anomalous: true, threshold: 5.410168840702667e-17})})], 'analysis', {role: 'viewer'});
assert.match(tiny, /5\.41 × 10⁻¹⁷/);
assert.match(tiny, /5\.41 곱하기 10의 -17승/);
assert.match(tiny, /5\.410168840702667e-17/);       // 원본 JSON 보존
// scan 에는 ML 영역이 없다
const scanHtml = context.opsResults([mlRow('s', {result: {target: 't', findings: [], requests_sent: 0, authorized_scope: 'x'}, ml_result: okMl()})], 'scan', {role: 'viewer'});
assert.doesNotMatch(scanHtml, /data-ml-result|ml-signal|ML 참고 신호/);
// 근거: rules 비어 있어도 ML 근거, false/0/누락 구분, 대체 API 식별자
const evidence = context.opsMlEvidence(okMl({score: 0}), 'GET /notes');
assert.match(evidence, /<dt>점수<\/dt><dd>0<\/dd>/);
assert.match(evidence, /<dt>anomalous 원값<\/dt><dd>false<\/dd>/);
assert.match(evidence, /<dt>임계값 검증<\/dt><dd>미검증<\/dd>/);
assert.match(evidence, /<dt>학습 구간 수<\/dt><dd>24<\/dd>/);
assert.match(evidence, /<dt>분석 대상 API<\/dt><dd>GET \/notes<\/dd>/);
assert.match(evidence, /ops-default-window-screening, 모델용 대체 식별자, 실제 API 아님/);
assert.match(evidence, /ML 원본 값/);
assert.match(context.opsMlEvidence(okMl(), undefined), /<dt>분석 대상 API<\/dt><dd>기록 없음<\/dd>/);
assert.match(context.opsMlEvidence(okMl({api_id: 'GET /real'}), 'GET /real'), /<dt>모델 api_id<\/dt><dd>GET \/real<\/dd>/);
assert.doesNotMatch(context.opsMlEvidence(okMl({api_id: 'GET /real'}), 'GET /real'), /대체 식별자/);
assert.match(context.opsMlEvidence({status: 'error'}, 'GET /x'), /<dt>점수<\/dt><dd>값 없음<\/dd>[\s\S]*<dt>임계값 검증<\/dt><dd>기록 없음<\/dd>/);
assert.match(context.opsMlEvidence({status: 'ok', detail: 'junk'}, 'GET /x'), /ML 참고 신호 근거/);
assert.match(context.opsMlEvidence(undefined, 'GET /x'), /ML 결과가 기록되지 않았습니다\./);
const emptyRules = context.opsResults([mlRow('e', {result: {api_id: 'GET /e', status: 'ok', alert: false, signals: {}}, ml_result: okMl({anomalous: true})})], 'analysis', {role: 'viewer'});
assert.match(emptyRules, /평가 당시 규칙 정보나 규칙별 판정이 기록되지 않았습니다[\s\S]*ML 참고 신호 근거/);
// 악성 문자열은 텍스트로만
const hostile = context.opsResults([mlRow('h', {result: {...ruleResult, api_id: '<img src=x onerror=alert(1)>'},
  ml_result: okMl({status: 'ok', api_id: '<script>x</script>', analyzer: '<i>a</i>', error: '<svg onload=1>',
    detail: {detector_name: '<u>d</u>', threshold_source: '"><b>', caveat: '<s>c</s>'}})})], 'analysis', {role: 'viewer'});
assert.doesNotMatch(hostile, /<img|<script|<svg[^>]*onload|<u>|<i>|<s>|<b>/);
assert.match(hostile, /&lt;script&gt;x&lt;\/script&gt;/);
// detail 없는 결과도 예외 없이
assert.doesNotThrow(() => context.opsResults([mlRow('n', {result: ruleResult, ml_result: {status: 'ok', anomalous: false, score: 1, threshold: 2}})], 'analysis', {role: 'viewer'}));
assert.doesNotThrow(() => context.opsResults([mlRow('n2', {ml_result: {status: 'ok'}})], 'analysis', {role: 'viewer'}));

// ---- /traffic 시간순 목록의 기존 API AND ML 필터 유지 (#275) ----
async function renderTraffic(analyses) {
  const els = new Map(); const calls = [];
  const el = (sel) => { if (!els.has(sel)) els.set(sel, {value: sel === '#analysis-search' ? '' : 'all', textContent: '', innerHTML: '', listeners: {}, isConnected:true,
    querySelectorAll:()=>[], querySelector:()=>null, contains:()=>true, addEventListener(n, f) { this.listeners[n] = f; }}); return els.get(sel); };
  const ctx = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (title, html) => `<section data-card="${title}">${html}</section>`,
    $: el, api: async () => ({analyses, ingest: {state: 'stopped'}, input: {}, rule_history: [], explanations: {}}),
    trafficChartPanel: () => '', bindTrafficChart: () => calls.push('chart'), opsSecurityStatus: () => '',
    opsBindStates: () => calls.push('states'), opsBindExplain: () => calls.push('explain'),
    opsBindStage2: () => {}, setTimeout: () => 0, URLSearchParams, location: {pathname: '/traffic',search:''},
    opsPost: () => { throw new Error('unexpected POST'); }});
  vm.runInContext(code, ctx);
  ctx.document = {querySelectorAll: () => [], getElementById:id=>el('#'+id), addEventListener() {}};
  ctx.__stubs = {chart: () => calls.push('chart'), security: () => ''};
  vm.runInContext('trafficChartPanel = () => ""; bindTrafficChart = __stubs.chart; opsSecurityStatus = __stubs.security;', ctx);
  await ctx.renderOps({role: 'viewer'}, '/traffic');
  const apply = (id, value) => { el(id).value = value; el(id).listeners.change(); };
  return {el, apply, rows: () => (el('#analysis-results').innerHTML.match(/data-investigation-select=/g) || []).length,
    ids:()=>[...el('#analysis-results').innerHTML.matchAll(/data-investigation-select="([^"]+)"/g)].map(m=>m[1]),
    page: () => el('#page').innerHTML, count: () => el('#analysis-count').textContent, calls};
}
const tRow = (id, api, result, ml) => ({id, at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {origin: 'auto_window', result: {api_id: api, ...result}, ...(ml === undefined ? {} : {ml_result: ml})}});
const dis = {status: 'disabled', alert: null, signals: {}};
const trafficRows = [
  tRow('a1', 'GET /notes', dis, okMl({anomalous: true})), tRow('a2', 'GET /notes', dis, okMl()),
  tRow('a3', 'GET /notes', dis, {status: 'error', error: 'x', anomalous: true}),
  tRow('a4', 'GET /notes', {status: 'ok', alert: true, signals: {}}, {status: 'insufficient_data'}),
  tRow('a5', 'GET /other', {status: 'ok', alert: false, signals: {}}, {status: 'unavailable'}),
  tRow('a6', 'GET /other', {status: 'ok', alert: false, signals: {}}, undefined),
  tRow('a7', 'GET /other', {status: 'ok', alert: false, signals: {}}, {status: 'ok'}),
  tRow('a8', 'GET /other', {status: 'ok', alert: true, signals: {}}, okMl({anomalous: true, api_id: 'ops-default-window-screening'})),
];
const trafficSnapshot = JSON.stringify(trafficRows);
const traffic = await renderTraffic(trafficRows);
assert.match(traffic.page(), /시간순 요청/);
assert.match(traffic.page(), /id="iv-detail"/);
assert.doesNotMatch(traffic.page(), /학습 구간 수 24|24개 구간/);
assert.equal(traffic.rows(), 8);
assert.equal(traffic.count(), '8건 표시');
assert.equal((traffic.el('#analysis-results').innerHTML.match(/ML은 합성 기준 구간으로 만든/g) || []).length, 0);
assert.deepEqual(traffic.el('#analysis-api').innerHTML.match(/value="[^"]*"/g), ['value="all"', 'value="GET /notes"', 'value="GET /other"']);
assert.match(traffic.page(), /<select id="analysis-ml">(<option value="[a-z_]+">[^<]+<\/option>){9}<\/select>/);
// 관측 전용 + ML 이상만 -> 이상 행만 (a1)
traffic.apply('#analysis-outcome', 'observed'); traffic.apply('#analysis-ml', 'anomalous');
assert.equal(traffic.rows(), 1);
assert.equal(traffic.count(), '1건 표시');
// 기존 alert 필터는 ML 이상만으로 행을 편입하지 않는다 (a8 은 alert 이므로 포함, a1 은 observed 라 제외)
traffic.apply('#analysis-outcome', 'alert'); traffic.apply('#analysis-ml', 'all');
assert.equal(traffic.rows(), 2);                      // a4, a8
traffic.apply('#analysis-ml', 'anomalous');
assert.equal(traffic.rows(), 1);                      // a8
// 상태별 필터와 DOM 행 수 일치
traffic.apply('#analysis-outcome', 'all');
const expectedByState = {all: 8, anomalous: 2, clear: 1, insufficient_data: 1, error: 1, unavailable: 1, missing: 1, unknown: 1};
for (const [state, n] of Object.entries(expectedByState)) {
  traffic.apply('#analysis-ml', state);
  assert.equal(traffic.rows(), n, state);
  assert.equal(traffic.count(), `${n}건 표시`);
  const expectedIds = {anomalous:['a1','a8'],clear:['a2'],insufficient_data:['a4'],error:['a3'],unavailable:['a5'],missing:['a6'],unknown:['a7']};
  if (state !== 'all') assert.deepEqual(traffic.ids().sort(), expectedIds[state]);
}
// API AND ML 교차, 필터 0건
traffic.apply('#analysis-ml', 'anomalous'); traffic.apply('#analysis-api', 'GET /other');
assert.equal(traffic.rows(), 1);
traffic.apply('#analysis-ml', 'clear');
assert.equal(traffic.rows(), 0);
assert.match(traffic.el('#analysis-results').innerHTML, /선택한 조건의 분석 결과가 없습니다/);
assert.doesNotMatch(traffic.el('#analysis-results').innerHTML, /게이트웨이 로그를 반영/);
assert.equal(traffic.count(), '0건 표시');
// 실제 데이터 없음에서는 기존 안내 유지
const emptyTraffic = await renderTraffic([]);
assert.match(emptyTraffic.el('#analysis-results').innerHTML, /아직 분석한 트래픽이 없습니다/);
assert.equal(emptyTraffic.count(), '0건 표시');
// ML 필터링은 입력 데이터를 바꾸지 않는다
assert.equal(JSON.stringify(trafficRows), trafficSnapshot);
// 필터가 있는 distinct(403 거부 객체 수) 설명
const deniedCfg = {version: 1, window_seconds: 300, derived_metrics: {}, rules: {},
  event_variables: {denied_distinct_objects: {aggregate: 'distinct', field: 'record_id', status: 403},
    all_distinct: {aggregate: 'distinct', field: 'record_id'}}};
const deniedPreview = context.opsEventVariablePreview('denied_distinct_objects', deniedCfg.event_variables.denied_distinct_objects);
assert.match(deniedPreview, /응답 상태 코드가 403인 요청/);
assert.match(deniedPreview, /객체 ID/);
const deniedHelp = context.opsMetricHelp(deniedCfg, 'denied_distinct_objects');
assert.match(deniedHelp, /응답 상태 코드가 403인 요청/);
assert.match(deniedHelp, /403 응답 중 객체 ID를 식별하지 못한 요청이 있으면/);
assert.doesNotMatch(deniedHelp, /자료 부족<\/strong> 객체 ID를 식별하지 못한/);
assert.match(deniedHelp, /거부된 서로 다른 객체 수/);
assert.doesNotMatch(context.opsEventVariablePreview('all_distinct', deniedCfg.event_variables.all_distinct), /403/);
assert.match(context.opsMetricHelp(deniedCfg, 'all_distinct'), /자료 부족<\/strong> 객체 ID를 식별하지 못한 요청이 있으면/);
// 경로·쿼리 객체 ID 충돌 후보(기본 꺼짐): 원문 값 없이 파생 플래그만 센다
const pathQueryCfg = {version: 1, window_seconds: 300, derived_metrics: {}, rules: {},
  event_variables: {path_query_conflict_requests: {aggregate: 'count_if', field: 'path_query_conflict', compare: 'eq', value: 1}}};
const pathQueryHelp = context.opsMetricHelp(pathQueryCfg, 'path_query_conflict_requests');
assert.match(pathQueryHelp, /경로·쿼리 객체 ID 충돌 요청 수/);
assert.match(pathQueryHelp, /같은 이름의 쿼리 파라미터/);
assert.match(pathQueryHelp, /400 미만/);
assert.match(pathQueryHelp, /path_query_routes\.json/);
assert.match(pathQueryHelp, /판단할 수 없는 요청/);
assert.match(pathQueryHelp, /BOLA 판정이 아닙니다/);
assert.match(context.opsEventVariablePreview('path_query_conflict_requests', pathQueryCfg.event_variables.path_query_conflict_requests), /경로·쿼리 객체 ID 충돌/);
console.log('rule editor ui passed');
