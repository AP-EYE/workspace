// Synthetic contract fixtures only. Live demo verification uses stored ES-backed results.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const safe = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const ctx = vm.createContext({safe, kst: String});
vm.runInContext(fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8'), ctx);
const status = job => ctx.opsInvestigationStatus(job);
assert.equal(status(null).key, 'not_run');
assert.equal(status(null).label, '2차 판정 없음');
assert.equal(status({state:'pending'}).label, '분석 대기');
assert.equal(status({state:'pending'}).key, 'pending');
assert.equal(status({state:'running'}).key, 'busy');
assert.equal(status({state:'failed'}).key, 'error');
assert.equal(status({state:'held'}).key, 'not_run');
assert.equal(status({state:'skipped'}).key, 'skipped'); // first stage passed it; not "not run"
// A queued job may still be waiting for context or terminate on facts alone.
for (const state of ['pending','running']) {
  assert.notEqual(ctx.opsInvestigationStages({}, {state}).steps.find(step => step.id === 'llm').state, '진행 중');
}
const firstPass = {analysis_id:'x', job_id:'job', run:1, state:'pending', steps:{filter:'done',ml:'skipped',jev:'done'}};
const deciding = {analysis_id:'x', job_id:'job', run:2, state:'running', steps:{rules:'running'}};
const otherRun = {...deciding, analysis_id:'y', job_id:'other', steps:{rules:'done',llm:'running'}};
const progress = ctx.opsLiveProgress([otherRun, deciding, firstPass], 'x', {id:'job'});
assert.equal(progress.steps.ml, 'skipped');
assert.equal(progress.steps.prefilter, 'done');
assert.equal(progress.steps.rules, 'running');
assert.equal(progress.steps.llm, undefined);
assert.equal(ctx.opsLiveProgress([otherRun], 'x', {id:'job'}), null);
assert.equal(ctx.opsLiveProgress([deciding,firstPass], 'x', {id:'retry'}), null);
assert.equal(ctx.opsLiveProgress([{...deciding, state:'completed', steps:{rules:'done'}}], 'x', {id:'job'}).steps.llm, 'skipped');
assert.equal(ctx.opsLiveProgress([otherRun], 'y', {id:'other'}).steps.llm, 'running');
const waitingForSession = ctx.opsLiveProgress([{...deciding, steps:{session:'running'}}], 'x', {id:'job'});
assert.equal(waitingForSession.steps.session, 'running');
assert.equal(waitingForSession.steps.llm, undefined);
assert.equal(ctx.opsLiveProgress([otherRun], null, null), null);
assert.equal(ctx.opsLiveProgress([{...firstPass, job_id:null, state:'running',steps:{filter:'running'}}], 'x', null).steps.filter, 'running');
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

const firstLive={id:'live-1',job:{state:'skipped'}}, secondLive={id:'live-2',job:{state:'running'}};
const firstPin=ctx.opsPinnedLiveRows([firstLive,secondLive],null);
assert.equal(firstPin.picked,secondLive.id);
assert.deepEqual(firstPin.rows.map(item=>item.id),[secondLive.id]);
const stablePin=ctx.opsPinnedLiveRows([secondLive,firstLive],firstPin.picked);
assert.equal(stablePin.picked,secondLive.id);
assert.deepEqual(stablePin.rows.map(item=>item.id),[secondLive.id]);
assert.equal(ctx.opsPinnedLiveRows([firstLive],null).rows.length,0);
const pendingJev={id:'live-3',payload:{routing:{reason:'jev_kept'}}};
firstLive.payload={routing:{reason:'rule_hit'}}; secondLive.payload={routing:{reason:'rule_hit'}};
assert.equal(ctx.opsLiveSavedSelection({analyses:[firstLive,secondLive,pendingJev],stage2:{'live-1':{state:'pending'},'live-2':{state:'running'},'live-3':{state:'pending'}}},null),pendingJev.id);
assert.equal(ctx.opsInvestigationFirst(row),'평가용 재생');
for (const [state, label] of [['pending','대기'],['running','중'],['failed','오류'],['skipped','생략']]) {
  const detail = ctx.opsInvestigationDetail(row,{state},{role:'analyst'});
  assert(detail.includes(`<h3>2차 분석 ${label}</h3>`));
  assert.doesNotMatch(detail,/2차 분석 분석/);
}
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
console.log('traffic timeline UI: execution states, legacy verdicts, provenance, chronology, roles and escaping passed');
