import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const result = JSON.parse(fs.readFileSync(new URL('./output/report.json', import.meta.url), 'utf8'));
const nodes = new Map();
const element = (key) => {
  if (!nodes.has(key)) nodes.set(key, { innerHTML: '', textContent: '', className: '', disabled: false, dataset: {},
    listeners: {}, addEventListener(name, callback) { this.listeners[name] = callback; },
    setAttribute(name, value) { this[name] = value; },
    classList: { toggle() {}, add() {} } });
  return nodes.get(key);
};
const tabs = ['전체', 'BOLA', '정상', '보류'].map((name) => {
  const tab = element(`tab-${name}`);
  tab.dataset = { filter: name };
  return tab;
});
const pages = ['overview', 'inventory', 'behavior', 'scan', 'evidence'].map((name) => {
  const section = element(`page-${name}`);
  section.dataset = { page: name };
  return section;
});
const navigation = ['overview', 'inventory', 'behavior', 'scan', 'evidence'].map((name) => {
  const link = element(`nav-${name}`);
  link.dataset = { nav: name };
  return link;
});
const flowSteps = [1, 2, 3, 4, 5].map((number) => {
  const step = element(`flow-${number}`);
  step.dataset = { step: String(number), state: 'idle' };
  return step;
});
const document = {
  querySelector: element,
  querySelectorAll: (selector) => selector === '[data-page]' ? pages : selector === '[data-nav]' ? navigation : selector === '.flow-step' ? flowSteps : tabs,
};
const stream = [1, 2, 3, 4, 5].map((stage) => JSON.stringify({ type: 'stage', stage })).concat(JSON.stringify({ type: 'result', result })).join('\n') + '\n';
const encodedStream = new TextEncoder().encode(stream);
const context = vm.createContext({ document, console, Date, TextDecoder, Uint8Array, setTimeout,
  matchMedia: () => ({ matches: true }), location: { pathname: '/behavior' },
  fetch: async (url) => url === '/api/state'
    ? { ok: true, json: async () => result }
    : { ok: true, body: { getReader: () => { let sent = false; return { read: async () => sent ? { done: true } : (sent = true, { done: false, value: encodedStream }) }; } } } });
vm.runInContext(fs.readFileSync(new URL('../ap_eye/dashboard/web/app.js', import.meta.url), 'utf8'), context);
context.result = result;
vm.runInContext('render(result)', context);
assert.equal(element('page-behavior').hidden, false);
assert.equal(element('page-overview').hidden, true);
element('.nav-toggle').listeners.click();
assert.equal(element('.rail').dataset.open, 'true');
assert.equal(element('.nav-toggle')['aria-expanded'], 'true');
assert.match(element('#traffic-chart').innerHTML, /현재/);
assert.equal((element('#traffic-chart').innerHTML.match(/class="bar-col"/g) || []).length, 9);
assert.match(element('#findings').innerHTML, /BOLA/);
assert.match(element('#findings').innerHTML, /정상/);
assert.match(element('#findings').innerHTML, /보류/);
assert.match(element('#findings').innerHTML, /접근 정책: private/);
assert.match(element('#findings').innerHTML, /접근 정책: 미확인/);
tabs[1].listeners.click();
assert.match(element('#findings').innerHTML, /BOLA/);
assert.doesNotMatch(element('#findings').innerHTML, /HTTP 403/);
await element('#run-button').listeners.click();
assert.match(element('#run-status').textContent, /5단계 검사가 완료됐습니다/);
assert.equal(flowSteps[4].dataset.state, 'complete');
// #48: analyzers side by side, then a disconnected and a failing mock analyzer.
const mockResult = result.analyzers.find((item) => item.analyzer === 'mock-iforest');
assert.equal(mockResult.status, 'ok', 'run npm test with scikit-learn installed');
vm.runInContext('render(result)', context);
assert.match(element('#analyzer-list').innerHTML, /baseline-1nn 1\.0\.0/);
assert.match(element('#analyzer-list').innerHTML, /mock-iforest 0\.1\.0/);
assert.equal((element('#analyzer-list').innerHTML.match(/정상 연결/g) || []).length, 2);
assert.match(element('#analyzer-list').innerHTML, /모의 분석기, 정확도 평가 아님/);
for (const [status, label] of [['unavailable', '연결 안 됨'], ['error', '실패']]) {
  context.failed = { ...result, analyzers: result.analyzers.map((item) => item.analyzer === 'mock-iforest'
    ? { ...item, status, score: null, threshold: null, anomalous: null, error: `mock ${status}`, detail: {} } : item) };
  vm.runInContext('render(failed)', context);
  assert.match(element('#analyzer-list').innerHTML, new RegExp(label));
  assert.match(element('#analyzer-list').innerHTML, /모의 분석기, 정확도 평가 아님/);
  assert.equal(element('#anomaly-score').textContent, '거리 18.385 / 기준 2');
  assert.match(element('#findings').innerHTML, /BOLA/);
}
// #54: configured target results show their own path/accounts and no invented traffic.
context.external = { ...result, mode: 'configured_scan', run_enabled: false, anomaly: null, analyzers: [],
  active_scan: { ...result.active_scan, scope_lines: ['대상: http://127.0.0.1:18754', '계정: writer, reader', '한도: GET 최대 10회, 60초'],
    findings: [{ ...result.active_scan.findings[0], path: '/api/memo?creatorId=42&visibility=PRIVATE',
      evidence: [{account: 'writer', status: 200, record_id: 9, owner: 42},
                 {account: 'reader', status: 200, record_id: 9, owner: 42}] }] } };
vm.runInContext('render(external)', context);
assert.equal(element('#anomaly-state').textContent, '미측정');
assert.equal(element('#traffic-chart').innerHTML, '');
assert.equal(element('#run-button').disabled, true);
assert.match(element('#findings').innerHTML, /api\/memo\?creatorId=42&amp;visibility=PRIVATE/);
assert.match(element('#findings').innerHTML, /writer 계정/);
assert.doesNotMatch(element('#scope-list').innerHTML, /bob|records/);
assert.equal(element('#evidence .panel-tag').textContent, '1건');
assert.equal(element('#scan .guard-box p').textContent, '한도: GET 최대 10회, 60초');
assert.match(element('#inventory .intro').textContent, /트래픽 관측 결과는 포함하지 않습니다/);
assert.match(element('footer').innerHTML, /실제 HTTP 응답/);
assert.match(element('footer').innerHTML, /href="\/api\/state"/);
console.log('Dashboard render, filter, rerun, analyzer states, and read-only target report: OK');
