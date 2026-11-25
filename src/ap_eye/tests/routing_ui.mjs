import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

const route = (state, reason, rule_state, ml_state, window_verified = false) =>
  ({version: 'ap-eye.first-stage-routing/1', state, reason, rule_state, ml_state, window_verified});
const ml = (anomalous) => ({status: 'ok', analyzer: 'ml_screening', anomalous, score: 0.2, threshold: 0.5, detail: {}});
const rule = {api_id: 'GET /notes', status: 'ok', alert: false, signals: {}};
const row = (routing, extra = {}) => ({id: 'r', at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {origin: 'auto_window', result: rule, rule_result: rule, ml_result: ml(true), routing, ...extra}});
const html = (routing, extra) => context.opsResults([row(routing, extra)], 'analysis', {role: 'viewer'});
const section = (value) => /<section class="routing-signal"[\s\S]*?<\/section>/.exec(value)?.[0] ?? '';

// the route is its own element: the rule title/status and the ML badge are not rewritten by it
const hit = html(route('suspect', 'ml_hit', 'clear', 'hit'));
assert.match(section(hit), /data-routing-state="suspect"/);
assert.match(section(hit), /2차 분석 대상/);
assert.match(section(hit), /ML 이상 신호/);
assert.equal((hit.match(/data-routing-state/g) || []).length, 1);
assert.equal((hit.match(/data-ml-result/g) || []).length, 1);            // ML badge stays a separate element
assert.match(hit, /알림 없음/);                                            // rule title unchanged by the ML branch
assert.doesNotMatch(section(hit), /ml-signal|data-ml-result/);

for (const [r, text] of [[route('suspect', 'rule_hit', 'hit', 'clear'), /규칙 신호/],
                         [route('suspect', 'rule_and_ml_hit', 'hit', 'hit'), /규칙·ML 신호/]])
  assert.match(section(html(r)), text);

// a held route is only for an unusable branch; both valid clears are a screening "no signal"
const held = section(html(route('insufficient', 'branch_unusable', 'clear', 'error')));
assert.match(held, /data-routing-state="insufficient"/);
assert.match(held, /판단 보류/);
assert.match(held, /ML 또는 규칙 결과를 사용할 수 없/);
// the old unverified-window hold no longer exists, so a stored one is not trusted
assert.match(section(html(route('insufficient', 'window_unverified', 'clear', 'clear'))), /data-routing-state="unknown"/);
// both clears: no signal even without a verified complete window, and that fact stays visible
for (const verified of [true, false]) {
  const none = section(html(route('no_signal', 'both_clear', 'clear', 'clear', verified)));
  assert.match(none, /data-routing-state="no_signal"/);
  assert.match(none, /신호 없음/);
  assert.match(none, /선별 결과/);
  if (!verified) assert.match(none, /구간 전체가 수집됐는지 확인되지 않았/);
  else assert.doesNotMatch(none, /확인되지 않았/);
}
for (const forged of [route('no_signal', 'both_clear', 'clear', 'hit', true),
                      route('no_signal', 'both_clear', 'error', 'clear', true), route('weird', 'x', 'clear', 'clear', true),
                      undefined, null, 'suspect', []]) {
  const value = section(html(forged));
  assert.doesNotMatch(value, /data-routing-state="(no_signal|suspect)"/, JSON.stringify(forged));
  assert.match(value, /data-routing-state="unknown"/);
  assert.match(value, /경로 기록 없음|경로 상태 확인 필요/);
}

// never a clean or confirmed vocabulary, in any state
const labels = [route('suspect', 'ml_hit', 'clear', 'hit'), route('insufficient', 'branch_unusable', 'clear', 'error'),
  route('no_signal', 'both_clear', 'clear', 'clear', true), route('no_signal', 'both_clear', 'clear', 'clear', false), undefined].map((r) => section(html(r))).join('|');
assert.doesNotMatch(labels, /정상|안전|BOLA|확정되었|확인됨|위반입니다/);
assert.match(labels, /인가 위반 여부를 판정하지 않습니다/);
// the same stage2 job area is still there, and scan results never get a routing section
assert.match(hit, /data-stage2-section/);
const scan = context.opsResults([{id: 's', at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {result: {target: 't', findings: [], requests_sent: 0, authorized_scope: 'x'}, routing: route('suspect', 'ml_hit', 'clear', 'hit')}}],
  'scan', {role: 'viewer'});
assert.doesNotMatch(scan, /routing-signal/);
// escaping: nothing from the stored route is interpolated unescaped
assert.doesNotMatch(section(html({...route('suspect', 'ml_hit', 'clear', 'hit'), reason: '<img src=x>'})), /<img/);
console.log('routing UI: separate route element, no false clean/confirmed claims passed');
