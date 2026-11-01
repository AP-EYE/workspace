// Existing reviewed modules are called through authenticated APIs. Opening a page never scans a target.
async function opsPost(url, body) {
  const response = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (response.status === 401) { location.href = '/login'; throw new Error('로그인이 필요합니다'); }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

const opsJson = (value) => `<pre class="ops-json">${safe(JSON.stringify(value, null, 2))}</pre>`;
const opsTime = (record) => record ? kst(record.at) : '미입력';
const opsState = { open: '미검토', reviewing: '검토 중', resolved: '조치 완료' };
const opsStatus = { ok: '평가 완료', insufficient_baseline: '정상 기준 부족', insufficient_data: '자료 부족', disabled: '규칙 비활성화', completed: '검사 완료', failed: '검사 실패', running: '검사 중' };

function trafficChartPanel() {
  return `<div class="traffic-chart-tools"><label>데이터 <select id="chart-source"><option value="auto">로컬 로그 우선</option><option value="local">로컬 게이트웨이</option><option value="imported">반영한 로그</option></select></label><div class="chart-range" role="group" aria-label="트래픽 표시 범위"><span>범위</span><button type="button" data-chart-range="60" aria-pressed="true">1h</button><button type="button" data-chart-range="360" aria-pressed="false">6h</button><button type="button" data-chart-range="1440" aria-pressed="false">24h</button><button type="button" data-chart-range="0" aria-pressed="false">전체</button></div><span id="chart-summary" role="status">로그를 읽고 있습니다</span></div><div id="traffic-charts"></div><p class="hint">최근 최대 5000줄·2MB의 로그 범위입니다. 빈 구간은 관측 자료 없음이며 0건 측정값이 아닙니다. 로컬 로그는 15초마다 다시 읽으며, 분석·검사는 실행하지 않습니다.</p>`;
}

function drawTrafficChart(data) {
  if (!data.available) {
    $('#chart-summary').textContent = data.reason;
    $('#traffic-charts').innerHTML = window.opsTestMode ? '<div class="empty"><strong>시험 요청 자료 없음</strong><p>Memos 게이트웨이를 통해 요청하면 표시됩니다.</p></div>' : '<div class="empty"><strong>실제 트래픽 미연결</strong><p>실제 API의 로그를 연결하면 표시됩니다. 데모·테스트 데이터는 표시하지 않습니다.</p></div>';
    return;
  }
  const status = data.statuses;
  if ($('#traffic-last-seen')) $('#traffic-last-seen').textContent = kst(data.latest_at);
  $('#chart-summary').textContent = `${data.environment === 'test' ? `${data.source_name} 시험 요청` : data.source === 'local' ? '로컬 게이트웨이' : '반영한 로그'} · 요청 ${data.total}건 · API ${data.api_count}개 · 4xx ${status['4xx'] || 0}건 · 5xx ${status['5xx'] || 0}건${data.observation_stale ? ' · 최근 2분 수신 없음: 마지막 관측 자료' : ''}`;
  const max = Math.max(...data.timeline.map((row) => row.requests || 0), 1);
  const ceiling = Math.max(4, Math.ceil(max / 4) * 4);
  const containerWidth = $('#traffic-charts').clientWidth;
  const plotWidth = window.matchMedia('(max-width: 850px)').matches ? containerWidth : containerWidth - 384;
  const height = 174, left = 40, top = 14;
  const width = Math.max(220, Math.floor(plotWidth) - left - 16);
  const svgWidth = width + left + 16;
  const count = data.timeline.length;
  const column = width / count;
  const y = (value) => top + height - value / ceiling * height;
  const lines = [0, 1, 2, 3, 4].map((index) => {
    const value = ceiling * index / 4;
    return `<line x1="${left}" x2="${left + width}" y1="${y(value)}" y2="${y(value)}" class="chart-grid"/><text x="${left - 8}" y="${y(value) + 4}" text-anchor="end">${value}</text>`;
  }).join('');
  const bars = data.timeline.map((row, index) => {
    if (row.requests === null) return '';
    const good = row.requests - row.client_errors - row.server_errors;
    const x = left + column * index + column * .15;
    const title = `${kst(row.start)} · 요청 ${row.requests}건 · 4xx ${row.client_errors}건 · 5xx ${row.server_errors}건`;
    return `<g><title>${safe(title)}</title>${[[good, 0, 'chart-good'], [row.client_errors, good, 'chart-client'], [row.server_errors, good + row.client_errors, 'chart-server']].map(([value, base, className]) => `<rect x="${x}" y="${y(base + value)}" width="${Math.max(1, column * .7)}" height="${value / ceiling * height}" class="${className}"/>`).join('')}</g>`;
  }).join('');
  const indices = [...new Set([0, Math.floor((count - 1) / 2), count - 1])];
  const ticks = indices.map((index) => `<text x="${left + column * (index + .5)}" y="212" text-anchor="${index === 0 ? 'start' : index === count - 1 ? 'end' : 'middle'}">${safe(kst(data.timeline[index].start).slice(11, 16))}</text>`).join('');
  const topCount = data.apis[0]?.requests || 1;
  const ranking = data.apis.map((row) => `<li><div><code>${safe(row.api_id)}</code><strong>${row.requests}건</strong></div><div class="rank-track"><span style="width:${row.requests / topCount * 100}%"></span></div></li>`).join('');
  $('#traffic-charts').innerHTML = `<p class="chart-period">최근 관측 ${safe(kst(data.latest_at))} · ${data.interval_seconds / 60}분 단위${data.truncated ? ' · 로그 일부만 읽음' : ''}${data.failed ? ` · 해석 실패 ${data.failed}줄 제외` : ''}${data.stale ? ' · 명세 변경 전 분류, 로그 재반영 필요' : ''}</p><div class="traffic-chart-layout"><section><h3>시간별 요청량</h3><div class="chart-scroll"><svg viewBox="0 0 ${svgWidth} 238" role="img" aria-label="시간별 API 요청 ${data.total}건. 상세 수치는 아래 표에서 확인할 수 있습니다">${lines}${bars}${ticks}</svg></div><p class="chart-legend"><span class="legend-good">1xx~3xx</span><span class="legend-client">4xx</span><span class="legend-server">5xx</span></p></section><section><h3>API별 요청량 상위 10개</h3><ol class="api-ranking">${ranking}</ol></section></div><details class="chart-data"><summary>구간별 수치 보기</summary><div class="table-wrap"><table><thead><tr><th>구간 시작</th><th>요청</th><th>4xx</th><th>5xx</th></tr></thead><tbody>${data.timeline.map((row) => `<tr><td>${safe(kst(row.start))}</td><td>${row.requests ?? '관측 자료 없음'}</td><td>${row.client_errors ?? '-'}</td><td>${row.server_errors ?? '-'}</td></tr>`).join('')}</tbody></table></div></details>`;
}

function bindTrafficChart() {
  let request = 0;
  let minutes = '60';
  let chartData = null;
  let resizeTimer;
  async function refresh() {
    const current = ++request;
    try {
      const data = await api(`/api/traffic/chart?minutes=${minutes}&source=${$('#chart-source').value}`);
      if (current === request) { chartData = data; drawTrafficChart(data); }
    } catch (error) {
      if (current === request) $('#chart-summary').textContent = `그래프를 불러오지 못했습니다: ${error.message}`;
    }
  }
  document.querySelectorAll('[data-chart-range]').forEach((button) => button.addEventListener('click', () => {
    minutes = button.dataset.chartRange;
    document.querySelectorAll('[data-chart-range]').forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
    refresh();
  }));
  $('#chart-source').addEventListener('change', refresh);
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (chartData) drawTrafficChart(chartData); }, 150);
  });
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 15000);
}

