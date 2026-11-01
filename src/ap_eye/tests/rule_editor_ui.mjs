import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const context = vm.createContext({safe: String, kst: String, card: (_title, html) => html});
vm.runInContext(code, context);
const initial = {version: 1, window_seconds: 300, min_normal_windows: 8,
  event_variables: {}, derived_metrics: {}, limits: {requests_high: {metric: 'requests', quantile: .95}},
  rules: {old: {enabled: true, alert: false, all: [{metric: 'requests', op: 'gt', limit: 'requests_high'}]}}};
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
const html = context.opsReplayForm({role: 'admin'}, {
  groups: [{api_id: 'GET /records/{id}', actor: 'anon', requests: 2}], rules: initial,
  rules_revision: null
}, true);
assert.match(html, /id="ops-add-rule"/);
assert.match(html, /id="ops-rule-changes"/);
assert.match(html, /현재 적용 규칙/);
assert.match(html, /id="ops-rule-list"/);
assert.match(html, /data-rule-edit="old"/);
assert.match(html, /요청 수/);
assert.doesNotMatch(html, /JSON|<textarea name="config"/);
const emptyHtml = context.opsReplayForm({role: 'admin'}, {groups: [], rules: initial, rules_revision: null}, true);
assert.match(emptyHtml, /로그를 연결하면 검증/);
assert.match(emptyHtml, /type="submit" disabled/);
assert.doesNotMatch(context.opsRuleList(initial, false, false), /id="ops-rule-list"/);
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
assert.match(editHtml, /data-quantile/);
assert.match(editHtml, /data-add-condition/);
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
const newLimit = context.opsRuleEditorUpdate(withVariables, 'old', {
  description: '오류 비율 확인', enabled: true, alert: true,
  conditions: [{metric: 'not_found_rate', op: 'lte', source: 'normal', quantile: 90}]
});
assert.equal(newLimit.limits[newLimit.rules.old.all[0].limit].metric, 'not_found_rate');
assert.equal(newLimit.limits[newLimit.rules.old.all[0].limit].quantile, .9);
const isolated = context.opsRuleEditorUpdate(initial, 'old', {
  description: '별도 기준', enabled: true, alert: true,
  conditions: [{metric: 'requests', op: 'gt', source: 'normal', limit: '__new__', quantile: 80}]
});
assert.notEqual(isolated.rules.old.all[0].limit, 'requests_high');
assert.equal(isolated.limits.requests_high.quantile, .95);
assert.equal(isolated.limits[isolated.rules.old.all[0].limit].quantile, .8);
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
assert.throws(() => context.opsDerivedMetricUpdate(eventDefined, 'self_ref', {
  op: 'add', args: [{metric: 'self_ref'}, {const: 1}]}), /순환|자기/);
assert.throws(() => context.opsVariableDelete(derivedDefined, 'event_variables', 'not_found'), /사용 중/);
const removedDerived = context.opsVariableDelete(derivedDefined, 'derived_metrics', 'not_found_rate');
assert.equal(removedDerived.derived_metrics.not_found_rate, undefined);
assert.match(context.opsReplayForm({role: 'admin'}, {groups: [], rules: initial}, true), /변수 정의/);
assert.match(context.opsEventVariableForm(initial), /집계 방식/);
assert.match(context.opsDerivedMetricForm(eventDefined), /계산 변수/);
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
assert.doesNotMatch(context.opsReplayForm({role: 'viewer'}, {groups: [], rules: initial}, false), /ops-add-rule/);
