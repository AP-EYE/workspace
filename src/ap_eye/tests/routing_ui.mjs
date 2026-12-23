import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

const route = (state, reason, rule_state, ml_state, window_verified = false) =>
  ({version: 'ap-eye.first-stage-routing/3', state, reason, rule_state, ml_state, window_verified,
    ...(reason === 'semif_owner_hit' ? {semif_owner_hit: true} : {})});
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
assert.match(section(ruleHit), /규칙에서[\s\S]*ML 점수는 계산하지 않았어요/);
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
// SemIf owner-rule hits go directly to stage 2 and the UI labels the route without claiming an authorization verdict.
const ownerRoute = route('suspect', 'semif_owner_hit', 'clear', 'not_run');
const ownerHtml = html(ownerRoute, {result: {status: 'ok', alert: true, detail: {owner_rule_triggered: true}},
  first_stage_selector: 'semif', ml_result: notRun('semif_owner_hit')});
assert.match(section(ownerHtml), /data-routing-state="suspect"/);
assert.match(section(ownerHtml), /SemIf 소유자 규칙에서 의심 신호가 나와 2차 분석 대상으로 넘겼어요/);
assert.match(ownerHtml, /ML 점수는 계산하지 않았어요/);
assert.match(ownerHtml, /인가 위반 여부를 판정하지 않습니다/);
const forgedOwnerResult = section(html(ownerRoute, {result: {status: 'ok', alert: true, detail: {owner_rule_triggered: false}},
  first_stage_selector: 'semif', ml_result: notRun('semif_owner_hit')}));
assert.match(forgedOwnerResult, /data-routing-state="unknown"/);
assert.doesNotMatch(forgedOwnerResult, /SemIf 소유자 규칙 신호를 2차 분석 대상으로 전달합니다/);
const forgedOwner = route('suspect', 'semif_owner_hit', 'clear', 'not_run');
delete forgedOwner.semif_owner_hit;
assert.doesNotMatch(section(html(forgedOwner)), /data-routing-state="suspect"/);
const forgedOwnerSelector = section(html(route('suspect', 'semif_owner_hit', 'clear', 'not_run'), {
  first_stage_selector: 'rules', ml_result: notRun('semif_owner_hit')}));
assert.match(forgedOwnerSelector, /data-routing-state="unknown"/);
assert.doesNotMatch(forgedOwnerSelector, /data-routing-state="suspect"/);
// A rule hit wins over a simultaneous owner trigger: badge is rule_hit, and the owner-handoff note must NOT show
// (the SemIf owner observation is not carried to the 2nd stage when the rule branch already routed it).
const ruleHitWithOwner = section(html(route('suspect', 'rule_hit', 'hit', 'not_run'),
  {result: {status: 'ok', alert: true, detail: {owner_rule_triggered: true}},
   first_stage_selector: 'semif', ml_result: notRun('rule_hit')}));
assert.match(ruleHitWithOwner, /data-routing-state="suspect"/);
assert.doesNotMatch(ruleHitWithOwner, /SemIf 소유자 규칙 신호를 2차 분석 대상으로 전달합니다/);

// The saved request-screening route can advance even when the first-stage rule cannot run ML.
const requestKept = {...route('suspect', 'jev_kept', 'insufficient', 'not_run'),
  screen: {state:'kept', prefilter_passed:1, jev_kept:1}};
const requestRow = row(requestKept, {ml_result:notRun('rule_not_clear')});
assert.match(section(html(requestKept)), /data-routing-state="suspect"/);
requestRow.payload.screen = {prefilter_passed:1, jev_kept:1, anchor_jev:{choice:'suspect', rule:'owner_only'}};
const done = {state:'completed', model_calls:0, result:{status:'ok', model:'log-facts', analysis:{decision:'BOLA',
  evidence:[{ref:'ev:session:access', reason:'응답 근거 기록'}]}}};
const decided = context.opsInvestigationDetail(requestRow, done, {role:'viewer'});
const stepIds = ['prefilter', 'filter', 'ml', 'jev', 'rules', 'llm', 'verdict'];
assert.deepEqual([...decided.matchAll(/id="iv-stage-(prefilter|filter|ml|jev|rules|llm|verdict)"/g)].map(match => match[1]), stepIds);
assert.deepEqual([...decided.matchAll(/href="#iv-stage-(prefilter|filter|ml|jev|rules|llm|verdict)"/g)].map(match => match[1]), stepIds);
assert.match(decided, /요청 사전 필터[\s\S]*1차 규칙\/SemIf[\s\S]*ML 선별[\s\S]*Jev 선별[\s\S]*2차 로그 규칙[\s\S]*2차 LLM[\s\S]*최종 판정/);
const stageState = (data, stageJob, id) => context.opsInvestigationStages(data, stageJob).steps.find(step => step.id === id).state;
const ruleHitData = {screen:{prefilter_passed:0, jev_kept:0}, routing:route('suspect','rule_hit','hit','not_run'),
  ml_result:notRun('rule_hit'), first_stage_selector:'rules'};
