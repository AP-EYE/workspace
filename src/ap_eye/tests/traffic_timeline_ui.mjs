// Synthetic contract fixtures only. Live demo verification uses stored ES-backed results.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const safe = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const ctx = vm.createContext({safe, kst: String});
const operations = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
vm.runInContext(operations, ctx);
const status = job => ctx.opsInvestigationStatus(job);
assert.equal(status(null).key, 'not_run');
assert.equal(status({state:'pending'}).label, '분석 대기');
assert.equal(status({state:'running'}).key, 'busy');
assert.equal(status({state:'failed'}).key, 'error');
assert.equal(status({state:'held'}).key, 'not_run');
assert.equal(status({state:'skipped'}).key, 'skipped'); // first stage passed it; not "not run"
// A queued job may still be waiting for context or terminate on facts alone.
for (const state of ['pending','running']) {
  assert.notEqual(ctx.opsInvestigationStages({}, {state}).steps[4].state, '진행 중');
}
const firstPass = {analysis_id:'x', job_id:'job', run:1, state:'pending', steps:{filter:'done',ml:'skipped',jev:'done'}};
const deciding = {analysis_id:'x', job_id:'job', run:2, state:'running', steps:{rules:'running'}};
const otherRun = {...deciding, analysis_id:'y', job_id:'other', steps:{rules:'done',llm:'running'}};
const progress = ctx.opsLiveProgress([otherRun, deciding, firstPass], {}, 'x');
assert.equal(progress.steps.ml, 'skipped');
assert.equal(progress.steps.rules, 'running');
assert.equal(progress.steps.llm, undefined);
assert.equal(ctx.opsLiveProgress([{...deciding, job_id:'retry'}, firstPass], {}, 'x').steps.ml, 'unknown');
assert.equal(ctx.opsLiveProgress([{...deciding, state:'completed', steps:{rules:'done'}}], {}, 'x').steps.llm, 'skipped');
assert.equal(ctx.opsLiveProgress([otherRun], {}, 'y').steps.llm, 'running');
const waitingForSession = ctx.opsLiveProgress([{...deciding, steps:{session:'running'}}], {}, 'x');
assert.match(waitingForSession.title, /세션 확인 중/);
assert.equal(waitingForSession.steps.llm, undefined);
assert.equal(ctx.opsLiveProgress([], {}, null).steps.llm, undefined);
assert.match(ctx.opsSkipReason({payload:{routing:{reason:'prefilter_drop'}}}), /사전 필터.*LLM이 정상으로 판정한 것은 아닙니다/);
const job = {state:'completed',model_calls:1,elapsed_seconds:1,result:{status:'ok',analysis:{decision:'보류',reason:'권한 근거 부족',basis:{authorization:{state:'unknown'}},evidence:[]}},
  session:{start:'2026-11-25T21:00:00Z',anchor_seq:2,counts:{total:2},events:[
    {seq:2,t:2,method:'GET',path:'/api/notes',auth:'none',object:'V1',status:401,resp:{logged:'full',bytes:71}},
    {seq:1,t:0,method:'GET',path:'/api',phase:'recon',status:200}]}};
