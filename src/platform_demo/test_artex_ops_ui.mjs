// Real Chromium + shipped ops assets; API fixtures, no target or model requests.
// PLAYWRIGHT_PACKAGE may point to an existing local Playwright package.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_PACKAGE || 'playwright');
const browser = await chromium.launch({headless:true, channel:process.env.PLAYWRIGHT_CHANNEL || undefined});
const page = await browser.newPage({viewport:{width:1440,height:1000}});
const errors = []; page.on('pageerror', e => errors.push(e.message));
let role = 'admin', started = 0, cancelled = 0, scans = [];
const record = (status, verdict = '보류') => ({id:'fixture-run', username:'fixture-admin', at:'2026-11-13T00:00:00Z',
  payload:{engine:'artex', status, state:'open', termination_confirmed:!['running','stopping','termination_unconfirmed'].includes(status),
    max_llm_calls:20, usage:{admitted_calls:3, accounting_complete:false},
    evidence_ref:status === 'running' ? null : 'fixture-run:evidence:1',
    result:{target:'브라우저 시험', requests_sent:1, execution:{scanner:'artex',llm_used:true},
      findings:[{verdict,path:'/notes/9',reason:'합성 화면 시험',evidence:[]}]}}});
await page.route('http://127.0.0.1:59912/**', async route => {
  const path = new URL(route.request().url()).pathname;
  const json = (body, status=200) => route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
  if (path === '/api/environment') return json({kind:'test',source:'ARTEX UI fixture'});
  if (path === '/api/me') return json({username:'fixture-admin',role});
  if (path === '/api/operations') return json({scans});
  if (path === '/api/scans/preview') {
    const request = route.request().postDataJSON();
    assert.equal(request.engine,'artex'); assert.equal(request.max_llm_calls,7);
    return json({plan_id:'fixture-plan',accounts:[{configured:true}],max_llm_calls:7,
      warnings:['짧은 보호 쿼리(page)는 응답 값과 겹칠 수 있습니다.','<img src=x onerror=bad>']});
  }
  if (path === '/api/scans/run') {
    assert.deepEqual(route.request().postDataJSON(),{plan_id:'fixture-plan',approved:true});
    started++; scans=[record('running')]; return json({id:'fixture-run',status:'queued'},202);
  }
  if (path === '/api/scans/fixture-run/cancel') {
    cancelled++; scans=[record('cancelled')]; scans[0].payload.cancel_requested_at='now';
    return json({id:'fixture-run',payload:scans[0].payload});
  }
  if (path === '/api/scans/fixture-run') return json({...scans[0],judgments:[{id:'history-1',payload:{verdict:'보류'}}]});
  const name = path === '/scan' ? 'index.html' : path.slice(1);
  if (['index.html','app.css','app.js','operations.js','environment.js','logo.png','fonts/PretendardVariable.woff2'].includes(name)) {
    const contentType = name.endsWith('.js') ? 'text/javascript' : name.endsWith('.css') ? 'text/css' : name.endsWith('.html') ? 'text/html' : name.endsWith('.png') ? 'image/png' : 'font/woff2';
    const asset = name === 'logo.png' ? '../ap_eye/dashboard/web/logo.png' : '../ap_eye/ops/web/'+name;
    return route.fulfill({contentType,body:await fs.readFile(new URL(asset,import.meta.url))});
  }
  return route.fulfill({status:404,body:''});
});
try {
  await page.goto('http://127.0.0.1:59912/scan');
  await page.locator('[name=engine]').waitFor();
  await page.locator('[name=engine]').selectOption('artex');
  await page.locator('[name=max_llm_calls]').fill('7');
  await page.locator('[name=config]').fill('{}');
  assert.equal(await page.locator('#ops-run-scan').isDisabled(),true);
  await page.getByRole('button',{name:'허용 범위 미리보기'}).click();
  await page.waitForFunction(() => document.querySelector('#ops-scan-status').textContent.includes('위 범위'));
  assert.ok((await page.locator('#ops-scan-preview [role=alert]').innerText()).includes('짧은 보호 쿼리(page)'));
  assert.equal(await page.locator('#ops-scan-preview img').count(),0);
  assert.equal(started,0);
  await page.locator('#ops-approve').check();
  await page.locator('[name=config]').fill('{"changed":true}');
  assert.equal(await page.locator('#ops-run-scan').isDisabled(),true);
  assert.equal(await page.locator('#ops-approve').isChecked(),false);
  await page.getByRole('button',{name:'허용 범위 미리보기'}).click();
  await page.waitForFunction(() => document.querySelector('#ops-scan-status').textContent.includes('위 범위'));
  await page.locator('#ops-approve').check(); await page.locator('#ops-run-scan').click();
  await page.locator('[data-scan-cancel]').waitFor();
  assert.equal(started,1);
  assert.equal(await page.locator('[name=engine]').inputValue(),'artex');
  assert.equal(await page.locator('[name=max_llm_calls]').inputValue(),'7');
  assert.equal(await page.locator('[name=config]').inputValue(),'{"changed":true}');
  assert.equal(await page.locator('#ops-approve').isChecked(),false);
  assert.equal(await page.locator('#ops-run-scan').isDisabled(),true);
  await page.locator('[data-scan-cancel]').click();
  await page.waitForFunction(() => document.querySelector('#ops-scan-results').textContent.includes('실제 종료 확인'));
  assert.equal(cancelled,1);
  await page.locator('[data-scan-history]').click();
  await page.waitForFunction(() => document.querySelector('[data-scan-history-result]').textContent.includes('history-1'));
  for (const [status,verdict] of [['completed','정상'],['completed','BOLA'],['failed','보류'],['termination_unconfirmed','보류']]) {
    scans=[record(status,verdict)]; await page.reload();
    await page.locator('[data-run-id]').waitFor();
    await page.getByText('근거 보기',{exact:true}).click();
    const text = await page.locator('#ops-scan-results').innerText();
    assert.ok(text.includes(verdict)); assert.ok(text.includes('토큰/비용 미확인'));
    assert.equal(await page.locator('[data-scan-cancel]').count(),0);
  }
  role='viewer'; scans=[record('running')]; await page.reload();
  await page.locator('[data-run-id]').waitFor();
  assert.equal(await page.locator('#ops-scan').count(),0);
  assert.equal(await page.locator('[data-scan-cancel]').count(),0);
  assert.equal(await page.locator('[data-rejudge]').count(),0);
  assert.equal(started,1); assert.equal(cancelled,1); assert.deepEqual(errors,[]);
  if (process.env.AP_EYE_UI_SCREENSHOT) await page.screenshot({path:process.env.AP_EYE_UI_SCREENSHOT,fullPage:true});
  console.log('PASS: Chromium approval reset, inputs retained after 202, cancel polling, history, verdict/failure rendering, viewer restrictions');
} finally { await browser.close(); }