assert.equal(stageState(ruleHitData, done, 'prefilter'), '0건 통과');
assert.equal(stageState(ruleHitData, done, 'filter'), '의심 신호');
assert.equal(stageState(ruleHitData, done, 'ml'), '건너뜀');
assert.equal(stageState(ruleHitData, done, 'jev'), '생략');
assert.equal(stageState(ruleHitData, done, 'rules'), '판정 완료');
assert.equal(stageState(ruleHitData, done, 'llm'), '생략');
assert.equal(stageState(ruleHitData, done, 'verdict'), 'BOLA');
assert.match(decided, /기준 요청을 정책 위반 의심으로 선별했습니다/);
assert.match(decided, /Jev에 사용한 조회 정책<\/dt><dd>owner_only/);
assert.match(decided, /id="iv-stage-rules"[\s\S]*응답 근거 기록[\s\S]*id="iv-stage-llm"[\s\S]*모델 호출 0회/);
assert.match(decided, /id="iv-stage-verdict"[\s\S]*최종 판정은 BOLA입니다/);
assert.doesNotMatch(decided, /경로 상태 확인 필요/);
const genericReason = '로그에서 규칙으로 확인한 사실이다(log_facts). 모델을 부르지 않았다.';
const storedBasis = Object.fromEntries(Object.entries({identity:'confirmed', object:'confirmed', authorization:'denied', access:'returned'})
  .map(([key, state]) => [key, {state, refs:[`ev:session:${key}`]}]));
const factAnalysis = {decision:'BOLA', basis:storedBasis,
  evidence:Object.values(storedBasis).flatMap(({refs}) => refs.map(ref => ({ref, reason:genericReason})))};
const anchor = {seq:2, anchor:true, actor:'A1', object:'V5', status:200, resp:{bytes:47, content:'present'}};
const factsJob = {...done, result:{...done.result, analysis:factAnalysis},
  session:{actors:{A1:{source:'config', user:'V2'}}, events:[anchor]}};
const factView = context.opsInvestigationCitations(factAnalysis, factsJob, anchor, false);
assert.match(factView, /요청자 V2를 확인했습니다/);
assert.match(factView, /판정 대상 객체는 V5입니다/);
assert.match(factView, /요청자와 대상의 소유자가 달라 조회가 금지/);
assert.match(factView, /상태 코드 200으로 응답했고 실제 내용을 반환했습니다. 응답 크기는 47바이트/);
assert.doesNotMatch(factView, /log_facts/);
assert.match(factView, /href="#iv-anchor-event"/);
const blocked = {...factAnalysis, basis:{identity:{state:'anonymous', refs:['ev:session:identity']},
  access:{state:'blocked', refs:['ev:session:access']}},
  evidence:factAnalysis.evidence.filter(item => /identity|access/.test(item.ref))};
assert.match(context.opsInvestigationCitations(blocked, factsJob, {status:403}, false), /인증 헤더와 세션 쿠키가 없었습니다[\s\S]*상태 코드 403으로 접근을 차단했습니다/);
const missing = context.opsInvestigationCitations(factAnalysis, factsJob, null, false);
assert.doesNotMatch(missing, /상태 코드|바이트|객체는 V|log_facts/);
assert.match(context.opsInvestigationCitations(factAnalysis, {...factsJob, result:{model:'local-test-model'}}, anchor, false), /log_facts/);
const llmDone = {...done, model_calls:1, result:{...done.result, model:'local-test-model'}};
assert.match(context.opsInvestigationDetail(requestRow, llmDone, {role:'viewer'}), /id="iv-stage-llm"[\s\S]*모델 호출 1회[\s\S]*응답 근거 기록/);
assert.equal(stageState(requestRow.payload, llmDone, 'rules'), 'LLM으로 이관');
assert.equal(stageState(requestRow.payload, llmDone, 'llm'), '1회 호출');
assert.equal(stageState(requestRow.payload, llmDone, 'verdict'), 'BOLA');
assert.match(section(html({...requestKept, screen:{...requestKept.screen, jev_kept:0}})), /data-routing-state="unknown"/);
for (const [reason, state, prefilterPassed] of [['jev_normal', 'normal', 1], ['prefilter_drop', 'dropped', 0]]) {
  const skipped = {...route('no_signal', reason, 'clear', 'not_run'),
    screen:{state, prefilter_passed:prefilterPassed, jev_kept:0}};
  assert.match(section(html(skipped)), /data-routing-state="no_signal"/);
  assert.match(section(html(skipped)), /2차 분석 생략/);
}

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

// #234: with the SemIf first stage the title is the SemIf result and the route stays rule+ML; the route says so.
// The rules first stage (default) gets no such note.
const semifSuspect = {api_id: 'GET /notes', status: 'ok', alert: true, decision: 'suspect', analyzer: 'window-semif-with-numeric-guard', signals: {}};
const semifHeld = html(route('insufficient', 'ml_unusable', 'clear', 'unavailable'),
  {result: semifSuspect, first_stage_selector: 'semif', ml_result: {status: 'unavailable'}});
