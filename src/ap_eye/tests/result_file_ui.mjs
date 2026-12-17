// Contract fixtures are isolated from the live demo. Optional live input is read-only.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const safe = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const code = fs.readFileSync(new URL('../ops/web/operations.js', import.meta.url), 'utf8');
const ctx = vm.createContext({safe, kst:String, structuredClone});
vm.runInContext(code,ctx);
const row={id:'case-1',at:'2026-11-30T12:00:00Z',payload:{origin:'manual_replay',gold_truth:{outcome:'blocked'},result:{api_id:'GET /notes'}}};
const job={id:'job-1',state:'completed',saved_at:row.at,attempt:1,result:{status:'ok',analysis:{decision:'정상',reason:'차단됨',basis:{access:{state:'blocked'}},evidence:[]}},session:{events:[]}};
const build=()=>ctx.opsResultFileBuild([row],{[row.id]:job},{[row.id]:[job]},row.id);
const file=build(), roundtrip=ctx.opsResultFileValidate(JSON.parse(JSON.stringify(file)));
assert.equal(roundtrip.stage2[row.id].result.analysis.decision,'정상');
assert.equal(JSON.stringify(roundtrip.history[row.id][0]),JSON.stringify(job));
assert.equal(row.payload.cookie,undefined);
assert.throws(()=>ctx.opsResultFileValidate({...file,version:2}),/버전/);
assert.throws(()=>ctx.opsResultFileValidate({...file,analyses:[row,row]}),/ID/);
assert.throws(()=>ctx.opsResultFileValidate({...file,history:{}}),/이력/);
assert.throws(()=>ctx.opsResultFileValidate({...file,stage2:{}}),/결과/);
const crossLinked=structuredClone(file); crossLinked.history[row.id][0].analysis_id='another-request';
assert.throws(()=>ctx.opsResultFileValidate(crossLinked),/다른 요청/);
const withPolicy=structuredClone(file); withPolicy.stage2[row.id].result.analysis.basis.authorization={state:'unknown',reason:'권한 확인 필요'};
assert.equal(ctx.opsResultFileValidate(withPolicy).stage2[row.id].result.analysis.basis.authorization.state,'unknown');
const bad=structuredClone(file); bad.stage2[row.id].session.events=[null];
assert.throws(()=>ctx.opsResultFileValidate(bad),/세션/);
await assert.rejects(()=>ctx.opsResultFileRead({size:11*1024*1024}),/10 MB/);
await assert.rejects(()=>ctx.opsResultFileRead({size:3,text:async()=>'{x'}),/JSON/);
const hostile=JSON.parse(JSON.stringify(file).replace('"payload":{','"payload":{"__proto__":{},'));
assert.throws(()=>ctx.opsResultFileValidate(hostile),/허용되지/);
const redacted=ctx.opsResultFileRedact({password:'secret',headers:{Authorization:'Bearer SECRET',Cookie:'sid=SECRET'},note:'Bearer SECRET',path:'/x?api_key=SECRET&n=1'});
assert.doesNotMatch(JSON.stringify(redacted),/SECRET|"secret"/);
assert.match(redacted.path,/n=1/);
const html=ctx.opsInvestigationDetail(row,job,{role:'admin'},true,[job]);
assert.doesNotMatch(html,/id="iv-rerun"|data-result-state=/);
assert.match(html,/저장된 실행 이력/);

// Exercise actual mount handlers: invalid imports preserve the screen; archived polling and
// action binding remain inert; returning restores live updates. No network POST is available.
const els=new Map(), timers=[], requests=[], downloads=[];
const el=key=>{
  if (!els.has(key)) els.set(key,{value:key==='#analysis-search'?'':'all',textContent:'',innerHTML:'',listeners:{},isConnected:true,hidden:false,
    closest:()=>({insertAdjacentHTML(_position, html){el('#page').innerHTML+=html;}}),
    insertAdjacentHTML(_position, html){el('#page').innerHTML+=html;},setAttribute(n,v){this[n]=v;},
    querySelectorAll:()=>[],querySelector:()=>null,contains:()=>true,addEventListener(n,f){this.listeners[n]=f;}});
  return els.get(key);
};
const live={analyses:[row],stage2:{[row.id]:job},log_replay:true};
const replayRow={...row,id:'new-run',payload:{origin:'log_replay',api_id:'GET /replay',screen:{prefilter_passed:1}}};
const replayJob={id:'replay-job',state:'skipped'};
const replayData={analyses:[replayRow],stage2:{[replayRow.id]:replayJob},history:{[replayRow.id]:[replayJob]},parsed:1,evaluated:1};
const browser=vm.createContext({safe,kst:String,structuredClone,Blob,URLSearchParams,
  URL:{createObjectURL:blob=>{downloads.push(blob);return 'blob:test';},revokeObjectURL(){}},
  $:el,api:async path=>{requests.push(path);return path.startsWith('/api/traffic/log-replays/')?replayData:path.endsWith('/stage2')?{history:[job]}:live;},
  setTimeout:fn=>{timers.push(fn);return timers.length;},location:{pathname:'/traffic',search:''},
  document:{hidden:false,activeElement:null,getElementById:id=>el('#'+id),body:{append(){}},createElement:()=>({click(){},remove(){}})}});
