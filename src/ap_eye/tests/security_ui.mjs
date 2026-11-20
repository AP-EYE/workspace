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
const elements = new Map([
  ['#chart-source', {value:'auto', addEventListener:()=>{}}],
  ['#chart-summary', {textContent:''}],
  ['#traffic-charts', {innerHTML:''}],
  ['#traffic-security', {innerHTML:''}],
]);
let timer, securityCalls = 0;
const live = vm.createContext({safe, kst:String, opsTime:()=> '방금',
  $: selector => elements.get(selector),
  api: async (url) => url.startsWith('/api/traffic/security')
    ? {security: {evaluated: ++securityCalls, alert_count:securityCalls, unavailable:0, alerts:[]}, stale:false}
    : {available:false, reason:'자료 없음'},
  document: {querySelectorAll:()=>[], hidden:false},
  window: {addEventListener:()=>{}},
  setInterval: (callback) => {timer=callback;}, clearTimeout, setTimeout});
vm.runInContext(code, live);
live.bindTrafficChart();
await new Promise(setImmediate);
assert.match(elements.get('#traffic-security').innerHTML, /경로 탐색 시도 1건/);
timer();
await new Promise(setImmediate);
assert.match(elements.get('#traffic-security').innerHTML, /경로 탐색 시도 2건/);
console.log('filtered security UI ok');