assert.match(semifHeld, /이상 징후/);                                         // title: the SemIf result
assert.match(section(semifHeld), /판단 보류/);                                 // route: rule+ML, unchanged
assert.match(section(semifHeld), /data-routing-semif[^>]*>제목의 판정은 1차 선별\(SemIf\) 결과이고, 2차 분석 경로는 규칙과 ML 결과로 정합니다/);
assert.doesNotMatch(section(html(route('insufficient', 'ml_unusable', 'clear', 'error'), {first_stage_selector: 'rules'})), /data-routing-semif/);
assert.doesNotMatch(section(html(route('insufficient', 'ml_unusable', 'clear', 'error'))), /data-routing-semif/);
// evidence rows carry their own layout class (values get the wide column), the rule editor's rows do not change.
// A screening signal shows only its number against the baseline; its ID is a tooltip, not a visible line.
const deviation = context.opsAnalysisEvidence({signals: {reference_deviation_ip_distinct_count:
  {matched: true, observed: {ip_distinct_count: 3}, limits: {ip_distinct_count: 1}}}}, {});
assert.match(deviation, /<div class="variable-row evidence-row"><div class="evidence-name"><strong title="reference_deviation_ip_distinct_count">평소 범위 벗어남: 사용한 IP 수<\/strong><\/div>/);
assert.match(deviation, /<span class="evidence-verdict matched">조건 일치<\/span> 관측 <strong>3<\/strong>, 기준 1/);
assert.doesNotMatch(deviation, /<code>|관측 사용한 IP 수/);
// the first-stage score: score against baseline up front, the other features folded into a list
const score = context.opsAnalysisEvidence({signals: {first_stage_selection: {matched: true,
  observed: {anomaly_score: 5, ip_distinct_count: 3, ua_automation_ratio: 1}, limits: {anomaly_score: 1}}}}, {});
assert.match(score, /1차 선별 점수<\/strong><\/div><span><span class="evidence-verdict matched">조건 일치<\/span> 관측 <strong>5<\/strong>, 기준 1/);
assert.match(score, /<summary>관측한 피처 2개 보기<\/summary><dl><div><dt>사용한 IP 수<\/dt><dd>3<\/dd><\/div><div><dt>자동화 UA 비율<\/dt><dd>100%<\/dd>/);
// a rule row keeps its visible ID (it matches the rule editor)
assert.match(context.opsAnalysisEvidence({signals: {many: {matched: false, observed: {}}}}, {many: {name: '여러 객체', enabled: true}}),
  /<strong>여러 객체<\/strong><code>many<\/code><\/div><span><span class="evidence-verdict unmatched">조건 미일치<\/span>/);
// a long rule name (the shipped rules are a sentence) reads as a description; no per-rule hardcoded title.
// Its window variable is shown by its existing Korean label, not the raw name.
const longName = 'BOLA/IDOR exploration signal (uncalibrated): one actor was denied (HTTP 403) on 5+ distinct object IDs';
const shipped = context.opsAnalysisEvidence({signals: {}}, {denied_multi_object_403: {name: longName,
  enabled: true, alert: true, all: [{metric: 'denied_distinct_objects', op: 'gte', value: 5}]}});
assert.match(shipped, /<strong class="evidence-long-name">BOLA\/IDOR exploration signal[^<]*<\/strong><code>denied_multi_object_403<\/code>/);
assert.match(shipped, /확인 필요[\s\S]*거부된 서로 다른 객체 수 관측값 없음, 고정 기준 5/);
assert.doesNotMatch(shipped, /denied_distinct_objects|여러 객체에서 403 거부/);
// a short rule name stays a heading
assert.match(context.opsAnalysisEvidence({signals: {}}, {custom: {name: '내 규칙', enabled: true}}), /<strong>내 규칙<\/strong><code>custom<\/code>/);
// a rule signal keeps its value names even without stored conditions, and an old result without rule info
// keeps the rule ID visible (it is the only way to tell the row apart)
const oldRule = context.opsAnalysisEvidence({signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 1}}}}, {});
assert.match(oldRule, /<strong>이름 기록 없음<\/strong><code>server_error<\/code>/);
assert.match(oldRule, /관측 5xx 서버 오류 수 1건/);
assert.doesNotMatch(oldRule, /관측 <strong>/);
const ruleNoConditions = context.opsAnalysisEvidence({signals: {server_error: {matched: true, observed: {fixed_status_5xx_count: 1}}}},
  {server_error: {name: '서버 오류', enabled: true, alert: true}});
assert.match(ruleNoConditions, /관측 5xx 서버 오류 수 1건/);
// values from stored results stay escaped
assert.doesNotMatch(context.opsAnalysisEvidence({signals: {'<img src=x>': {matched: true, observed: {'<b>': 1}}}}, {}), /<img|<b>/);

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
