import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금', card: (_title, html) => html});
vm.runInContext(code, context);

// The model picker refreshes the list on a stale revision, including POST conflicts.
const url = '/api/analyzers/ml-models/default';
const body = {active_revision: 'old'};
const requests = vm.createContext({location: {}});
vm.runInContext(code, requests);
for (const method of ['GET', 'POST', 'DELETE']) {
  const send = () => method === 'POST' ? requests.opsPost(url, body) : requests.opsRequest(url, method);
  requests.fetch = async (target, options) => {
    assert.equal(target, url);
    assert.equal(options.method, method);
    assert.equal(options.body, method === 'POST' ? JSON.stringify(body) : undefined);
    if (method === 'POST') assert.equal(options.headers['Content-Type'], 'application/json');
    return {ok: true, status: 200, json: async () => ({saved: true})};
  };
  assert.deepEqual(await send(), {saved: true});
  requests.fetch = async () => ({ok: false, status: 409, json: async () => ({error: 'version changed'})});
  await assert.rejects(send, {status: 409, message: 'version changed'});
  requests.location.href = '/analyzers/ml-models';
  requests.fetch = async () => ({ok: false, status: 401});
  await assert.rejects(send, {status: 401, message: '로그인이 필요합니다'});
  assert.equal(requests.location.href, '/login');
}

const rule = {api_id: 'GET /notes/{id}', status: 'ok', alert: false, signals: {}};
const detail = {detector_name: 'iforest', model_source: 'uploaded', model_name: 'req-model'};
const item = (n, over = {}) => ({request_key: `key${String(n).padStart(4, '0')}${'a'.repeat(20)}`, status: 'ok', score: 0.1 * n, threshold: 0.5, anomalous: false, ...over});
const requestMl = (requests, over = {}) => ({status: 'ok', unit: 'request', analyzer: 'pyod-request-screening', anomalous: false, score: 0.3,
  threshold: 0.5, request_count: requests.length, scored_count: requests.length, anomalous_count: 0, unscorable_count: 0,
  requests, detail, ...over});
const html = (ml) => context.opsResults([{id: 'r', at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {origin: 'auto_window', result: rule, rule_result: rule, ml_result: ml,
            routing: {version: 'ap-eye.first-stage-routing/3', state: 'no_signal', reason: 'both_clear', rule_state: 'clear', ml_state: 'clear', window_verified: true}}}],
  'analysis', {role: 'viewer'});
const rows = (value) => (value.match(/data-ml-request-state=/g) || []).length;

// every request of a small window is a row, with only key/status/score, and coverage counts are shown
const small = html(requestMl([item(1), item(2, {status: 'insufficient_data', reason: 'missing_feature', score: undefined, threshold: undefined, anomalous: undefined}),
                               item(3, {anomalous: true, score: 0.9})], {scored_count: 2, anomalous_count: 1, unscorable_count: 1, anomalous: true, score: 0.9}))
assert.equal(rows(small), 3);
assert.match(small, /data-ml-coverage>구간 요청 3건 중 점수 산출 2건 · 이상 신호 1건 · 점수 산출 불가 1건/);
assert.match(small, /data-ml-request-state="anomalous"/);
assert.match(small, /data-ml-request-state="unscorable"[\s\S]*?측정값 부족[\s\S]*?값 없음/);   // unmeasured is never shown as 0
assert.doesNotMatch(small, /합성 모델/);                                                  // no placeholder label for a request model
assert.match(small, /업로드 모델 · req-model/);

// bounded: 120 requests never produce more than the row limit; the rest is stated, not silently dropped
const many = html(requestMl(Array.from({length: 120}, (_, n) => item(n)), {request_count: 120, scored_count: 120, requests_truncated: true}));
assert.equal(rows(many), 50);
assert.match(many, /나머지 70건은 표시하지 않았습니다/);
assert.match(many, /구간 요청 120건 중 점수 산출 120건/);

// privacy: forged raw fields on a row or on the result never reach the page; only request_key/status/score render
const leaky = html(requestMl([{...item(1), path: '/secret/path', query: 'q=SECRETQ', request_id: 'RAWID-9', actor: 'ACTOR-7',
                                body: 'SECRETBODY', authorization: 'TOKEN-1'}]));
for (const text of ['/secret/path', 'SECRETQ', 'RAWID-9', 'ACTOR-7', 'SECRETBODY', 'TOKEN-1'])
  assert.ok(!leaky.includes(text), text);
assert.equal((leaky.match(/<details class="ml-raw">/g) || []).length, 1);                // raw view is the result without its row list

// rows/coverage are for request-unit results only; a rule hit (ML not run) and an old window result show none
const notRun = html({status: 'not_run', reason: 'rule_hit'});
assert.equal(rows(notRun), 0);
assert.doesNotMatch(notRun, /data-ml-coverage/);
const window = html({status: 'ok', analyzer: 'ml_screening', anomalous: false, score: 0.2, threshold: 0.5, detail: {}});
assert.equal(rows(window), 0);
assert.match(window, /합성 모델/);                                                         // historical window result keeps its label

// unusable window result: held and with no coverage claim when counts are absent
const unavailable = html({status: 'unavailable', unit: 'request', reason: 'no_request_model'});
assert.doesNotMatch(unavailable, /data-ml-request-state|data-ml-coverage/);

// the removed unverified_clear hold is not trusted, like any other forged route
const forged = context.opsResults([{id: 'r', at: '2026-11-01T00:00:00Z', username: 'u',
  payload: {origin: 'auto_window', result: rule, rule_result: rule, ml_result: requestMl([item(1)]),
            routing: {state: 'insufficient', reason: 'unverified_clear', rule_state: 'clear', ml_state: 'clear', window_verified: false}}}], 'analysis', {role: 'viewer'});
