import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const context = vm.createContext({safe, kst: String, opsTime: () => '방금'});
vm.runInContext(code, context);
const data = {input: {spec: null, traffic: {payload: {source_name: 'fixture',
  security: {evaluated: 2, alert_count: 1, unavailable: 0,
    alerts: [{rule_id: 'path_traversal_attempt', timestamp: '2026-11-13T00:00:00Z',
      method: 'GET', http_status: 200, evidence: {path_traversal: true}}]}}}},
  environment: 'test', ingest: {state: 'unconfigured'}, local_gateway_available: false};
const html = context.opsInputStatus(data);
assert.match(html, /경로 탐색 시도/);
assert.match(html, /1건/);
assert.match(html, /취약점 확정이 아닙니다/);
assert.match(html, /시험 요청/);
assert.match(context.opsSecurityStatus({security: null}, true), /이전 수집 세대/);
// Note: the /traffic page's own "요청별 보안 징후" card (and its refreshSecurity polling of
// #traffic-security) was removed — it only ever checked path-traversal, which is unrelated to
// the BOLA rule/ML flow on that page and always showed "0건" there. The input-status card
// (asserted above via opsInputStatus) is the surviving surface for this signal.
console.log('filtered security UI ok');