function opsResults(rows, kind, user) {
  if (!rows.length) return '<p class="hint">아직 결과가 없습니다.</p>';
  return rows.map((row) => {
    const data = row.payload;
    const result = data.result;
    const title = kind === 'analysis' ? `${result?.api_id || ''} · ${result?.alert === true ? '이상 징후' : result?.alert === false ? '알림 없음' : '평가 유보'}` : (result?.target || '읽기 검사');
    const state = data.state || 'open';
    const control = user.role === 'viewer' ? `<span>${opsState[state]}</span>` : `<select aria-label="조치 상태" data-result-state="${safe(row.id)}">${Object.entries(opsState).map(([key, name]) => `<option value="${key}"${state === key ? ' selected' : ''}>${name}</option>`).join('')}</select>`;
    const evidence = kind === 'scan' && result ? result.findings.map((finding) => `<article class="inventory-row"><strong>${safe(finding.verdict)}</strong> <code>${safe(finding.path)}</code><p>${safe(finding.reason)}</p>${opsJson({ policy: finding.access_policy, evidence: finding.evidence })}</article>`).join('') : opsJson(result || { error: data.error });
    return `<article class="inventory-row"><div class="inventory-heading"><strong>${safe(title)}</strong><span>${safe(opsStatus[result?.status || data.status] || '')}</span>${control}<span class="save-status" role="status"></span></div><p class="hint">${safe(kst(row.at))} · 실행자 ${safe(row.username)}${data.batch_id ? ' · 입력 배치 ' + safe(data.batch_id) : ''}${kind === 'analysis' && data.rules_digest ? ' · 검증 규칙 해시 ' + safe(data.rules_digest) : ''}${kind === 'analysis' && data.rules_revision ? ' · 검증 당시 적용본 ' + safe(data.rules_revision) : ''}</p><details><summary>근거 보기</summary>${kind === 'scan' && result ? `<p>${safe(result.authorized_scope)} · 실제 GET ${safe(result.requests_sent)}회</p>` : ''}${evidence}</details></article>`;
  }).join('');
}

function opsBindStates() {
  document.querySelectorAll('[data-result-state]').forEach((select) => {
    let previous = select.value;
    select.addEventListener('change', async () => {
      select.disabled = true;
      const status = select.parentElement.querySelector('.save-status');
      try { await opsPost(`/api/results/${encodeURIComponent(select.dataset.resultState)}/state`, { state: select.value }); previous = select.value; status.textContent = '저장됨'; }
      catch (error) { select.value = previous; status.textContent = error.message; }
      finally { select.disabled = false; }
    });
  });
}

async function opsLoadFile(input, textarea) {
  const file = input.files[0];
  if (!file) return;
  if (file.size > 2_000_000) throw new Error('파일은 2MB 이하로 선택하세요');
  textarea.value = await file.text();
  textarea.dispatchEvent(new Event('input'));
}

function opsInputStatus(data) {
  const spec = data.input.spec;
  const traffic = data.input.traffic;
  const batch = traffic?.payload;
  const source = `${batch?.source_name || '미반영'}${batch?.environment === 'test' ? ' · 시험 요청' : ''}`;
  const count = (value, unit) => Number.isInteger(value) && value >= 0 ? `${safe(value)}${unit}` : '미집계';
  const gatewayState = traffic?.stale ? '재반영 필요' : traffic ? '반영됨' : data.local_gateway_available ? '파일 확인·반영 대기' : '반영 기록 없음';
  return `<div class="input-status-grid"><section class="input-status-card" aria-label="명세 입력 상태"><header><h3>OpenAPI·Swagger 명세</h3><span class="input-state">${spec ? '반영됨' : '반영 기록 없음'}</span></header><dl><dt>최근 반영 API</dt><dd data-input-count="apis">${count(spec?.payload?.apis, '개')}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(spec))}</dd></dl><p class="hint">검증을 통과한 명세만 반영합니다. 기존 CLI로 넣은 API는 이 반영 기록에 포함되지 않습니다.</p></section>`
    + `<section class="input-status-card" aria-label="게이트웨이 입력 상태"><header><h3>게이트웨이 로그</h3><span class="input-state${traffic?.stale ? ' input-state-warning' : ''}">${safe(gatewayState)}</span></header><p class="input-source">출처 ${safe(source)}</p><div class="input-counts"><div><span>받은 로그</span><strong data-input-count="received">${count(batch?.received, '줄')}</strong></div><div><span>해석 성공</span><strong data-input-count="parsed">${count(batch?.parsed, '건')}</strong></div><div><span>해석 실패</span><strong data-input-count="failed">${count(batch?.failed, '줄')}</strong></div><div><span>분석용 입력</span><strong data-input-count="analyzable">${count(batch?.analyzable, '건')}</strong></div></div><dl><dt>마지막 요청</dt><dd>${batch?.last_seen ? safe(kst(batch.last_seen)) : '관측 기록 없음'}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(traffic))}</dd><dt>로컬 로그 파일</dt><dd>${data.local_gateway_available ? '파일 확인됨·수동 반영' : '미설정 또는 파일 없음'}</dd></dl></section></div>`
    + '<p class="input-status-note">건수는 최근 성공적으로 반영한 배치 기준이며 누적 수집량이 아닙니다. 해석 실패도 해당 배치 안의 실패 수이고, 거부된 입력은 포함하지 않습니다. 로컬 로그 반영은 최대 5000줄·2MB이며 자동 감시나 연결 상태 진단을 실행하지 않습니다.</p>'
    + (traffic?.stale ? '<p class="form-error">명세 경로가 변경됐습니다. 분석 전에 게이트웨이 로그를 다시 반영하세요.</p>' : '');
}

async function opsRefreshInputStatus() {
  const status = $('#ops-input-status');
  try {
    const data = await api('/api/operations');
    if (status) status.innerHTML = opsInputStatus(data);
  } catch (error) {
    if (status) {
      let message = status.querySelector('[data-input-refresh-error]');
      if (!message) {
        message = document.createElement('p');
        message.className = 'form-error';
        message.setAttribute('data-input-refresh-error', '');
        status.append(message);
      }
      message.textContent = '입력은 반영됐지만 상태를 다시 읽지 못했습니다. 새로고침해서 확인하세요.';
    }
  }
}

function opsInputs(user, data) {
  const status = `<div id="ops-input-status" role="region" aria-label="최근 입력 반영 상태" aria-live="polite">${opsInputStatus(data)}</div>`;
  if (user.role === 'viewer') return card('입력 연결 상태', status);
  return card('명세·게이트웨이 입력', status + `<button type="button" id="ops-local-gateway" ${data.local_gateway_available ? '' : 'disabled'}>현재 로컬 게이트웨이 로그 반영</button><p class="hint">${data.local_gateway_available ? '로그 파일 확인됨. 최근 최대 5000줄·2MB를 읽어 분석 입력 배치를 교체합니다.' : '실제 API 로그 경로가 미설정이거나 파일이 없습니다. 데모 로그는 사용하지 않습니다.'}</p><p id="ops-local-status" role="status"></p><div class="ops-columns">${[['spec', 'OpenAPI·Swagger 명세', '명세 전체를 교체하고 추가·변경·삭제를 반영합니다.'], ['gateway', '게이트웨이 JSONL 로그', '최대 5000건. 분석용 입력 배치를 교체합니다. 요청·응답 본문과 헤더는 보관하지 않습니다.']].map(([key, title, note]) => `<form class="ops-form" data-input-kind="${key}"><h3>${title}</h3><p class="hint">${note}</p><input type="file" aria-label="${title} 파일"><textarea aria-label="${title}" rows="7" required placeholder="파일을 선택하거나 내용을 붙여 넣으세요"></textarea>${key === 'spec' ? '<label><input type="checkbox" required> 기존 명세 전체를 이 문서로 교체합니다</label>' : ''}${key === 'gateway' ? opsRealSourceFields() : ''}<button type="submit">반영</button><p class="save-status" role="status"></p></form>`).join('')}</div>`);
}