assert.match(forged, /data-routing-state="unknown"/);
console.log('request ml ui ok');

// distinct request keys that share a long digest prefix stay distinguishable (#n kept), without any raw ID
const digest = 'anon:' + 'ab12cd34ef56'.repeat(4);
const same = html(requestMl(Array.from({length: 20}, (_, n) => item(n, {request_key: `${digest}#${n + 1}`}))));
const labels = [...same.matchAll(/<code>([^<]*)<\/code>/g)].map((m) => m[1]);
assert.equal(new Set(labels).size, 20);
assert.match(labels[0], /#1$/);
assert.match(labels[19], /#20$/);
assert.ok(labels.every((label) => label.length <= 24));
// keys without '#n' that differ only in the tail also differ
const tails = html(requestMl([item(1, {request_key: 'anon:' + 'a'.repeat(30) + '0001'}), item(2, {request_key: 'anon:' + 'a'.repeat(30) + '0002'})]));
assert.equal(new Set([...tails.matchAll(/<code>([^<]*)<\/code>/g)].map((m) => m[1])).size, 2);

// evidence labels the training sample unit
const ev = (d) => context.opsMlEvidence({status: 'ok', score: 0.1, threshold: 0.5, anomalous: false, detail: d}, 'GET /x');
assert.match(ev({trained_windows: 60, trained_unit: 'request'}), /<dt>학습 요청 표본 수<\/dt><dd>60<\/dd>/);
assert.doesNotMatch(ev({trained_windows: 60, trained_unit: 'request'}), /학습 구간 수/);
assert.match(ev({trained_windows: 24}), /<dt>학습 구간 수<\/dt><dd>24<\/dd>/);

// model page rows: unit-aware label, no stale 'window'/placeholder copy for request models
const rowsHtml = (models) => context.opsMlModelRows({models: models.map((m) => ({id: 'a'.repeat(32), name: 'n', detector_name: 'iforest', features: ['f'], api_id: 'x', threshold: 0.5, threshold_validated: false, username: 'u', at: 'z', active: false, ...m}))});
assert.match(rowsHtml([{unit: 'request', trained_windows: 60}]), /학습 요청 표본 60개/);
assert.doesNotMatch(rowsHtml([{unit: 'request', trained_windows: 60}]), /학습 창|학습 구간/);
assert.match(rowsHtml([{unit: 'window', trained_windows: 24}]), /학습 구간 24개 \(예전 시간 구간 모델\)/);
assert.match(rowsHtml([{unit: 'unknown', trained_windows: 5}]), /단위 기록 없음/);
const empty = context.opsMlModelRows({models: []});
assert.doesNotMatch(empty, /합성|자리표시자/);
assert.match(empty, /보류/);
console.log('request_ml_ui model/label checks ok');

// /2 owner-aware contract: schema id, ownership coverage (unknown is never "other"), held reasons, truncation counts
const v2 = {...detail, feature_schema: 'ap-eye.ml-request-features/2', trained_unit: 'request'};
const contract = html(requestMl([item(1), item(2, {status: 'insufficient_data', reason: 'missing_feature', score: undefined, threshold: undefined, anomalous: undefined})],
  {scored_count: 1, unscorable_count: 1, requests_truncated: true, detail: v2,
   coverage: {owner_unknown: 1, owner_known: 1, owner_other: 0, sequence_unknown: 2, object_count_unknown: 0},
   held_reasons: {missing_feature: 1, invalid_feature: 0, api_mismatch: 2}}));
assert.match(contract, /data-ml-schema>요청 단위 · ap-eye\.ml-request-features\/2 \(특징 8개 \+ 결측 표시 8개 = 16차원\)/);
assert.match(contract, /data-ml-owner-coverage>소유자 확인 1건 · 타인 소유 0건 · 소유자 미확인 1건 \(미확인은 타인 소유가 아니며 소유자 검증을 뜻하지도 않습니다\)/);
assert.match(contract, /data-ml-held-reasons>점수 불가 사유: 필수 측정값 없음 1건 · API 불일치 2건</);   // zero counts are not listed
assert.match(contract, /data-ml-truncated>요청별 행은 최대 50건만 저장·표시합니다/);
assert.doesNotMatch(contract, /값 형식 오류/);
// a /1 (or forged) schema is never labelled as the /2 contract
const old = html(requestMl([item(1)], {detail: {...detail, feature_schema: 'ap-eye.ml-request-features/1'}}));
assert.match(old, /특징 계약 확인 불가 \(요청 단위 \/2 아님\)/);
assert.doesNotMatch(old, /16차원/);
// forged vocabulary / counts / identifiers in the new fields never reach the page
const forgedNotes = html(requestMl([item(1)], {detail: v2, coverage: {owner_known: 'SECRET-A', owner_other: -3, owner_unknown: 1.5},
  held_reasons: {'<img src=x onerror=1>': 4, 'ACTOR-7': 2, missing_feature: 'many'}}));
assert.ok(!forgedNotes.includes('<img'));                                   // markup is escaped (raw view) or never rendered
assert.doesNotMatch(forgedNotes.replace(/<details class="ml-raw">[\s\S]*?<\/details>/, ''), /SECRET-A|ACTOR-7|many/);  // only the raw JSON view may echo server-written data
assert.doesNotMatch(forgedNotes, /data-ml-owner-coverage|data-ml-held-reasons/);
// no notes at all for a window-unit or not-run result
assert.doesNotMatch(html({status: 'ok', analyzer: 'ml_screening', anomalous: false, score: 0.2, threshold: 0.5, detail: v2}), /data-ml-contract/);
assert.doesNotMatch(html({status: 'not_run', reason: 'rule_hit'}), /data-ml-contract/);
console.log('request_ml_ui /2 contract checks ok');
