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
vm.runInContext(fs.readFileSync(new URL('./web/app.js', import.meta.url), 'utf8'), context);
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
console.log('Dashboard render, filter, and rerun: OK');
