import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

const route = (state, reason, rule_state, ml_state, window_verified = false) =>
  ({version: 'ap-eye.first-stage-routing/2', state, reason, rule_state, ml_state, window_verified});
const notRun = (reason = 'rule_hit') => ({status: 'not_run', reason});
const ml = (anomalous) => ({status: 'ok', analyzer: 'ml_screening', anomalous, score: 0.2, threshold: 0.5, detail: {}});
const rule = {api_id: 'GET /notes', status: 'ok', alert: false, signals: {}};
const row = (routing, extra = {}) => ({id: 'r', at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {origin: 'auto_window', result: rule, rule_result: rule, ml_result: ml(true), routing, ...extra}});
const html = (routing, extra) => context.opsResults([row(routing, extra)], 'analysis', {role: 'viewer'});
const section = (value) => /<section class="routing-signal"[\s\S]*?<\/section>/.exec(value)?.[0] ?? '';

// The route and each branch remain separate; the card highlights either positive signal.
const hit = html(route('suspect', 'ml_hit', 'clear', 'hit'));
assert.match(section(hit), /규칙은 이상 없음[\s\S]*ML/);
assert.match(section(hit), /data-routing-state="suspect"/);
assert.match(section(hit), /2차 분석 대상/);
assert.match(section(hit), /ML 이상 신호/);
assert.equal((hit.match(/data-routing-state/g) || []).length, 1);
assert.equal((hit.match(/data-ml-result/g) || []).length, 1);            // ML badge stays a separate element
assert.match(hit, /이상 징후/);
assert.match(hit, /ML이 요청 패턴을 이상 신호로 분류/);
assert.match(hit, /<button type="button" class="result-open" data-result-open aria-haspopup="dialog">상세 보기<\/button>/);
assert.match(hit, /<dialog class="result-drawer"[\s\S]*왜 이 요청을 골랐나요\?[\s\S]*AI는 어떻게 봤나요\?[\s\S]*기술 기록[\s\S]*routing-signal/);
assert.equal((hit.split('<dialog')[0].match(/<details/g) || []).length, 0);   // card itself has no toggles
assert.doesNotMatch(section(hit), /ml-signal|data-ml-result/);

// a rule hit goes straight to the 2nd stage: ML is explicitly not run, and the note says so
const ruleHit = html(route('suspect', 'rule_hit', 'hit', 'not_run'), {ml_result: notRun()});
assert.match(section(ruleHit), /data-routing-state="suspect"/);
assert.match(section(ruleHit), /규칙 신호가 있어[\s\S]*ML은 실행하지 않았습니다/);
assert.match(ruleHit, /data-ml-state="not_run"/);                          // not a clear: its own state
assert.match(ruleHit, /ML 미실행/);
assert.doesNotMatch(ruleHit, /ML 이상 신호 없음|합성 모델/);
assert.doesNotMatch(ruleHit, /data-ml-state="clear"/);
// the removed OR reason and a rule_hit with the wrong branch states are not trusted
for (const forged of [route('suspect', 'rule_and_ml_hit', 'hit', 'hit'), route('suspect', 'rule_hit', 'clear', 'hit'),
                      route('suspect', 'ml_hit', 'hit', 'hit'), route('suspect', 'ml_hit', 'error', 'hit'),
                      route('suspect', 'rule_hit', 'hit', 'clear')])
  assert.match(section(html(forged)), /data-routing-state="unknown"/, JSON.stringify(forged));

// a held route is only for an unusable branch; both valid clears are a screening "no signal"
const held = section(html(route('insufficient', 'ml_unusable', 'clear', 'error')));
assert.match(held, /data-routing-state="insufficient"/);
assert.match(held, /판단 보류/);
assert.match(held, /규칙은 이상 없었으나 ML 결과를 사용할 수 없/);
const heldRule = section(html(route('insufficient', 'rule_unusable', 'error', 'not_run'), {ml_result: notRun('rule_not_clear')}));
assert.match(heldRule, /data-routing-state="insufficient"/);
assert.match(heldRule, /규칙 결과를 사용할 수 없어 ML을 실행하지 않고 판단을 보류/);
for (const forged of [route('insufficient', 'rule_unusable', 'clear', 'not_run'), route('insufficient', 'rule_unusable', 'hit', 'not_run'),
                      route('insufficient', 'ml_unusable', 'error', 'error'), route('insufficient', 'branch_unusable', 'clear', 'error')])
  assert.match(section(html(forged)), /data-routing-state="unknown"/, JSON.stringify(forged));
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
const labels = [route('suspect', 'ml_hit', 'clear', 'hit'), route('suspect', 'rule_hit', 'hit', 'not_run'),
  route('insufficient', 'ml_unusable', 'clear', 'error'), route('insufficient', 'rule_unusable', 'error', 'not_run'),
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

// The user's primary question is answered before execution diagnostics.
const observedCase = {duration_seconds:15, result:{api_id:'GET /api/users/{id}', status:'ok', alert:true,
  signals:{multi:{matched:true, observed:{distinct_ids:2}}}},
  rule_info:{multi:{enabled:true, alert:true, all:[{metric:'distinct_ids', op:'gte', value:2}]}},
  ml_result:notRun(), routing:route('suspect', 'rule_hit', 'hit', 'not_run')};
const observedHtml = html(observedCase.routing, {...observedCase, rule_result:observedCase.result});
const primary = /<section class="observation-summary[\s\S]*?<\/section>/.exec(observedHtml)[0];
assert.match(primary, /15초 동안 서로 다른 객체 2개 조회/);
assert.match(primary, /설정 기준[\s\S]*2개 이상/);
assert.doesNotMatch(primary, /ML|미실행|BOLA 확정|기준을 초과/); // equality qualifies; do not claim it exceeded
assert.ok(observedHtml.indexOf('data-observation-summary') < observedHtml.indexOf('routing-signal'));
assert.doesNotMatch(observedHtml, /·/);
assert.equal(JSON.stringify(observedCase.result.signals), '{"multi":{"matched":true,"observed":{"distinct_ids":2}}}');

const otherOwner = context.opsObservedSummary({result:{alert:true, signals:{owners:{matched:true,
  observed:{owner_other_ratio:.5}}}}}, {});
assert.match(otherOwner, /소유자가 다른 객체/);
assert.match(otherOwner, /50%/);
assert.match(otherOwner, /공개 또는 공유/);
const unknown = context.opsObservedSummary({result:{status:'insufficient_data', alert:null}, ml_result:notRun()}, {});
assert.match(unknown, /근거가 부족/);
assert.doesNotMatch(unknown, /설정한 이상 조건에 해당하지/);
const hostile = context.opsObservedSummary({result:{alert:true, signals:{x:{matched:true,
  observed:{'<script>bad</script>':3}}}}}, {});
assert.doesNotMatch(hostile, /<script>/);
assert.match(hostile, /&lt;script&gt;/);
console.log('observation summaries: counts, thresholds, unknowns, provenance and escaping passed');

// An other-owner hit leads the card even when the demo rule also hit and routing says rule_hit.
const ownerFirst = context.opsObservedSummary({routing: route('suspect', 'rule_hit', 'hit', 'not_run'),
  result: {alert: true, signals: {owner_is_other: {matched: true, observed: {owner_other_ratio: 1}}}},
  rule_result: {alert: true, signals: {multi: {matched: true, observed: {distinct_ids: 2}}}}},
  {multi: {all: [{metric: 'distinct_ids', op: 'gte', value: 2}]}});
assert.match(ownerFirst, /소유자가 다른 객체/);
console.log('routing UI: other-owner signal leads the summary passed');
