import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const context = vm.createContext({
  safe: (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char])),
  kst: (value) => `KST:${value}`,
});
vm.runInContext(fs.readFileSync(new URL('../ap_eye/ops/web/operations.js', import.meta.url), 'utf8'), context);
const render = (data) => context.opsInputStatus(data);
const empty = {input: {spec: null, traffic: null}, local_gateway_available: false};
const html = render(empty);
assert.match(html, /반영 기록 없음/);
assert.match(html, /관측 기록 없음/);
assert.match(html, /data-input-count="received">미집계/);
assert.doesNotMatch(html, /data-input-count="received">0줄/);
assert.match(render({...empty, local_gateway_available: true}), /파일 확인·반영 대기/);

const data = {input: {
  spec: {at: '2026-10-31T02:00:00Z', payload: {apis: 7}},
  traffic: {at: '2026-10-31T03:00:00Z', stale: false, payload: {
    source_name: '<img src=x onerror=bad>', received: 12, parsed: 10, failed: 2, analyzable: 8,
    last_seen: '2026-10-31T01:00:00Z',
  }},
}, local_gateway_available: true};
const snapshot = render(data);
assert.match(snapshot, /data-input-count="apis">7개/);
assert.match(snapshot, /data-input-count="received">12줄/);
assert.match(snapshot, /data-input-count="parsed">10건/);
assert.match(snapshot, /data-input-count="failed">2줄/);
assert.match(snapshot, /data-input-count="analyzable">8건/);
assert.match(snapshot, /마지막 요청<\/dt><dd>KST:2026-10-31T01:00:00Z/);
assert.match(snapshot, /마지막 반영<\/dt><dd>KST:2026-10-31T03:00:00Z/);
assert.match(snapshot, /&lt;img/);
assert.doesNotMatch(snapshot, /<img/);
assert.doesNotMatch(snapshot, /시험 요청/);
data.input.traffic.payload.environment = 'test';
assert.match(render(data), /&lt;img[^<]* · 시험 요청/);
assert.match(snapshot, /누적 수집량이 아닙니다/);
data.input.traffic.payload.failed = 0;
assert.match(render(data), /data-input-count="failed">0줄/);
data.input.traffic.stale = true;
assert.match(render(data), /재반영 필요/);
assert.match(render(data), /명세 경로가 변경됐습니다/);
data.input.traffic.payload.received = -1;
assert.match(render(data), /data-input-count="received">미집계/);
console.log('Input status: missing/zero counts, batch totals, request/import times, stale input and escaped source passed');
