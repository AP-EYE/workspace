// Synthetic rendering fixtures; no fixture is imported into the demo database.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const nodes = {'#chart-summary':{textContent:''},'#traffic-charts':{clientWidth:1100,innerHTML:''},'#chart-status-breakdown':{checked:false}};
const safe = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const ctx=vm.createContext({safe,kst:String,$:selector=>nodes[selector],window:{matchMedia:()=>({matches:false}),opsTestMode:true}});
vm.runInContext(fs.readFileSync(new URL('../ops/web/operations.js',import.meta.url),'utf8'),ctx);
const data={available:true,total:7,api_count:1,statuses:{'2xx':5,'4xx':1,'5xx':1},interval_seconds:60,latest_at:'2026-11-26T00:02:00Z',
  apis:[{api_id:'GET /api/notes',requests:7}],timeline:[
    {start:'2026-11-26T00:00:00Z',requests:3,client_errors:1,server_errors:0},
    {start:'2026-11-26T00:01:00Z',requests:null,client_errors:null,server_errors:null},
    {start:'2026-11-26T00:02:00Z',requests:4,client_errors:0,server_errors:1}]};
ctx.drawTrafficChart(data);
let html=nodes['#traffic-charts'].innerHTML;
assert.match(html,/class="chart-request-line"/);
assert.doesNotMatch(html,/class="chart-http-/);
const path=/<path d="([^"]*)" class="chart-request-line"/.exec(html)[1];
assert.equal((path.match(/M/g)||[]).length,2); // Keep the observed series separate; only the dashed connector spans missing records.
assert.match(html,/class="chart-request-gap"/);
assert.match(html,/기록 없는 구간 연결/);
assert.equal((html.match(/class="chart-request-point"/g)||[]).length,2);
assert.match(html,/관측 자료 없음/);
assert.match(html,/legend-total/);
assert.doesNotMatch(nodes['#chart-summary'].textContent,/서버 오류/);
assert.doesNotMatch(ctx.trafficChartPanel(),/type="checkbox" checked/);
nodes['#chart-status-breakdown'].checked=true;
ctx.drawTrafficChart(data);
html=nodes['#traffic-charts'].innerHTML;
assert.doesNotMatch(html,/class="chart-request-line"/);
assert.match(html,/chart-http-client/);
assert.match(html,/요청 거절 또는 요청 오류 \(4xx\)/);
assert.match(html,/서버 오류 \(5xx\)/);
assert.equal(nodes['#chart-summary'].textContent,'');  // summary line removed (#312); 5xx counts stay in the chart and table
data.apis[0].api_id='<img src=x onerror=bad>';
ctx.drawTrafficChart(data);
assert.doesNotMatch(nodes['#traffic-charts'].innerHTML,/<img/);
assert.match(nodes['#traffic-charts'].innerHTML,/&lt;img/);
nodes['#chart-status-breakdown'].checked=false;
data.timeline=[data.timeline[0]];
ctx.drawTrafficChart(data);
assert.equal((nodes['#traffic-charts'].innerHTML.match(/chart-request-point/g)||[]).length,1);
assert.doesNotMatch(nodes['#traffic-charts'].innerHTML,/chart-request-gap/);
assert.doesNotMatch(nodes['#traffic-charts'].innerHTML,/NaN|Infinity/);
console.log('traffic chart UI: default total line, observation gaps, optional HTTP breakdown, counts and escaping passed');