function opsRealSourceFields() {
  if (window.opsTestMode) return '<input type="hidden" name="source_name" value="Memos test"><input type="checkbox" name="confirmed_real" hidden disabled><p class="hint">시험 출처로만 반영합니다. 운영 트래픽으로 지정할 수 없습니다.</p>';
  return '<label>실제 API·서비스 이름<input name="source_name" maxlength="200" required placeholder="로그를 수집한 실제 API 이름"></label><label><input name="confirmed_real" type="checkbox" required> 내장 데모·테스트 요청이 아닌 실제 API 로그임을 확인했습니다</label>';
}

function opsBindInputs() {
  $('#ops-local-gateway')?.addEventListener('click', async () => {
    const button = $('#ops-local-gateway'); button.disabled = true;
    try { const result = await opsPost('/api/inputs/gateway-local', {}); $('#ops-local-status').textContent = `반영 완료: 해석 ${result.parsed}건 · 실패 ${result.failed}건 · 사용자 분석 가능 ${result.analyzable}건. 목록과 분석 대상은 새로고침하면 갱신됩니다.`; await opsRefreshInputStatus(); }
    catch (error) { $('#ops-local-status').textContent = error.message; }
    finally { button.disabled = false; }
  });
  document.querySelectorAll('[data-input-kind]').forEach((form) => {
    const textarea = form.querySelector('textarea');
    const status = form.querySelector('.save-status');
    form.querySelector('[type=file]').addEventListener('change', async (event) => {
      try { await opsLoadFile(event.target, textarea); } catch (error) { status.textContent = error.message; }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const button = form.querySelector('button'); button.disabled = true;
      try { const body = { text: textarea.value }; if (form.dataset.inputKind === 'gateway') { body.source_name = form.elements.source_name.value; body.confirmed_real = form.elements.confirmed_real.checked; } const result = await opsPost(`/api/inputs/${form.dataset.inputKind}`, body); status.textContent = (form.dataset.inputKind === 'spec' ? `명세 API ${result.apis}개 반영 완료` : `로그 ${result.received}건 중 해석 ${result.parsed}건 · 실패 ${result.failed}건 · 사용자 분석 가능 ${result.analyzable}건`) + '. 목록과 분석 대상은 새로고침하면 갱신됩니다.'; await opsRefreshInputStatus(); }
      catch (error) { status.textContent = error.message; }
      finally { button.disabled = false; }
    });
  });
}

function opsRuleEditorAdd(config, name, template) {
  if (!/^[a-z][a-z0-9_]{0,63}$/.test(name)) throw new Error('규칙 이름은 영문 소문자·숫자·밑줄만 사용할 수 있습니다');
  if (Object.hasOwn(config.rules, name)) throw new Error('이미 있는 규칙 이름입니다');
  if (!Object.hasOwn(config.rules, template)) throw new Error('복사할 규칙을 선택하세요');
  const copy = JSON.parse(JSON.stringify(config));
  copy.rules[name] = JSON.parse(JSON.stringify(config.rules[template]));
  copy.rules[name].enabled = false; // The operator must review and explicitly enable a new rule.
  copy.rules[name].description = name;
  return copy;
}

function opsRuleChanges(before, after) {
  const oldRules = before.rules, newRules = after.rules;
  const added = Object.keys(newRules).filter((name) => !Object.hasOwn(oldRules, name));
  const removed = Object.keys(oldRules).filter((name) => !Object.hasOwn(newRules, name));
  const changed = Object.keys(newRules).filter((name) => Object.hasOwn(oldRules, name) &&
    JSON.stringify(newRules[name]) !== JSON.stringify(oldRules[name]));
  return [`추가: ${added.join(', ') || '없음'}`, `수정: ${changed.join(', ') || '없음'}`,
    `삭제: ${removed.join(', ') || '없음'}`,
    `기준값·변수·구간 설정: ${['limits', 'event_variables', 'derived_metrics', 'window_seconds', 'min_normal_windows']
      .some((key) => JSON.stringify(before[key]) !== JSON.stringify(after[key])) ? '변경' : '동일'}`].join(' · ');
}

const opsMetricNames = {requests: '요청 수', distinct_ids: '서로 다른 객체 수', distinct_ratio: '서로 다른 객체 비율',
  median_gap_seconds: '요청 간격 중앙값', error_ratio: '오류 응답 비율'};
