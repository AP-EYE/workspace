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
assert.throws(() => context.opsRuleEditorAdd(initial, 'old', 'old'), /이미/);
assert.throws(() => context.opsRuleEditorAdd(initial, 'invalid name', 'old'), /이름/);
const html = context.opsReplayForm({role: 'admin'}, {
  groups: [{api_id: 'GET /records/{id}', actor: 'anon', requests: 2}], rules: initial,
  rules_revision: null
}, true);
assert.match(html, /id="ops-add-rule"/);
assert.match(html, /id="ops-rule-changes"/);
assert.match(html, /현재 적용 규칙/);
assert.match(html, /JSON/);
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