vm.runInContext(code,browser);
let bindings=0; browser.binding=()=>bindings++;
vm.runInContext('opsBindStates = binding;',browser);
browser.opsMountInvestigation({role:'admin'},live);
assert.match(el('#page').innerHTML,/id="iv-export"/);
await el('#iv-export').listeners.click();
assert.equal(downloads.length,1);
const actual=JSON.parse(await downloads[0].text());
assert.equal(actual.analyses.length,1);
assert.equal(actual.history[row.id].length,1);
const importFile=async content=>el('#iv-import').listeners.change({target:{files:[{size:content.length,name:'case.json',text:async()=>content}],value:'case.json'}});
const filters = ['#analysis-search', '#analysis-api', '#analysis-outcome', '#analysis-ml', '#analysis-order'];
function setFilters() {
  const values = ['notes', 'GET /notes', 'replay', 'missing', 'asc'];
  filters.forEach((id, index) => { el(id).value = values[index]; });
  return values;
}
const filterValues = () => filters.map(id => el(id).value);
const reset = ['', 'all', 'all', 'all', 'asc'];
setFilters();
el('#analysis-clear').listeners.click();
assert.deepEqual(filterValues(), reset);
const previousFilters = setFilters();
const before=el('#iv-detail').innerHTML;
await importFile('{bad'); assert.equal(el('#iv-detail').innerHTML,before);
assert.deepEqual(filterValues(), previousFilters);
await importFile(JSON.stringify(actual));
assert.deepEqual(filterValues(), reset);
assert.equal(el('#iv-file-notice').hidden,false);
assert.doesNotMatch(el('#iv-detail').innerHTML,/id="iv-rerun"|data-result-state=/);
const count=requests.length, bound=bindings;
await timers[0]();
assert.equal(requests.length,count); assert.equal(bindings,bound);
await el('#iv-file-close').listeners.click();
assert.equal(el('#iv-file-notice').hidden,true);
assert.match(el('#iv-detail').innerHTML,/id="iv-rerun"/);
assert(bindings>bound);
assert.match(el('#page').innerHTML,/로그 다시 분석/);
browser.replayPost=async(url, body)=>{
  assert.equal(url,'/api/traffic/log-replays');
  assert.equal(body.text,'gateway test log');
  assert.match(el('#iv-file-status').textContent,/1차 선별 실행 중/);
  return {id:'run-1'};
};
vm.runInContext('opsPost = replayPost;',browser);
setFilters();
await el('#iv-replay').listeners.change({target:{files:[{size:16,name:'sample.log',text:async()=>'gateway test log'}],value:'sample.log'}});
assert.deepEqual(filterValues(), reset);
assert.match(el('#iv-file-name').textContent,/로그 재분석/);
assert.match(el('#iv-detail').innerHTML,/GET \/replay/);
assert.match(el('#iv-detail').innerHTML,/판정 LLM<\/strong><span class="iv-path-result">생략<\/span>/);
assert.match(el('#iv-counts').innerHTML,/전체/);
await el('#iv-export').listeners.click();
assert.equal(JSON.parse(await downloads[1].text()).analyses[0].id,replayRow.id);
live.analyses.push({...replayRow, id:'skipped-live', payload:{origin:'auto_window', api_id:'GET /live'}});
live.stage2['skipped-live'] = replayJob;
browser.location.search = '?analysis=skipped-live';
setFilters();
await el('#iv-file-close').listeners.click();
assert.equal(el('#iv-file-notice').hidden,true);
assert.deepEqual(filterValues(), reset);
assert.match(el('#iv-counts').innerHTML, /data-verdict-filter="skipped" aria-pressed="true"/);
assert.match(el('#analysis-results').innerHTML, /data-investigation-select="skipped-live" aria-pressed="true"/);
if (process.argv[2]) {
  const input=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));
  const archive=ctx.opsResultFileBuild(input.analyses,input.stage2,input.history,input.analyses[0]?.id);
  const imported=await ctx.opsResultFileRead({size:Buffer.byteLength(JSON.stringify(archive)),text:async()=>JSON.stringify(archive)});
  for (const r of imported.analyses) {
    assert.equal(JSON.stringify(imported.stage2[r.id]),JSON.stringify(ctx.opsResultFileRedact(input.stage2[r.id]??null)));
    assert.equal(JSON.stringify(imported.history[r.id]),JSON.stringify(ctx.opsResultFileRedact(input.history[r.id])));
    ctx.opsInvestigationDetail(r,imported.stage2[r.id],{role:'admin'},true,imported.history[r.id]);
  }
  console.log(`live stored results: ${imported.analyses.length} requests, ${Object.values(imported.history).reduce((n,h)=>n+h.length,0)} attempts preserved`);
}
console.log('result file UI: roundtrip, validation, redaction, read-only import, paused polling, failed import preservation and return passed');