const opsRuleNames = {many_objects: '여러 객체 조회', burst: '요청 급증', denials: '거부 응답 증가'};
const opsComparisons = {lt: '<', lte: '≤', eq: '=', gte: '≥', gt: '>'};
const opsMetrics = (config) => [...Object.keys(opsMetricNames), ...Object.keys(config.event_variables), ...Object.keys(config.derived_metrics)];
const opsEventFields = {status: '응답 상태 코드', record_id: '객체 ID', actor: '요청자 ID', api_id: 'API ID', timestamp: '요청 시각'};
const opsEventModes = [
  ['count', '전체 요청 수'], ['distinct:status', '상태 코드 종류 수'],
  ['distinct:record_id', '서로 다른 객체 ID 수'], ['distinct:actor', '서로 다른 요청자 수'],
  ['distinct:api_id', '서로 다른 API 수'], ['distinct:timestamp', '서로 다른 요청 시각 수'],
  ['span_seconds:timestamp', '첫 요청~마지막 요청 간격(초)'],
  ...['sum', 'avg', 'min', 'max'].map((op) => [`${op}:status`, `${{sum:'합계',avg:'평균',min:'최솟값',max:'최댓값'}[op]} 상태 코드`]),
  ...Object.entries(opsEventFields).map(([key, label]) => [`count_if:${key}`, `${label} 조건 일치 횟수`])
];
const opsIdentifier = /^[a-z][a-z0-9_]{0,63}$/;
const opsReserved = new Set([...Object.keys(opsMetricNames), 'identified_requests', 'api_id', 'actor', 'start', 'end', 'duration_seconds']);
function opsVariableName(config, name, section) {
  if (!opsIdentifier.test(name) || opsReserved.has(name) || Object.hasOwn(config[section === 'event_variables' ? 'derived_metrics' : 'event_variables'], name))
    throw new Error('변수 이름은 다른 지표·예약된 이름과 겹치지 않는 영문 소문자·숫자·밑줄이어야 합니다');
  if (!Object.hasOwn(config[section], name) && Object.keys(config[section]).length >= 64)
    throw new Error('변수는 종류별 최대 64개입니다');
}
function opsEventVariableUpdate(config, name, spec) {
  opsVariableName(config, name, 'event_variables');
  const mode = `${spec.aggregate}${spec.field ? ':' + spec.field : ''}`;
  if (!opsEventModes.some(([key]) => key === mode)) throw new Error('집계 방식이나 필드를 확인하세요');
  if (Object.keys(spec).sort().join(',') !== (spec.aggregate === 'count_if' ? 'aggregate,compare,field,value' :
      spec.aggregate === 'count' ? 'aggregate' : 'aggregate,field'))
    throw new Error('집계 방식에 맞지 않는 필드가 있습니다');
  if (spec.aggregate === 'count_if') {
    const numeric = spec.field === 'status';
    if (!(numeric ? ['eq', 'ne', 'gt', 'gte', 'lt', 'lte'] : ['eq', 'ne']).includes(spec.compare))
      throw new Error('이 필드에서 사용할 수 없는 비교입니다');
    if (numeric ? (typeof spec.value !== 'number' || !Number.isFinite(spec.value)) :
        spec.field === 'record_id' ? (spec.value !== null && typeof spec.value !== 'string' && !Number.isInteger(spec.value)) :
        (typeof spec.value !== 'string' || !spec.value.trim())) throw new Error('비교할 값을 확인하세요');
    if (spec.field === 'timestamp' && !/[zZ]|[+-]\d\d:\d\d$/.test(spec.value))
      throw new Error('요청 시각에는 시간대를 넣으세요');
  }
  const copy = JSON.parse(JSON.stringify(config));
  copy.event_variables[name] = spec;
  return copy;
}
function opsDerivedMetricUpdate(config, name, expression) {
  opsVariableName(config, name, 'derived_metrics');
  if (!['add', 'sub', 'mul', 'div'].includes(expression.op) || !Array.isArray(expression.args) || expression.args.length !== 2)
    throw new Error('계산 방식을 확인하세요');
  for (const operand of expression.args) {
    if ('const' in operand) {
      if (Object.keys(operand).length !== 1 || typeof operand.const !== 'number' || !Number.isFinite(operand.const) || Math.abs(operand.const) > 1e12)
        throw new Error('계산할 고정값을 확인하세요');
    } else if (Object.keys(operand).length !== 1 || !opsMetrics(config).includes(operand.metric) && operand.metric !== name)
      throw new Error('계산할 지표를 확인하세요');
  }
  const copy = JSON.parse(JSON.stringify(config));
  copy.derived_metrics[name] = expression;
  const visiting = new Set(), checked = new Set();
  const visit = (key) => {
    if (visiting.has(key)) throw new Error('계산 변수가 자기 자신을 참조하는 순환 정의입니다');
    if (checked.has(key)) return;
    visiting.add(key);
    const walk = (node) => {
      if (node.metric && Object.hasOwn(copy.derived_metrics, node.metric)) visit(node.metric);
      (node.args || []).forEach(walk);
    };
    walk(copy.derived_metrics[key]); visiting.delete(key); checked.add(key);
  };
  Object.keys(copy.derived_metrics).forEach(visit);
  return copy;
}
function opsVariableDelete(config, section, name) {
  if (!['event_variables', 'derived_metrics'].includes(section) || !Object.hasOwn(config[section], name))
    throw new Error('변수를 찾을 수 없습니다');
  const referenced = (node) => node && typeof node === 'object' &&
    (node.metric === name || Object.values(node).some(referenced));
  if (referenced(config.limits) || referenced(config.rules) ||
      Object.entries(config.derived_metrics).some(([key, expr]) => key !== name && referenced(expr)))
    throw new Error('이 변수는 규칙·평소 기준·다른 계산 변수에서 사용 중입니다');
  const copy = JSON.parse(JSON.stringify(config));
  delete copy[section][name];
  return copy;
}
function opsVariableList(config, editRules) {
  const rows = (section) => Object.entries(config[section]).map(([name, spec]) =>
    `<div class="variable-row"><strong>${safe(name)}</strong><span>${safe(section === 'event_variables' ?
      `${opsEventModes.find(([key]) => key === `${spec.aggregate}${spec.field ? ':' + spec.field : ''}`)?.[1] || spec.aggregate}${spec.aggregate === 'count_if' ? ` · ${opsComparisons[spec.compare] || (spec.compare === 'ne' ? '≠' : spec.compare)} ${spec.value === null ? '값 없음' : spec.value}` : ''}` :
      `${{add:'더하기',sub:'빼기',mul:'곱하기',div:'나누기'}[spec.op] || '계산'} · ${spec.args?.map((arg) => arg.metric || arg.const).join(', ') || '중첩 계산식'}`)}</span>${editRules ? `<button type="button" data-variable-edit="${section}" data-name="${safe(name)}">편집</button><button type="button" data-variable-delete="${section}" data-name="${safe(name)}">삭제</button>` : ''}</div>`).join('');
  return `<div id="ops-variable-list"><p class="hint">기본 지표: ${Object.values(opsMetricNames).join(' · ')}. 추가한 변수는 규칙의 관찰 지표로 사용할 수 있어요.</p>
    ${rows('event_variables')}${rows('derived_metrics')}</div>`;
}
function opsEventVariableForm(config, name = '') {
  const spec = config.event_variables[name] || {aggregate: 'count'};
  const mode = `${spec.aggregate}${spec.field ? ':' + spec.field : ''}`;
  return `<form id="ops-variable-form" class="ops-form rule-edit-form" data-kind="event_variables"><h3>집계 변수 정의</h3>
    <label>변수 이름<input name="variable_name" required ${name ? 'readonly' : ''} value="${safe(name)}" placeholder="not_found_count"></label>
    <label>집계 방식<select name="mode">${opsEventModes.map(([key, label]) => `<option value="${key}"${key === mode ? ' selected' : ''}>${safe(label)}</option>`).join('')}</select></label>
    <div data-event-filter ${spec.aggregate === 'count_if' ? '' : 'hidden'}><label>비교<select name="compare">${Object.entries({eq:'=', ne:'≠', gt:'>', gte:'≥', lt:'<', lte:'≤'}).map(([op, label]) => `<option value="${op}"${spec.compare === op ? ' selected' : ''}>${label}</option>`).join('')}</select></label>
    <label>비교할 값<input name="filter_value" ${spec.field === 'status' ? 'type="number"' : ''} value="${safe(spec.value ?? '')}" placeholder="예: 404"></label><label ${spec.field === 'record_id' ? '' : 'hidden'}><input name="missing" type="checkbox" ${spec.value === null && spec.aggregate === 'count_if' ? 'checked' : ''}> 객체 ID가 없는 요청</label></div>
    <p class="hint">집계 가능한 입력은 요청 시각·API·가명 요청자·객체 ID·상태 코드로 제한됩니다. 비밀값·본문은 사용할 수 없어요.</p>
    <div class="rule-edit-actions"><button type="submit">변수 반영</button><button type="button" data-variable-cancel>취소</button></div><p role="status"></p></form>`;
}
function opsDerivedMetricForm(config, name = '') {
  const expr = config.derived_metrics[name];
  if (expr && (!Array.isArray(expr.args) || expr.args.some((arg) => !('metric' in arg || 'const' in arg))))
    return '<p class="hint">중첩 계산식은 이 화면에서 수정할 수 없어요. 기존 정의는 유지됩니다.</p><button type="button" data-variable-cancel>닫기</button>';
  const options = opsMetrics(config).filter((key) => key !== name).map((key) => `<option value="${safe(key)}">${safe(opsMetricNames[key] || key)}</option>`).join('');
  const operand = (side, arg) => `<label>${side === 'left' ? '왼쪽' : '오른쪽'} 값<select name="${side}_kind"><option value="metric"${arg?.metric ? ' selected' : ''}>관찰 지표</option><option value="const"${'const' in (arg || {}) ? ' selected' : ''}>고정 숫자</option></select></label>
    <label>지표<select name="${side}_metric">${options.replace(`value="${safe(arg?.metric)}"`, `value="${safe(arg?.metric)}" selected`)}</select></label>
    <label>숫자<input name="${side}_const" type="number" step="any" value="${safe(arg?.const ?? 0)}"></label>`;
  return `<form id="ops-variable-form" class="ops-form rule-edit-form" data-kind="derived_metrics"><h3>계산 변수 정의</h3>
    <label>변수 이름<input name="variable_name" required ${name ? 'readonly' : ''} value="${safe(name)}" placeholder="not_found_rate"></label>
    ${operand('left', expr?.args[0] || {metric:'requests'})}
    <label>계산<select name="operation">${Object.entries({add:'+', sub:'−', mul:'×', div:'÷'}).map(([op, label]) => `<option value="${op}"${expr?.op === op ? ' selected' : ''}>${label}</option>`).join('')}</select></label>
    ${operand('right', expr?.args[1] || {const:1})}
    <div class="rule-edit-actions"><button type="submit">변수 반영</button><button type="button" data-variable-cancel>취소</button></div><p role="status"></p></form>`;
}
function opsRuleCondition(config, condition) {
  const metric = opsMetricNames[condition.metric] || condition.metric;
  const target = 'limit' in condition ? `평소 ${config.limits[condition.limit]?.quantile * 100}백분위`
    : `${condition.value}`;
  return `${metric} ${opsComparisons[condition.op]} ${target}`;
}
function opsRuleList(config, editRules, active = true) {
  return `<div ${active ? 'id="ops-rule-list" ' : ''}class="rule-list">${Object.entries(config.rules).map(([name, rule]) =>
    `<div class="rule-row"><div><strong>${safe(rule.description || opsRuleNames[name] || name)}</strong> <span class="rule-id">${safe(name)}</span>
      <p>${safe('all' in rule ? rule.all.map((item) => opsRuleCondition(config, item)).join(' 그리고 ') : '복합 조건 · 설정은 별도 검토 필요')}</p></div>
      <span>${rule.enabled ? '사용 중' : '꺼짐'}</span><span>${rule.alert ? '이상 알림' : '관찰만'}</span>
      ${editRules ? `<button type="button" data-rule-edit="${safe(name)}">편집</button>` : ''}</div>`).join('')}</div>`;
}
function opsRuleReplayResult(result) {
  const verdict = result.alert === true ? '이상 징후' : result.alert === false ? '알림 없음' : '평가 유보';
  const signals = Object.entries(result.signals || {}).map(([name, signal]) =>
    `<div class="variable-row"><strong>${safe(opsRuleNames[name] || name)}</strong><span>${signal.matched ? '조건 일치' : '조건 미일치'} · ${safe(Object.entries(signal.observed || {}).map(([metric, value]) =>
      `${opsMetricNames[metric] || metric}: ${value}`).join(' · ') || '관측값 없음')}</span></div>`).join('');
  return `<div class="ops-rule-result"><strong>${verdict}</strong><p class="hint">규칙 일치는 트래픽 이상 신호이며 BOLA 확정 판정이 아닙니다.${result.reason ? ` · ${safe(result.reason)}` : ''}</p>${signals}</div>`;
}
function opsRuleConditionEditor(config, condition) {
  const metric = condition.metric || config.limits[condition.limit]?.metric || opsMetrics(config)[0];
  const source = 'value' in condition ? 'fixed' : 'normal';
  const limits = Object.entries(config.limits).filter(([, value]) => value.metric === metric);
  const selected = condition.limit && limits.some(([key]) => key === condition.limit) ? condition.limit : limits[0]?.[0];
  return `<div class="rule-condition" data-condition><label>관찰 지표<select data-rule-metric>${opsMetrics(config).map((key) =>
    `<option value="${safe(key)}"${key === metric ? ' selected' : ''}>${safe(opsMetricNames[key] || key)}</option>`).join('')}</select></label>
    <label>비교<select data-rule-op>${Object.entries(opsComparisons).map(([op, symbol]) =>
      `<option value="${op}"${op === condition.op ? ' selected' : ''}>${symbol}</option>`).join('')}</select></label>
    <label>비교 대상<select data-rule-source><option value="normal"${source === 'normal' ? ' selected' : ''}>평소 기준</option><option value="fixed"${source === 'fixed' ? ' selected' : ''}>고정 숫자</option></select></label>
    <label data-normal ${source === 'fixed' ? 'hidden' : ''}>평소 기준<select data-rule-limit>${limits.map(([key]) =>
      `<option value="${safe(key)}" data-limit="${safe(key)}"${key === selected ? ' selected' : ''}>${safe(key)}</option>`).join('')}<option value="__new__"${!selected ? ' selected' : ''}>새 기준 만들기</option></select></label>
    <label data-normal ${source === 'fixed' ? 'hidden' : ''}>기준 백분위 (%)<input data-quantile type="number" min="0.1" max="99.9" step="any" value="${safe((config.limits[selected]?.quantile || .95) * 100)}"></label>
    <label data-fixed ${source === 'normal' ? 'hidden' : ''}>고정값<input data-rule-value type="number" step="any" value="${safe(condition.value ?? 0)}"></label>
    <button type="button" data-remove-condition aria-label="조건 삭제">삭제</button></div>`;
}
function opsRuleEditForm(config, name) {
  const rule = config.rules[name];
  return `<form id="ops-rule-edit-form" class="ops-form rule-edit-form" data-name="${safe(name)}"><h3>${safe(name)} 규칙 편집</h3>
    <label>규칙 설명<input name="description" maxlength="200" required value="${safe(rule.description || opsRuleNames[name] || name)}"></label>
    <label><input name="enabled" type="checkbox"${rule.enabled ? ' checked' : ''}> 이 규칙 사용</label>
    <label>일치했을 때<select name="alert"><option value="true"${rule.alert ? ' selected' : ''}>이상 알림</option><option value="false"${!rule.alert ? ' selected' : ''}>관찰만 (알림 없음)</option></select></label>
    ${'all' in rule ? `<p class="hint">아래 조건이 모두 맞으면 규칙이 일치합니다. 평소 기준을 바꾸면 같은 기준을 쓰는 다른 규칙에도 반영돼요.</p><div id="ops-condition-list">${rule.all.map((item) => opsRuleConditionEditor(config, item)).join('')}</div><button type="button" data-add-condition>조건 추가</button>`
      : '<p class="hint">이 규칙은 복합 조건입니다. 현재 화면에서는 설명·사용·알림만 수정할 수 있고 조건식은 유지됩니다.</p>'}
    <div class="rule-edit-actions"><button type="submit">변경사항 반영</button><button type="button" data-cancel-rule>취소</button></div>
    <p class="save-status" role="status"></p></form>`;
}
function opsRuleEditorUpdate(config, name, values) {
  if (!Object.hasOwn(config.rules, name)) throw new Error('규칙을 찾을 수 없습니다');
  const description = values.description.trim();
  if (!description || description.length > 200) throw new Error('규칙 설명은 1~200자로 입력하세요');
  if (typeof values.enabled !== 'boolean' || typeof values.alert !== 'boolean') throw new Error('사용·알림 설정을 확인하세요');
  const copy = JSON.parse(JSON.stringify(config));
  const rule = copy.rules[name];
  rule.description = description;
  rule.enabled = values.enabled;
  rule.alert = values.alert;
  if ('all' in rule) {
    if (!Array.isArray(values.conditions) || !values.conditions.length || values.conditions.length > 16)
      throw new Error('조건을 1~16개 선택하세요');
    const touched = new Map();
    rule.all = values.conditions.map(({metric, source, limit, op, quantile, value}) => {
      if (!Object.hasOwn(opsComparisons, op)) throw new Error('조건 비교를 확인하세요');
      metric = metric || copy.limits[limit]?.metric;
      if (!opsMetrics(copy).includes(metric)) throw new Error('조건 지표를 확인하세요');
      source = source || ('limit' in {limit} && limit ? 'normal' : 'fixed');
      if (source === 'fixed') {
        if (typeof value !== 'number' || !Number.isFinite(value) || Math.abs(value) > 1e12)
          throw new Error('고정값은 유효한 숫자로 입력하세요');
        return {metric, op, value};
      }
      if (source !== 'normal') throw new Error('조건 비교 대상을 확인하세요');
      const newLimit = limit === '__new__';
      if (newLimit) limit = undefined;
      if (!limit && !newLimit) limit = Object.keys(copy.limits).find((key) => copy.limits[key].metric === metric);
      if (!limit) {
        if (Object.keys(copy.limits).length >= 64) throw new Error('평소 기준은 최대 64개입니다');
        const base = `${metric.slice(0, 48)}_normal`;
        limit = base; let suffix = 2;
        while (Object.hasOwn(copy.limits, limit)) limit = `${base}_${suffix++}`;
        copy.limits[limit] = {metric, quantile: .95};
      }
      if (copy.limits[limit]?.metric !== metric) throw new Error('지표와 평소 기준이 일치하지 않습니다');
      if (quantile !== undefined) {
        if (typeof quantile !== 'number' || !Number.isFinite(quantile) || quantile <= 0 || quantile >= 100)
          throw new Error('백분위는 0보다 크고 100보다 작은 숫자여야 합니다');
        if (touched.has(limit) && touched.get(limit) !== quantile) throw new Error('같은 기준의 백분위는 동일해야 합니다');
        touched.set(limit, quantile);
        copy.limits[limit].quantile = quantile / 100;
      }
      return {metric, op, limit};
    });
  }
  return copy;
}