assert.equal(status(job).key,'보류');
job.result.analysis.decision='suspect';
assert.equal(status(job).key,'legacy'); // An old "suspect" opinion is not a BOLA verdict.
job.result.analysis.decision='정상';
assert.equal(status(job).key,'정상');
job.state='failed';
assert.equal(status(job).key,'error'); // A stale successful payload never hides a failed attempt.
job.state='completed';
const row = {id:'fixture',at:'2026-11-25T21:00:00Z',payload:{origin:'manual_replay',gold_truth:{outcome:'blocked'},anchor_request_id:'request-1',result:{status:'ok',alert:true,api_id:'GET /api/notes'}}};
assert.equal(ctx.opsInvestigationFirst(row),'평가용 재생');
assert.equal(ctx.opsInvestigationEndpoint(row,job),'GET /api/notes');
assert.equal(ctx.opsInvestigationAnchor({session:{events:[{path:'/no-anchor'}]}}),undefined);
const sessionHtml = ctx.opsInvestigationSession(job);
assert(sessionHtml.indexOf('GET /api<') < sessionHtml.indexOf('GET /api/notes<'));
assert.match(sessionHtml,/판정 대상 요청/);
assert.doesNotMatch(ctx.opsInvestigationSession(null),/iv-event-anchor/);
let html = ctx.opsInvestigationDetail(row,job,{role:'viewer'});
assert.match(html,/실제 1차 선별 성능을 의미하지 않습니다/);
assert.match(html,/원본 전체가 아닌 가명 처리 요약/);
assert.doesNotMatch(html,/id="iv-rerun"|data-result-state=/);
job.result.analysis.reason='<img src=x onerror=bad>';
job.session.events[0].path='<script>bad</script>';
assert.doesNotMatch(ctx.opsInvestigationDetail(row,{state:'skipped'},{role:'analyst'}),/iv-rerun/); // rerun would only skip again
html=ctx.opsInvestigationDetail(row,job,{role:'analyst'});
assert.match(html,/iv-rerun/);
assert.doesNotMatch(html,/<img|<script>/);
assert.match(html,/&lt;img/);
assert.match(html,/&lt;script/);
assert.match(html,/id="iv-rerun"/);
assert.match(html,/data-result-state=/);

// Load both scripts so the live toggle exercises pollLive -> api -> opsRequest -> fetch.
async function testProgressTimeout() {
  const elements = new Map(), timers = [], deadlines = [], requests = [];
  function element(selector) {
    if (!selector.startsWith('#')) return null;
    if (!elements.has(selector)) elements.set(selector, {
      value: selector === '#analysis-search' ? '' : 'all', isConnected: true, listeners: {},
      addEventListener(name, fn) { this.listeners[name] = fn; },
      setAttribute() {}, contains: () => true, querySelectorAll: () => [],
    });
    return elements.get(selector);
  }
  const json = data => ({ok: true, status: 200, json: async () => data});
  const browser = vm.createContext({
    location: {pathname: '/traffic', search: ''}, URLSearchParams, window: {},
    document: {hidden: false, querySelector: element, getElementById: id => element('#' + id),
      querySelectorAll: () => [], addEventListener() {}},
    HTMLButtonElement: class {}, matchMedia: () => ({matches: true}), setInterval() {},
    setTimeout(fn, ms) { return timers.push({fn, ms}); },
    AbortSignal: {timeout(ms) {
      const controller = new AbortController();
      deadlines.push({ms, controller});
      return controller.signal;
    }},
    async fetch(url, {method, signal}) {
      if (url === '/api/me') return json({role: 'viewer'});
      if (url === '/api/operations') return json({analyses: [], stage2: {}});
      requests.push({url, method, signal});
      if (requests.length > 1) return json([]);
      return new Promise((_, reject) => {
        signal.addEventListener('abort', () => reject(signal.reason), {once: true});
      });
    },
  });
  vm.runInContext(operations, browser);
  await vm.runInContext(fs.readFileSync(new URL('../ops/web/app.js', import.meta.url), 'utf8'), browser);
  timers.length = 0; // The ordinary results refresh also runs every 2000 ms.
  element('#iv-live-toggle').listeners.click();
  await new Promise(setImmediate);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/traffic/progress');
  assert.equal(requests[0].method, 'GET');
  assert.deepEqual(deadlines.map(deadline => deadline.ms), [5000]);
  const {controller} = deadlines[0];
  assert.equal(requests[0].signal, controller.signal, 'fetch must receive the live timeout signal');
  assert.equal(timers.length, 0);

  controller.abort(new DOMException('Timed out', 'TimeoutError'));
  await new Promise(setImmediate);
  assert.deepEqual(timers.map(timer => timer.ms), [2000]);
  await timers.shift().fn();
  assert.equal(requests.length, 2);
  assert.equal(requests[1].url, '/api/traffic/progress');
  assert.deepEqual(deadlines.map(deadline => deadline.ms), [5000, 5000]);
  assert.equal(requests[1].signal, deadlines[1].controller.signal);
  assert.notEqual(requests[1].signal, controller.signal);
  assert.deepEqual(timers.map(timer => timer.ms), [350]);
}
await testProgressTimeout();

console.log('traffic timeline UI: live timeout and retry, execution states, legacy verdicts, provenance, chronology, roles and escaping passed');