function opsReplayForm(user, data, editRules) {
  if (user.role === 'viewer') return '';
  if (!data.groups.length && !editRules) return card('실제 분석 입력 미연결', '<p>실제 API의 사용자별 요청 로그가 없습니다. 실제 로그를 연결한 뒤 분석할 수 있습니다.</p>');
  const editor = editRules ? `<p class="hint">현재 적용 규칙: ${safe(data.rules_revision || '출고 기본값')}. 규칙을 고친 뒤 실제 입력으로 검증하고 저장하세요.</p><div class="inventory-tools"><label>새 규칙 ID<input id="ops-rule-name" placeholder="new_rule"></label><label>복사할 규칙<select id="ops-rule-template">${Object.keys(data.rules.rules).map((name) => `<option value="${safe(name)}">${safe(name)}</option>`).join('')}</select></label><button type="button" id="ops-add-rule">규칙 추가</button></div><p id="ops-rule-changes" class="hint" role="status">변경 없음</p>` : '';
  return card(editRules ? '규칙 설정과 검증' : '현재 규칙 검증', `${editor}${opsRuleList(data.rules, editRules)}<div id="ops-rule-editor"></div><details class="ops-variable-panel"><summary>변수 정의 · 집계·계산 지표</summary>${opsVariableList(data.rules, editRules)}${editRules ? '<div class="rule-edit-actions"><button type="button" id="ops-add-event-variable">집계 변수 추가</button><button type="button" id="ops-add-derived-variable">계산 변수 추가</button></div><div id="ops-variable-editor"></div><p id="ops-variable-status" role="status"></p>' : ''}</details><form id="ops-replay" class="ops-form"><label>API·요청자<select name="group" required><option value="">선택하세요</option>${data.groups.map((group, index) => `<option value="${index}">${safe(group.api_id)} · ${safe(group.actor)} · ${group.requests}회</option>`).join('')}</select></label><p class="hint">요청자는 가명 ID입니다. 비로그인 요청은 사용자별 분석에서 제외합니다. 정상 기준은 자동으로 선정하지 않습니다.</p><label>확인된 과거 정상 구간 시작 시각, 한 줄에 하나<textarea name="normal" rows="5" required placeholder="2026-10-30T00:00:00+09:00"></textarea></label><label>평가할 구간 시작 시각<input name="observed" required placeholder="2026-10-30T01:00:00+09:00"></label><input type="hidden" name="config">${!data.groups.length ? '<p class="hint">실제 로그를 연결하면 검증·저장할 수 있어요. 규칙 편집은 지금도 가능합니다.</p>' : ''}<p class="hint">시간대가 포함된 시각을 입력하세요. 이 작업은 저장된 로그를 수동 검증하며 실시간 감시를 시작하지 않습니다.</p><button type="submit" ${!data.groups.length ? 'disabled' : ''}>규칙 검증</button>${editRules ? '<button type="button" id="ops-save-rules" disabled>검증한 규칙 저장</button>' : ''}<p id="ops-replay-status" class="save-status" role="status"></p><div id="ops-replay-result"></div></form>`);
}

function opsBindReplay(data, editRules) {
  const form = $('#ops-replay'); if (!form) return;
  const fields = form.elements;
  fields.config.value = JSON.stringify(data.rules);
  let verification = null;
  const status = $('#ops-replay-status');
  const editor = editRules ? $('#ops-rule-editor') : null;
  const invalidate = () => { verification = null; if (editRules) $('#ops-save-rules').disabled = true; };
  form.addEventListener('input', invalidate);
  form.addEventListener('change', invalidate);
  if (editRules) {
    const changes = $('#ops-rule-changes');
    const current = () => JSON.parse(fields.config.value);
    const variableEditor = $('#ops-variable-editor');
    const variableStatus = $('#ops-variable-status');

    const applyDraft = (next) => {
      fields.config.value = JSON.stringify(next);
      changes.textContent = opsRuleChanges(data.rules, next);
      $('#ops-rule-list').innerHTML = opsRuleList(next, true).replace(/^<div[^>]*>|<\/div>$/g, '');
      $('#ops-variable-list').innerHTML = opsVariableList(next, true).replace(/^<div[^>]*>|<\/div>$/g, '');
      $('#ops-rule-template').innerHTML = Object.keys(next.rules).map((key) => `<option value="${safe(key)}">${safe(key)}</option>`).join('');
      invalidate();
      $('#ops-replay-result').innerHTML = '';
    };
    $('#ops-rule-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-rule-edit]');
      if (!button) return;
      if (variableEditor.querySelector('form')) { variableStatus.textContent = '편집 중인 변수를 먼저 반영하거나 취소하세요'; return; }
      editor.innerHTML = opsRuleEditForm(current(), button.dataset.ruleEdit);
      editor.scrollIntoView({block: 'nearest'});
    });
    const openVariable = (kind, name = '') => {
      if (editor.querySelector('form')) { status.textContent = '편집 중인 규칙을 먼저 반영하거나 취소하세요'; return; }
      variableEditor.innerHTML = kind === 'event_variables' ? opsEventVariableForm(current(), name) : opsDerivedMetricForm(current(), name);
      variableStatus.textContent = '';
      variableEditor.scrollIntoView({block: 'nearest'});
    };
    $('#ops-add-event-variable').addEventListener('click', () => openVariable('event_variables'));
    $('#ops-add-derived-variable').addEventListener('click', () => openVariable('derived_metrics'));
    $('#ops-variable-list').addEventListener('click', (event) => {
      const edit = event.target.closest('[data-variable-edit]');
      const remove = event.target.closest('[data-variable-delete]');
      if (edit) openVariable(edit.dataset.variableEdit, edit.dataset.name);
      if (remove) {
        try { applyDraft(opsVariableDelete(current(), remove.dataset.variableDelete, remove.dataset.name)); variableStatus.textContent = '변수 삭제를 변경사항에 반영했어요. 검증 후 저장해야 적용돼요.'; }
        catch (error) { variableStatus.textContent = error.message; }
      }
    });
    variableEditor.addEventListener('input', invalidate);
    variableEditor.addEventListener('click', (event) => {
      if (event.target.matches('[data-variable-cancel]')) variableEditor.innerHTML = '';
    });
    variableEditor.addEventListener('change', (event) => {
      invalidate();
      const variableForm = variableEditor.querySelector('form');
      if (!variableForm) return;
      if (event.target.name === 'mode') {
        const [aggregate, field] = variableForm.elements.mode.value.split(':');
        variableForm.querySelector('[data-event-filter]').hidden = aggregate !== 'count_if';
        variableForm.elements.filter_value.type = field === 'status' ? 'number' : 'text';
        variableForm.elements.missing.parentElement.hidden = field !== 'record_id';
        if (field !== 'record_id') variableForm.elements.missing.checked = false;
        if (field !== 'status' && !['eq', 'ne'].includes(variableForm.elements.compare.value))
          variableForm.elements.compare.value = 'eq';
      }
    });
    variableEditor.addEventListener('submit', (event) => {
      event.preventDefault();
      const variableForm = event.target;
      try {
        const name = variableForm.elements.variable_name.value.trim();
        let next;
        if (variableForm.dataset.kind === 'event_variables') {
          const [aggregate, field] = variableForm.elements.mode.value.split(':');
          const spec = {aggregate};
          if (field) spec.field = field;
          if (aggregate === 'count_if') {
            spec.compare = variableForm.elements.compare.value;
            const input = variableForm.elements.filter_value.value.trim();
            spec.value = field === 'record_id' && variableForm.elements.missing.checked ? null :
              field === 'status' ? (input ? Number(input) : NaN) : input;
          }
          next = opsEventVariableUpdate(current(), name, spec);
        } else {
          const operand = (side) => variableForm.elements[`${side}_kind`].value === 'metric' ?
            {metric: variableForm.elements[`${side}_metric`].value} :
            {const: variableForm.elements[`${side}_const`].value.trim() ? Number(variableForm.elements[`${side}_const`].value) : NaN};
          next = opsDerivedMetricUpdate(current(), name, {op: variableForm.elements.operation.value,
            args: [operand('left'), operand('right')]});
        }
        applyDraft(next); variableEditor.innerHTML = '';
        variableStatus.textContent = '변수를 변경사항에 반영했어요. 실제 입력으로 검증한 뒤 저장해야 적용돼요.';
      } catch (error) { variableForm.querySelector('[role=status]').textContent = error.message; }
    });
    editor.addEventListener('input', invalidate);
    editor.addEventListener('change', (event) => {
      invalidate();
      if (event.target.matches('[data-rule-metric]')) {
        const row = event.target.closest('[data-condition]');
        const source = row.querySelector('[data-rule-source]').value;
        const condition = {metric: event.target.value, op: row.querySelector('[data-rule-op]').value};
        if (source === 'fixed') condition.value = Number(row.querySelector('[data-rule-value]').value);
        row.outerHTML = opsRuleConditionEditor(current(), condition);
      }
      if (event.target.matches('[data-rule-source]')) {
        const row = event.target.closest('[data-condition]');
        row.querySelectorAll('[data-normal]').forEach((item) => { item.hidden = event.target.value === 'fixed'; });
        row.querySelectorAll('[data-fixed]').forEach((item) => { item.hidden = event.target.value === 'normal'; });
      }
      if (event.target.matches('[data-rule-limit]')) {
        const selected = current().limits[event.target.value];
        event.target.closest('[data-condition]').querySelector('[data-quantile]').value = (selected?.quantile || .95) * 100;
      }
    });
    editor.addEventListener('click', (event) => {
      if (event.target.matches('[data-cancel-rule]')) editor.innerHTML = '';
      if (event.target.matches('[data-add-condition]')) {
        const list = editor.querySelector('#ops-condition-list');
        if (list.children.length >= 16) { editor.querySelector('[role=status]').textContent = '조건은 최대 16개입니다'; return; }
        const config = current(); const key = Object.keys(config.limits)[0];
        list.insertAdjacentHTML('beforeend', opsRuleConditionEditor(config, {limit: key, op: 'gt'}));
        invalidate();
      }
      if (event.target.matches('[data-remove-condition]')) {
        event.target.closest('[data-condition]').remove(); invalidate();
      }
    });
    editor.addEventListener('submit', (event) => {
      event.preventDefault();
      const editForm = event.target;
      try {
        const config = current(); const rule = config.rules[editForm.dataset.name];
        const conditions = 'all' in rule ? [...editForm.querySelectorAll('[data-condition]')].map((row) => ({
          metric: row.querySelector('[data-rule-metric]').value,
          source: row.querySelector('[data-rule-source]').value,
          limit: row.querySelector('[data-rule-limit]').value, op: row.querySelector('[data-rule-op]').value,
          quantile: row.querySelector('[data-quantile]').value.trim() ? Number(row.querySelector('[data-quantile]').value) : NaN,
          value: row.querySelector('[data-rule-value]').value.trim() ? Number(row.querySelector('[data-rule-value]').value) : NaN
        })) : undefined;
        const next = opsRuleEditorUpdate(config, editForm.dataset.name, {
          description: editForm.elements.description.value, enabled: editForm.elements.enabled.checked,
          alert: editForm.elements.alert.value === 'true', conditions
        });
        applyDraft(next); editor.innerHTML = '';
        status.textContent = '화면에 변경사항을 반영했어. 실제 입력으로 검증한 뒤 저장해야 적용돼요.';
      } catch (error) { editForm.querySelector('[role=status]').textContent = error.message; }
    });
    $('#ops-add-rule').addEventListener('click', () => {
      try {
        const next = opsRuleEditorAdd(current(),
          $('#ops-rule-name').value.trim(), $('#ops-rule-template').value);
        const name = $('#ops-rule-name').value.trim();
        applyDraft(next);
        editor.innerHTML = opsRuleEditForm(next, name);
        status.textContent = '새 규칙은 꺼진 상태로 추가했어. 설명과 조건을 고치고 검증하세요.';
      } catch (error) { status.textContent = error.message; }
    });
  }
  form.addEventListener('submit', async (event) => {
    event.preventDefault(); invalidate();
    const button = form.querySelector('[type=submit]'); button.disabled = true;
    try {
      if (editRules && (editor.querySelector('#ops-rule-edit-form') || $('#ops-variable-editor').querySelector('form')))
        throw new Error('편집 중인 규칙·변수를 먼저 반영하거나 취소하세요');
      const group = data.groups[fields.group.value];
      if (!group) throw new Error('분석 대상을 선택하세요');
      const result = await opsPost('/api/analyzers/replay', { api_id: group.api_id, actor: group.actor, config: JSON.parse(fields.config.value), rules_revision: data.rules_revision, normal_starts: fields.normal.value.split('\n').map((value) => value.trim()).filter(Boolean), observed_start: fields.observed.value.trim() });
      verification = result.verification_id;
      status.textContent = `${opsStatus[result.result.status]} · ${result.result.alert === true ? '이상 징후' : result.result.alert === false ? '알림 없음' : '정상으로 판정하지 않음'}. 저장된 결과는 새로고침 후 조회할 수 있습니다.`;
      $('#ops-replay-result').innerHTML = opsRuleReplayResult(result.result);
      if (editRules) $('#ops-save-rules').disabled = result.result.status !== 'ok';
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
  if (editRules) $('#ops-save-rules').addEventListener('click', async () => {
    const button = $('#ops-save-rules'); button.disabled = true;
    try {
      const saved = await opsPost('/api/analyzers/rules', { verification_id: verification });
      const fresh = await api('/api/operations');
      if (fresh.rules_revision !== saved.id) throw new Error('저장 후 버전을 확인하지 못했습니다. 새로고침해 확인하세요');
      status.textContent = '규칙을 적용하고 감사 이력에 기록했습니다. 변경 이력을 보려면 새로고침하세요.';
    }
    catch (error) { status.textContent = error.message; }
  });
}

function opsScanForm(user) {
  if (user.role !== 'admin') return '<p class="hint">검사 설정 확인·승인·실행은 관리자만 할 수 있습니다.</p>';
  return `<form id="ops-scan" class="ops-form"><label>검사 대상 설정 JSON<input type="file" accept=".json"><textarea name="config" rows="12" required placeholder="로컬 대상 설정 JSON을 선택하거나 붙여 넣으세요"></textarea></label><p class="hint">인증값은 입력하지 않습니다. 인증 환경변수 이름은 AP_EYE_TARGET_로 시작해야 하며 서버를 켤 때 설정해야 합니다. 로컬 GET 최대 200회·60초만 허용합니다. 계정 신원과 객체 접근 정책은 운영자가 확인해야 합니다.</p><button type="submit">허용 범위 미리보기</button><div id="ops-scan-preview"></div><label><input type="checkbox" id="ops-approve"> 표시된 대상·경로·객체·계정·정책·요청 한도를 확인하고 이번 검사를 승인합니다</label><button type="button" id="ops-run-scan" disabled>승인한 읽기 검사 실행</button><p id="ops-scan-status" class="save-status" role="status"></p></form>`;
}

function opsBindScan() {
  const form = $('#ops-scan'); if (!form) return;
  const config = form.elements.config;
  const approve = $('#ops-approve'); const run = $('#ops-run-scan');
  const status = $('#ops-scan-status');
  let plan = null;
  config.addEventListener('input', () => { plan = null; approve.checked = false; run.disabled = true; $('#ops-scan-preview').innerHTML = ''; });
  form.querySelector('[type=file]').addEventListener('change', async (event) => {
    try { await opsLoadFile(event.target, config); } catch (error) { status.textContent = error.message; }
  });
  approve.addEventListener('change', () => { run.disabled = !plan || !approve.checked; });
  form.addEventListener('submit', async (event) => {
    event.preventDefault(); plan = null; run.disabled = true; approve.checked = false;
    try {
      const preview = await opsPost('/api/scans/preview', { config: JSON.parse(config.value) });
      $('#ops-scan-preview').innerHTML = opsJson(preview);
      if (preview.accounts.every((account) => account.configured)) { plan = preview.plan_id; status.textContent = '위 범위를 확인한 뒤 승인하세요'; }
      else { status.textContent = '인증 환경변수가 설정되지 않았습니다. 서버에 설정한 뒤 다시 확인하세요'; }
    } catch (error) { status.textContent = error.message; }
  });
  run.addEventListener('click', async () => {
    if (!plan || !approve.checked) return;
    const id = plan; plan = null; run.disabled = true;
    status.textContent = '검사 중입니다. 같은 승인을 재사용할 수 없습니다.';
    try { const result = await opsPost('/api/scans/run', { plan_id: id, approved: true }); status.textContent = `검사 완료 · 실제 GET ${result.result.requests_sent}회. 결과를 불러옵니다.`; location.reload(); }
    catch (error) { status.textContent = error.message + '. 범위 미리보기부터 다시 확인하세요.'; }
  });
}

async function renderOps(user, path) {
  const data = await api('/api/operations');
  if (path === '/traffic') {
    $('#page-title').textContent = '트래픽 분석';
    const apis = [...new Set(data.analyses.map((row) => row.payload.result?.api_id).filter(Boolean))];
    const filters = `<div class="inventory-tools"><label>API<select id="analysis-api"><option value="all">전체</option>${apis.map((name) => `<option value="${safe(name)}">${safe(name)}</option>`).join('')}</select></label><label>검증 결과<select id="analysis-outcome"><option value="all">전체</option><option value="alert">알림 조건 충족</option><option value="clear">알림 조건 미충족</option><option value="hold">평가 유보</option></select></label><span id="analysis-count" role="status"></span></div>`;
    $('#page').innerHTML = '<div class="analysis-notice"><strong>자동 분석 미연결</strong><span>현재는 트래픽 규칙에서 실행한 수동 검증 결과를 조회합니다. 실시간 요청 그래프와 규칙 분석 결과는 별개입니다.</span></div>'
      + card('API 요청 추이', trafficChartPanel())
      + card('수동 규칙 검증 결과와 조치 상태', '<p class="hint">최근 50회 검증 기준입니다. 알림 조건을 만족해도 BOLA 확정 판정은 아닙니다.</p>' + filters + '<div id="analysis-results"></div>', { period: '트래픽 규칙', href: '/analyzers' });
    const drawResults = () => {
      const rows = data.analyses.filter((row) => ($('#analysis-api').value === 'all' || row.payload.result?.api_id === $('#analysis-api').value)
        && ($('#analysis-outcome').value === 'all' || (row.payload.result?.alert === true ? 'alert' : row.payload.result?.alert === false ? 'clear' : 'hold') === $('#analysis-outcome').value));
      $('#analysis-count').textContent = `${rows.length} / ${data.analyses.length}회`;
      $('#analysis-results').innerHTML = rows.length ? opsResults(rows, 'analysis', user) : '<p class="hint">표시할 수동 검증 결과가 없습니다. 트래픽 규칙에서 먼저 검증하세요.</p>';
      opsBindStates();
    };
    $('#analysis-api').addEventListener('change', drawResults);
    $('#analysis-outcome').addEventListener('change', drawResults);
    drawResults(); bindTrafficChart();
  } else if (path === '/analyzers') {
    $('#page-title').textContent = '트래픽 규칙';
    $('#page').innerHTML = '<div class="analysis-notice"><strong>규칙 설정·검증</strong><span>규칙별 조건과 평소 기준을 설정하고 저장된 로그로 검증합니다. 규칙 저장은 관리자만 가능하며, 저장해도 자동 감시는 시작되지 않습니다.</span></div>'
      + (user.role === 'viewer' ? card('현재 규칙', opsRuleList(data.rules, false)) : opsReplayForm(user, data, user.role === 'admin'))
      + card('규칙 변경 이력', data.rule_history.map((row) => `<details><summary>${safe(kst(row.at))} · ${safe(row.username)}</summary>${opsRuleList(row.payload.config, false, false)}</details>`).join('') || '<p class="hint">기본 규칙을 사용 중입니다. 저장한 변경 이력이 없습니다.</p>')
      + '<details class="analyzer-connections"><summary>추가 분석기 연결 상태</summary>' + data.analyzers.filter((item) => item.name !== 'baseline-rules').map((item) => `<p>${safe(item.name)} · ${safe(item.meaning)}</p>`).join('') + '</details>';
    opsBindReplay(data, user.role === 'admin');
  } else {
    $('#page-title').textContent = '능동 검사';
    $('#page').innerHTML = card('허용 범위 확인과 검사 승인', opsScanForm(user)) + card('읽기 검사 결과와 근거', '<p class="hint">정상·보류·BOLA는 두 계정 응답과 별도 접근 정책에 따른 판정입니다. 분석 알림이 검사를 자동 실행하지 않습니다. 최근 50개 실행을 표시합니다.</p>' + opsResults(data.scans, 'scan', user));
    opsBindScan();
  }
  if (path !== '/traffic') opsBindStates();
}
