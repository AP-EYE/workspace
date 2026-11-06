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
const opsAnalysisOrigin = { manual_replay: '수동 재생 검증', import_window: '수집 반영 시 평가', auto_window: '자동 수집 평가' };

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

function opsEvidenceValue(metric, value) {
  if (value === null || !Number.isFinite(value)) return '값 없음';
  if (metric === 'distinct_ratio' || metric === 'error_ratio')
    return `${Number((value * 100).toPrecision(12))}%`;
  const unit = metric === 'distinct_ids' || metric === 'fixed_distinct_status_count' ? '개'
    : metric === 'requests' || /^fixed_(status_\d+|status_5xx|missing_object_id)_count$/.test(metric) ? '건'
    : metric === 'median_gap_seconds' || metric === 'fixed_request_span_seconds' ? '초' : '';
  return `${value}${unit}`;
}
function opsAnalysisEvidence(result, ruleInfo = {}, historicalLimits = {}) {
  const signals = result?.signals || {};
  const ids = [...new Set([...Object.keys(ruleInfo).filter((id) => ruleInfo[id]?.enabled),
    ...Object.keys(signals).filter((id) => ruleInfo[id]?.enabled !== false)])];
  if (!ids.length) return '<p class="hint">평가 당시 규칙 정보나 규칙별 판정이 기록되지 않았습니다.</p>';
  return ids.map((id) => {
    const info = ruleInfo[id] || {};
    const name = info.name || info.description || (Object.hasOwn(ruleInfo, id) ? opsRuleNames[id] : null) || '이름 기록 없음';
    const signal = signals[id];
    const verdict = !signal || signal.matched === null ? '판정 유보' : signal.matched ? '조건 일치' : '조건 미일치';
    const definitions = info.limit_definitions || historicalLimits;
    const measures = (values) => Object.entries(values || {}).map(([key, value]) => {
      const metric = definitions[key]?.metric || key;
      return `${opsMetricNames[metric] || metric} ${opsEvidenceValue(metric, value)}`;
    }).join(' · ');
    const comparisonsIn = (node) => {
      if (['and', 'or'].includes(node?.op) && Array.isArray(node.args))
        return node.args.flatMap(comparisonsIn);
      if (!['lt', 'lte', 'eq', 'gte', 'gt'].includes(node?.op) || !node.args?.[0]?.metric) return [];
      const target = node.args[1];
      if (!target || !Object.hasOwn(target, 'const') && !target.limit) return [];
      return [{metric: node.args[0].metric, op: node.op,
        ...(target.limit ? {limit: target.limit} : {value: target.const})}];
    };
    const conditions = info.all || comparisonsIn(info.when);
    const uniqueMetrics = conditions?.length === new Set(conditions.map((condition) => condition.metric)).size;
    const pendingConditions = (conditions || []).map((condition) => {
      const metric = condition.metric;
      const observedValue = signal?.observed?.[metric];
      const observed = Number.isFinite(observedValue) ? opsEvidenceValue(metric, observedValue) : '관측값 없음';
      const limitValue = signal?.limits?.[info.all ? metric : condition.limit];
      const quantile = definitions[condition.limit]?.quantile;
      const percentile = 'limit' in condition && Number.isFinite(quantile)
        ? ` (${Number((quantile * 100).toPrecision(12))}백분위)` : '';
      const basis = 'limit' in condition
        ? Number.isFinite(limitValue) ? `정상 기준 ${opsEvidenceValue(metric, limitValue)}${percentile}`
          : `정상 기준 미산출${percentile}`
        : `고정 기준 ${opsEvidenceValue(metric, condition.value)}`;
      return `${opsMetricNames[metric] || metric} ${observed} · ${basis}`;
    }).join(' · ');
    const comparisons = uniqueMetrics && conditions?.length && conditions.every((condition) =>
      Number.isFinite(signal?.observed?.[condition.metric]) &&
      Number.isFinite('limit' in condition ? signal.limits?.[info.all ? condition.metric : condition.limit] : condition.value))
      ? conditions.map((condition) => {
        const metric = condition.metric;
        const observed = opsEvidenceValue(metric, signal.observed[metric]);
        const threshold = 'limit' in condition ? signal.limits[info.all ? metric : condition.limit] : condition.value;
        const percentile = 'limit' in condition && Number.isFinite(definitions[condition.limit]?.quantile)
          ? ` (${Number((definitions[condition.limit].quantile * 100).toPrecision(12))}백분위)` : '';
        return `${opsMetricNames[metric] || metric} ${observed} ${opsComparisons[condition.op]} ${'limit' in condition ? '정상 기준' : '고정 기준'} ${opsEvidenceValue(metric, threshold)}${percentile}`;
      }).join(' · ') : '';
    const detail = !signal ? [result?.status === 'insufficient_baseline'
      ? '정상 기준이 부족해 이 규칙을 평가하지 못했습니다.' : '규칙별 평가 자료가 부족합니다.',
      pendingConditions].filter(Boolean).join(' · ')
      : comparisons || pendingConditions || [measures(signal.observed) && `관측 ${measures(signal.observed)}`,
        measures(signal.limits) && `정상 기준 ${measures(signal.limits)}`].filter(Boolean).join(' · ') || '관측값이 없어 비교하지 못했습니다.';
    return `<div class="variable-row"><strong>${safe(name)}</strong> <code>${safe(id)}</code><span>${verdict}${info.alert === false ? ' · 관찰 전용' : ''}${detail ? ' · ' + safe(detail) : ''}</span></div>`;
  }).join('');
}
const opsExplainStatus = { ok: 'LLM 보조 설명', unavailable: '분석 불가', error: '분석 오류', skipped: '설명 생략' };

function opsExplain(id, saved, user) {
  const button = user.role === 'viewer' ? '' : `<button type="button" data-explain="${safe(id)}">${saved ? '다시 분석' : 'LLM 상세 분석'}</button>`;
  const body = !saved ? '<p class="hint">아직 상세 분석을 요청하지 않았습니다.</p>'
    : saved.status === 'ok' ? `<p>${safe(saved.explanation)}</p>`
    : `<p class="hint">${safe(opsExplainStatus[saved.status] || saved.status)} · ${safe(saved.error_code)}</p>`;
  const meta = saved ? `<p class="hint">${safe(saved.model)} ${safe(saved.model_version)} · ${safe(kst(saved.created_at))} · LLM 보조 설명이며 BOLA 판정이 아닙니다</p>` : '';
  return `<section class="llm-explain" aria-label="LLM 상세 분석"><strong>LLM 상세 분석</strong> ${button}<span class="explain-status" role="status"></span>${body}${meta}</section>`;
}

function opsBindExplain(explanations, redraw) {
  document.querySelectorAll('[data-explain]').forEach((button) => button.addEventListener('click', async () => {
    const status = button.parentElement.querySelector('.explain-status');
    button.disabled = true; status.textContent = '분석 중… (최대 60초)';
    try { explanations[button.dataset.explain] = await opsPost(`/api/results/${encodeURIComponent(button.dataset.explain)}/explain`, {}); redraw(); }
    catch (error) { status.textContent = error.message; button.disabled = false; }
  }));
}

function opsResults(rows, kind, user, ruleHistory = [], explanations = {}) {
  if (!rows.length) return '<p class="hint">아직 결과가 없습니다.</p>';
  return rows.map((row) => {
    const data = row.payload;
    const result = data.result;
    const title = kind === 'analysis' ? `${result?.api_id || ''} · ${result?.alert === true ? '이상 징후' : result?.alert === false ? '알림 없음' : '평가 유보'}` : (result?.target || '읽기 검사');
    const state = data.state || 'open';
    const control = user.role === 'viewer' ? `<span>${opsState[state]}</span>` : `<select aria-label="조치 상태" data-result-state="${safe(row.id)}">${Object.entries(opsState).map(([key, name]) => `<option value="${key}"${state === key ? ' selected' : ''}>${name}</option>`).join('')}</select>`;
    const historical = ['auto_window', 'import_window'].includes(data.origin)
      ? ruleHistory.find((entry) => data.rules_revision && entry.id === data.rules_revision) : null;
    const savedRules = historical?.payload?.config?.rules || {};
    const ruleInfo = data.rule_info ? Object.fromEntries(Object.entries(data.rule_info).map(([id, info]) =>
      [id, { ...(!info.all && !info.when ? savedRules[id] || {} : {}), ...info,
        limit_definitions: info.limit_definitions || historical?.payload?.config?.limits || {} }])) : savedRules;
    const evidence = kind === 'analysis' ? opsAnalysisEvidence(result, ruleInfo, historical?.payload?.config?.limits)
      : kind === 'scan' && result ? result.findings.map((finding) => `<article class="inventory-row"><strong>${safe(finding.verdict)}</strong> <code>${safe(finding.path)}</code><p>${safe(finding.reason)}</p>${opsJson({ policy: finding.access_policy, evidence: finding.evidence })}</article>`).join('') : opsJson(result || { error: data.error });
    const origin = Object.hasOwn(opsAnalysisOrigin, data.origin) ? opsAnalysisOrigin[data.origin] : '출처 미기록';
    const coverage = kind === 'analysis' && result?.status === 'insufficient_data' &&
      (data.origin === 'import_window' || data.origin === 'auto_window')
      ? '<p class="hint">구간 완결성 미확인 · 이상 징후 부재나 정상 판정이 아닌 평가 유보입니다.</p>' : '';
    return `<article class="inventory-row"><div class="inventory-heading"><strong>${safe(title)}</strong><span>${safe(opsStatus[result?.status || data.status] || '')}</span>${control}<span class="save-status" role="status"></span></div><p class="hint">${safe(kst(row.at))} · ${kind === 'analysis' ? safe(origin) : '실행'}${data.source_name ? ' · 출처 ' + safe(data.source_name) : ''}${data.start ? ' · 구간 ' + safe(kst(data.start)) : ''}${data.revised ? ' · 새 입력으로 재평가됨(조치 상태 재확인 필요)' : ''} · 실행자 ${safe(row.username)}${data.batch_id ? ' · 입력 배치 ' + safe(data.batch_id) : ''}${kind === 'analysis' && data.rules_digest ? ' · 규칙 해시 ' + safe(data.rules_digest) : ''}${kind === 'analysis' && data.rules_revision ? ' · 평가 당시 적용본 ' + safe(data.rules_revision) : ''}</p>${coverage}<details><summary>근거 보기</summary>${kind === 'scan' && result ? `<p>${safe(result.authorized_scope)} · 실제 GET ${safe(result.requests_sent)}회</p>` : ''}${evidence}</details>${kind === 'analysis' ? opsExplain(row.id, explanations[row.id], user) : ''}</article>`;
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
  const ingest = data.ingest || {state: 'unconfigured'};
  const automatic = ingest.state === 'running';
  const hasIngest = ingest.state && ingest.state !== 'unconfigured';
  const source = `${ingest.source_name || batch?.source_name || '미반영'}${(data.environment || batch?.environment) === 'test' ? ' · 시험 요청' : ''}`;
  const count = (value, unit) => Number.isInteger(value) && value >= 0 ? `${safe(value)}${unit}` : '미집계';
  const gatewayState = ingest.state === 'gap' ? '로그 누락·자동 수집 중단' : ingest.state === 'error' ? '자동 수집 오류' : ingest.state === 'stalled' ? '자동 수집 응답 없음' : ingest.state === 'stopped' ? '자동 수집 중단' : ingest.state === 'waiting' ? '새 요청 대기' : automatic ? '자동 수집 중' : traffic?.stale ? '재반영 필요' : traffic ? '반영됨' : data.local_gateway_available ? '파일 확인·반영 대기' : '반영 기록 없음';
  return `<div class="input-status-grid"><section class="input-status-card" aria-label="명세 입력 상태"><header><h3>OpenAPI·Swagger 명세</h3><span class="input-state">${spec ? '반영됨' : '반영 기록 없음'}</span></header><dl><dt>최근 반영 API</dt><dd data-input-count="apis">${count(spec?.payload?.apis, '개')}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(spec))}</dd></dl><p class="hint">검증을 통과한 명세만 반영합니다. 기존 CLI로 넣은 API는 이 반영 기록에 포함되지 않습니다.</p></section>`
    + `<section class="input-status-card" aria-label="게이트웨이 입력 상태"><header><h3>게이트웨이 로그</h3><span class="input-state${traffic?.stale ? ' input-state-warning' : ''}">${safe(gatewayState)}</span></header><p class="input-source">출처 ${safe(source)}</p><div class="input-counts"><div><span>${hasIngest ? '받은 로그 누적' : '받은 로그'}</span><strong data-input-count="received">${count(hasIngest ? ingest.received : batch?.received, '줄')}</strong></div><div><span>${hasIngest ? '해석 성공 누적' : '해석 성공'}</span><strong data-input-count="parsed">${count(hasIngest ? ingest.parsed : batch?.parsed, '건')}</strong></div><div><span>${hasIngest ? '해석 실패 누적' : '해석 실패'}</span><strong data-input-count="failed">${count(hasIngest ? ingest.failed : batch?.failed, '줄')}</strong></div><div><span>${hasIngest ? '보존된 분석용 입력' : '분석용 입력'}</span><strong data-input-count="analyzable">${count(hasIngest ? batch?.events_retained : batch?.analyzable, '건')}</strong></div></div><dl><dt>마지막 요청</dt><dd>${(ingest.last_seen || batch?.last_seen) ? safe(kst(ingest.last_seen || batch.last_seen)) : '관측 기록 없음'}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(traffic))}</dd><dt>로컬 로그 파일</dt><dd>${data.local_gateway_available ? '파일 확인됨·수동 반영' : '미설정 또는 파일 없음'}</dd></dl></section></div>`
    + (hasIngest ? '<p class="input-status-note">누적 건수는 자동 수집 커서 기준이고, 보존 건수는 현재 분석 스냅샷 기준입니다. 누락·기준 부족은 정상 판정하지 않으며 화면 조회는 수집을 실행하지 않습니다.</p>' : '<p class="input-status-note">건수는 최근 반영한 입력 기준이며 누적 수집량이 아닙니다. 자동 수집이 중단됐거나 설정되지 않은 경우 차트 조회로 수집이 시작되지 않습니다.</p>')
    + (['gap', 'error', 'stalled'].includes(ingest.state) ? '<p class="form-error">자동 수집에 문제가 있습니다. 수집원과 서비스 상태를 확인하세요. 누락 구간을 정상으로 판단하지 않습니다.</p>' : '')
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
  if (Object.keys(config.rules).length >= 64) throw new Error('규칙은 최대 64개입니다');
  if (template !== '__blank__' && !Object.hasOwn(config.rules, template)) throw new Error('복사할 규칙을 선택해야 합니다');
  const copy = JSON.parse(JSON.stringify(config));
  copy.rules[name] = template === '__blank__'
    ? {enabled: false, alert: false, all: [{metric:'requests', op:'gt', value:null}]}
    : JSON.parse(JSON.stringify(config.rules[template]));
  copy.rules[name].enabled = false; // The operator must review and explicitly enable a new rule.
  copy.rules[name].description = name;
  return copy;
}
function opsRuleEditorDelete(config, name) {
  if (!Object.hasOwn(config.rules, name)) throw new Error('규칙을 찾을 수 없습니다');
  if (Object.keys(config.rules).length === 1) throw new Error('마지막 규칙은 삭제할 수 없습니다');
  const copy = JSON.parse(JSON.stringify(config));
  delete copy.rules[name];
  return copy;
}

function opsStable(value) {
  if (Array.isArray(value)) return value.map(opsStable);
  if (value && typeof value === 'object')
    return Object.fromEntries(Object.keys(value).sort().map((key) => [key, opsStable(value[key])]));
  return value;
}
const opsSameConfig = (left, right) => JSON.stringify(opsStable(left)) === JSON.stringify(opsStable(right));
function opsRuleChanges(before, after) {
  const oldRules = before.rules, newRules = after.rules;
  const added = Object.keys(newRules).filter((name) => !Object.hasOwn(oldRules, name));
  const removed = Object.keys(oldRules).filter((name) => !Object.hasOwn(newRules, name));
  const changed = Object.keys(newRules).filter((name) => Object.hasOwn(oldRules, name) &&
    !opsSameConfig(newRules[name], oldRules[name]));
  return [`추가: ${added.join(', ') || '없음'}`, `수정: ${changed.join(', ') || '없음'}`,
    `삭제: ${removed.join(', ') || '없음'}`,
    `기준값·변수·구간 설정: ${['limits', 'event_variables', 'derived_metrics', 'window_seconds', 'min_normal_windows']
      .some((key) => !opsSameConfig(before[key], after[key])) ? '변경' : '동일'}`].join(' · ');
}

const opsMetricNames = {requests: '요청 수', distinct_ids: '서로 다른 객체 수', distinct_ratio: '서로 다른 객체 비율',
  median_gap_seconds: '요청 간격 중앙값', error_ratio: '오류 응답 비율',
  fixed_status_401_count: '401 응답 수', fixed_status_403_count: '403 응답 수',
  fixed_status_404_count: '404 응답 수', fixed_status_5xx_count: '5xx 서버 오류 수',
  fixed_missing_object_id_count: '객체 ID 없는 요청 수', fixed_distinct_status_count: '상태 코드 종류 수',
  fixed_request_span_seconds: '첫 요청~마지막 요청 간격(초)', fixed_avg_status: '평균 상태 코드',
  fixed_min_status: '최소 상태 코드', fixed_max_status: '최대 상태 코드'};
const opsRuleNames = {many_objects: '여러 객체 조회', burst: '요청 급증', denials: '거부 응답 증가'};
const opsComparisons = {lt: '<', lte: '≤', eq: '=', gte: '≥', gt: '>'};
const opsMetrics = (config) => [...Object.keys(opsMetricNames), ...Object.keys(config.event_variables), ...Object.keys(config.derived_metrics)];
const opsEventFields = {status: '응답 상태 코드', record_id: '객체 ID', actor: '요청자 ID', api_id: 'API ID', timestamp: '요청 시각'};
// Keep the definitions aligned with aggregate_window and FIXED_EVENT_METRICS.
const opsBuiltinHelp = {
  requests: ['구간에 포함된 요청 건수를 셉니다.', '건', '요청이 0건이면 규칙 평가를 유보합니다.'],
  distinct_ids: ['record_id(객체 ID)의 서로 다른 값 개수를 셉니다.', '개', '요청 중 객체 ID가 식별되지 않으면 이 지표를 사용하는 평가를 유보합니다.'],
  distinct_ratio: ['서로 다른 객체 ID 수 ÷ 구간 요청 수입니다. 퍼센트가 아닌 0~1의 비율입니다.', '비율(0~1)', '요청이 0건이거나 객체 ID가 식별되지 않으면 이 지표를 사용하는 평가를 유보합니다.'],
  median_gap_seconds: ['시간순으로 이웃한 요청의 시각 차이(초)들을 구해 중앙값을 취합니다.', '초', '요청이 1건 이하이면 간격을 구할 수 없어 이 지표를 사용하는 평가를 유보합니다.'],
  error_ratio: ['HTTP 응답 상태가 403·404인 요청 수 ÷ 구간 요청 수입니다. 401·5xx 등 다른 오류는 포함하지 않습니다.', '비율(0~1)', '요청이 0건이면 분모가 없어 평가를 유보합니다.'],
  fixed_status_401_count: ['HTTP 응답 상태가 401인 요청 수를 셉니다.', '건', '요청이 0건이면 평가를 유보합니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_403_count: ['HTTP 응답 상태가 403인 요청 수를 셉니다.', '건', '요청이 0건이면 평가를 유보합니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_404_count: ['HTTP 응답 상태가 404인 요청 수를 셉니다.', '건', '요청이 0건이면 평가를 유보합니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_5xx_count: ['HTTP 응답 상태가 500 이상인 요청 수를 셉니다(유효 상태 범위 100~599).', '건', '요청이 0건이면 평가를 유보합니다. 해당 코드가 없으면 0건입니다.'],
  fixed_missing_object_id_count: ['record_id(객체 ID)가 없는 요청을 셉니다. 식별된 ID가 없다는 사실 자체를 측정합니다.', '건', '요청이 0건이면 평가를 유보합니다. ID가 모두 있으면 0건입니다.'],
  fixed_distinct_status_count: ['서로 다른 HTTP 응답 상태 코드의 개수를 셉니다.', '개', '요청이 0건이면 평가를 유보합니다.'],
  fixed_request_span_seconds: ['마지막 요청 시각 − 첫 요청 시각입니다. 요청을 시간순으로 정렬합니다.', '초', '요청이 1건 이하이면 구간 내 경과 시간을 구할 수 없어 이 지표를 사용하는 평가를 유보합니다.'],
  fixed_avg_status: ['구간의 응답 상태 코드 합계 ÷ 요청 수입니다. 성공률이 아닌 코드의 산술평균입니다.', '상태 코드 평균값', '요청이 0건이면 평균을 구할 수 없어 평가를 유보합니다.'],
  fixed_min_status: ['구간에서 관측된 응답 상태 코드 중 최솟값입니다.', 'HTTP 상태 코드', '요청이 0건이면 최솟값을 구할 수 없어 평가를 유보합니다.'],
  fixed_max_status: ['구간에서 관측된 응답 상태 코드 중 최댓값입니다.', 'HTTP 상태 코드', '요청이 0건이면 최댓값을 구할 수 없어 평가를 유보합니다.']
};
function opsMetricHelp(config, name) {
  let info = opsBuiltinHelp[name];
  if (!info && Object.hasOwn(config.event_variables, name)) {
    const spec = config.event_variables[name];
    const field = opsEventFields[spec.field] || spec.field;
    const compare = {eq: '=', ne: '≠', gt: '>', gte: '≥', lt: '<', lte: '≤'}[spec.compare];
    let calculation, unit = '건';
    if (spec.aggregate === 'count') calculation = '구간에 포함된 모든 요청을 셉니다.';
    else if (spec.aggregate === 'count_if') calculation = spec.field === 'record_id' && spec.value === null
      ? `객체 ID가 ${spec.compare === 'eq' ? '없는' : '있는'} 요청을 셉니다.`
      : `${field} ${compare} ${String(spec.value)} 조건을 만족하는 요청을 셉니다.`;
    else if (spec.aggregate === 'distinct') { calculation = `${field}에서 빈 값(null)을 제외한 서로 다른 값의 개수를 셉니다.`; unit = '개'; }
    else if (spec.aggregate === 'span_seconds') { calculation = '마지막 요청 시각 − 첫 요청 시각입니다.'; unit = '초'; }
    else { calculation = `${field}의 ${{sum:'합계',avg:'산술평균',min:'최솟값',max:'최댓값'}[spec.aggregate]}을 계산합니다.`; unit = '상태 코드 값'; }
    const needsIds = spec.field === 'record_id' && (spec.aggregate === 'distinct' ||
      spec.aggregate === 'count_if' && !(spec.compare === 'eq' && spec.value === null));
    const missing = needsIds ? '객체 ID를 식별하지 못한 요청이 있으면 이 지표를 사용하는 평가를 유보합니다.'
      : ['span_seconds', 'avg', 'min', 'max'].includes(spec.aggregate) ? `요청이 ${spec.aggregate === 'span_seconds' ? '1건 이하' : '0건'}이면 계산할 수 없어 평가를 유보합니다.`
      : '요청이 0건이면 평가를 유보합니다. 조건에 맞는 요청이 없으면 0입니다.';
    info = [calculation, unit, missing];
  }
  if (!info && Object.hasOwn(config.derived_metrics, name)) {
    info = [`설정한 계산식: ${opsFormulaText(config.derived_metrics[name])}. 같은 구간의 지표와 숫자로 계산합니다.`,
      '피연산자의 단위와 수식에 따라 달라집니다.',
      '참조한 지표가 없거나 나누는 값이 0 또는 결과가 유한하지 않으면 이 지표를 사용하는 평가를 유보합니다.'];
  }
  if (!info) return '';
  const seconds = config.event_variables[name]?.window_seconds;
  const range = seconds ? `최근 ${Number(seconds) / 60}분의 요청을 집계합니다. 평가 구간의 끝 시각에서 거슬러 계산합니다.`
    : '평가 구간에 포함된 요청을 집계합니다.';
  return `<h3>${safe(opsMetricNames[name] || name)} <small>${safe(name)}</small></h3>
    <p><strong>계산·집계</strong> ${safe(info[0])}</p><p><strong>단위</strong> ${safe(info[1])}</p>
    <p><strong>집계 범위</strong> 선택한 API·가명 요청자의 ${safe(range)} 시작 포함·끝 제외입니다. 평소 기준을 쓰는 규칙은 별도로 선택한 정상 구간에서 백분위수를 계산합니다.</p>
    <p><strong>자료 부족</strong> ${safe(info[2])}</p>`;
}
function opsMetricHelpButton(name, label) {
  return `<button type="button" class="metric-help-trigger" data-metric-help="${safe(name)}" aria-label="${safe(label)} 설명 보기" title="${safe(label)} 설명 보기">?</button>`;
}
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
  if (!opsEventModes.some(([key]) => key === mode)) throw new Error('집계 방식이나 필드를 확인해야 합니다');
  if (Object.hasOwn(spec, 'window_seconds') && (!Number.isInteger(spec.window_seconds) || spec.window_seconds < 1 || spec.window_seconds > 86400))
    throw new Error('관측 기간은 1초~24시간 사이여야 합니다');
  const keys = Object.keys(spec).filter((key) => key !== 'window_seconds').sort().join(',');
  if (keys !== (spec.aggregate === 'count_if' ? 'aggregate,compare,field,value' :
      spec.aggregate === 'count' ? 'aggregate' : 'aggregate,field'))
    throw new Error('집계 방식에 맞지 않는 필드가 있습니다');
  if (spec.aggregate === 'count_if') {
    const numeric = spec.field === 'status';
    if (!(numeric ? ['eq', 'ne', 'gt', 'gte', 'lt', 'lte'] : ['eq', 'ne']).includes(spec.compare))
      throw new Error('이 필드에서 사용할 수 없는 비교입니다');
    if (numeric ? (typeof spec.value !== 'number' || !Number.isFinite(spec.value)) :
        spec.field === 'record_id' ? (spec.value !== null && typeof spec.value !== 'string' && !Number.isInteger(spec.value)) :
        (typeof spec.value !== 'string' || !spec.value.trim())) throw new Error('비교할 값을 확인해야 합니다');
    if (spec.field === 'timestamp' && !/[zZ]|[+-]\d\d:\d\d$/.test(spec.value))
      throw new Error('요청 시각에는 시간대를 입력해야 합니다');
  }
  const copy = JSON.parse(JSON.stringify(config));
  copy.event_variables[name] = spec;
  return copy;
}
function opsParseFormula(text, config, name) {
  if (typeof text !== 'string' || text.length > 512) throw new Error('수식은 512자 이내로 입력해야 합니다');
  const tokens = [];
  let rest = text.replaceAll('×', '*').replaceAll('÷', '/').replaceAll('−', '-').trim();
  while (rest) {
    const match = rest.match(/^(?:([a-z_][a-z0-9_]*)|((?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|([()+*/-]))/);
    if (!match || tokens.length >= 128) throw new Error('수식에 사용할 수 없는 문자나 항이 너무 많습니다');
    tokens.push(match[1] || match[2] || match[3]);
    rest = rest.slice(match[0].length).trimStart();
  }
  let index = 0;
  const factor = (depth) => {
    if (depth > 16) throw new Error('수식 괄호가 너무 깊습니다');
    const token = tokens[index++];
    if (token === '(') {
      const node = sum(depth + 1);
      if (tokens[index++] !== ')') throw new Error('수식 괄호를 닫아야 합니다');
      return node;
    }
    if (token === '+' || token === '-') {
      const node = factor(depth + 1);
      return token === '+' ? node : 'const' in node ? {const: -node.const} : {op:'sub', args:[{const:0}, node]};
    }
    if (token && /^(?:\d|\.)/.test(token)) {
      const value = Number(token);
      if (!Number.isFinite(value) || Math.abs(value) > 1e12) throw new Error('숫자는 유한한 1조 이하로 입력해야 합니다');
      return {const:value};
    }
    if (token && /^[a-z_]/.test(token)) {
      if (token === name) throw new Error('계산 변수가 자기 자신을 참조하는 순환 정의입니다');
      if (!opsMetrics(config).includes(token)) throw new Error(`알 수 없는 지표: ${token}`);
      return {metric:token};
    }
    throw new Error('수식을 확인해야 합니다. 지표·숫자·괄호를 사용합니다');
  };
  const product = (depth) => {
    let left = factor(depth);
    while (tokens[index] === '*' || tokens[index] === '/') {
      const op = tokens[index++] === '*' ? 'mul' : 'div';
      left = {op, args:[left, factor(depth)]};
    }
    return left;
  };
  const sum = (depth) => {
    let left = product(depth);
    while (tokens[index] === '+' || tokens[index] === '-') {
      const op = tokens[index++] === '+' ? 'add' : 'sub';
      left = {op, args:[left, product(depth)]};
    }
    return left;
  };
  const parsed = sum(1);
  if (index !== tokens.length) throw new Error('수식에 빠진 연산자나 남은 문자가 있습니다');
  return parsed;
}
function opsFormulaText(node) {
  if ('metric' in node) return node.metric;
  if ('const' in node) return String(node.const);
  return `(${opsFormulaText(node.args[0])} ${{add:'+',sub:'−',mul:'×',div:'÷'}[node.op]} ${opsFormulaText(node.args[1])})`;
}
function opsDerivedMetricUpdate(config, name, expression) {
  opsVariableName(config, name, 'derived_metrics');
  let nodes = 0;
  const validate = (node, depth) => {
    if (++nodes > 128 || depth > 16 || !node || typeof node !== 'object' || Array.isArray(node))
      throw new Error('계산식이 너무 길거나 깊습니다');
    if (Object.keys(node).join(',') === 'const') {
      if (typeof node.const !== 'number' || !Number.isFinite(node.const) || Math.abs(node.const) > 1e12)
        throw new Error('계산할 고정값을 확인해야 합니다');
    } else if (Object.keys(node).join(',') === 'metric') {
      if (typeof node.metric !== 'string' || !opsMetrics(config).includes(node.metric) && node.metric !== name)
        throw new Error('계산할 지표를 확인해야 합니다');
    } else if (Object.keys(node).sort().join(',') === 'args,op' && ['add', 'sub', 'mul', 'div'].includes(node.op) &&
               Array.isArray(node.args) && node.args.length === 2) {
      node.args.forEach((arg) => validate(arg, depth + 1));
    } else throw new Error('계산 방식을 확인해야 합니다');
  };
  validate(expression, 1);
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
function opsEventVariablePreview(name, spec) {
  const field = opsEventFields[spec.field] || '요청';
  let meaning;
  if (spec.aggregate === 'count') meaning = '모든 요청을 세어';
  else if (spec.aggregate === 'count_if') {
    const suffix = {eq:'인', ne:'이 아닌', gt:'보다 큰', gte:' 이상인', lt:'보다 작은', lte:' 이하인'}[spec.compare] || '과 비교한';
    meaning = spec.field === 'record_id' && spec.value === null
      ? `객체 ID가 ${spec.compare === 'ne' ? '있는' : '없는'} 요청을 세어`
      : `${field}가 ${spec.value === '' || spec.value === undefined ? '입력한 값' : spec.value}${suffix} 요청을 세어`;
  } else if (spec.aggregate === 'distinct') meaning = `${field}의 서로 다른 값 개수를 세어`;
  else if (spec.aggregate === 'span_seconds') meaning = '첫 요청부터 마지막 요청까지 걸린 시간을 초 단위로 계산해';
  else meaning = `${field}의 ${{sum:'합계',avg:'평균',min:'최솟값',max:'최댓값'}[spec.aggregate] || '집계값'}을 계산해`;
  const interval = spec.window_seconds ? `최근 ${Number(spec.window_seconds) / 60}분 동안 ` : '';
  return `${safe(interval + meaning)} <strong>${safe(name || '변수 이름')}</strong>(으)로 사용합니다.`;
}
function opsEventMetricForm(config, name = '') {
  const spec = config.event_variables[name];
  const minutes = (spec?.window_seconds ?? config.window_seconds) / 60;
  return `<form id="ops-variable-form" class="ops-form rule-edit-form variable-form" data-kind="event_variables" data-name="${safe(name)}">
    <h3>시간별 요청 수 변수</h3><p class="hint">규칙마다 시간이 아니라 이 변수의 관측 기간을 정합니다. 같은 API·가명 요청자에 대해 평가 구간의 끝 시각부터 거슬러 셉니다. 평소 기준 선택은 필요하지 않습니다.</p>
    <label>변수 이름<input name="variable_name" required maxlength="64" pattern="[a-z][a-z0-9_]*" value="${safe(name)}" ${name ? 'readonly' : ''} placeholder="예: recent_reads"></label>
    <label>관측 기간 (분)<input name="window_minutes" type="number" required min="1" max="1440" step="1" value="${safe(minutes)}"></label>
    <p class="hint">기존 규칙의 평가 간격은 ${safe(config.window_seconds / 60)}분입니다. 이 변수는 설정한 기간의 요청을 그 평가 시점마다 집계합니다.</p>
    <button type="submit">변수 반영</button><button type="button" data-variable-cancel>취소</button><p role="status"></p></form>`;
}
function opsDerivedVariablePreview(config, name, spec) {
  const operand = (arg) => 'metric' in arg ? (opsMetricNames[arg.metric] || arg.metric || '지표') : String(arg.const ?? '숫자');
  if ('metric' in spec || 'const' in spec) return `<strong>${safe(name || '계산 변수')}</strong> = ${safe(operand(spec))}`;
  const symbol = {add:'+',sub:'−',mul:'×',div:'÷'}[spec.op] || '+';
  const args = spec.args || [{metric:'requests'}, {const:1}];
  if (args.some((arg) => 'op' in arg)) return `<strong>${safe(name || '계산 변수')}</strong> · 중첩 계산식: ${safe(opsFormulaText(spec))}${opsFormulaText(spec).includes('÷') ? '<br><small>나누는 값이 0이면 평가를 유보합니다.</small>' : ''}`;
  const formula = `${operand(args[0])} ${symbol} ${operand(args[1])}`;
  return `<strong>${safe(name || '계산 변수')}</strong> = ${safe(formula)}${spec.op === 'div' ? '<br><small>나누는 값이 0이면 평가를 유보합니다.</small>' : ''}`;
}
function opsVariableList(config, editRules) {
  const rows = (section) => Object.entries(config[section]).map(([name, spec]) =>
    `<div class="variable-row"><div class="variable-identity"><span class="variable-type">${section === 'event_variables' ? '기존 집계 지표' : '지표로 계산'}</span><div class="metric-help-label"><strong>${safe(name)}</strong>${opsMetricHelpButton(name, name)}</div></div>
    <span class="variable-meaning">${section === 'event_variables' ? opsEventVariablePreview(name, spec) : opsDerivedVariablePreview(config, name, spec)}</span>
    ${editRules && (section === 'derived_metrics' || (spec.aggregate === 'count' && spec.window_seconds)) ? `<div class="variable-row-actions"><button type="button" data-variable-edit="${section}" data-name="${safe(name)}">편집</button><button type="button" data-variable-delete="${section}" data-name="${safe(name)}">삭제</button></div>` : ''}</div>`).join('');
  return `<div id="ops-variable-list"><p class="variable-intro">아래 고정 지표는 별도 설정 없이 규칙과 계산식에서 바로 사용할 수 있습니다.</p>
    <div class="variable-builtins">${Object.entries(opsMetricNames).map(([name, label]) => `<span title="${safe(name)}">${safe(label)} <small>${safe(name)}</small>${opsMetricHelpButton(name, label)}</span>`).join('')}</div>
    ${Object.keys(config.event_variables).length ? '<p class="variable-help">기존 집계 지표의 이름과 참조를 유지합니다.</p>' : ''}${rows('event_variables')}${rows('derived_metrics')}${!Object.keys(config.event_variables).length && !Object.keys(config.derived_metrics).length ? '<p class="variable-empty">추가한 변수가 없습니다.</p>' : ''}</div>`;
}
function opsDerivedMetricForm(config, name = '') {
  const expr = config.derived_metrics[name];
  const metrics = opsMetrics(config).filter((key) => key !== name);
  const keys = ['7', '8', '9', '÷', '4', '5', '6', '×', '1', '2', '3', '−', '0', '.', '+'];
  return `<form id="ops-variable-form" class="ops-form rule-edit-form variable-form" data-kind="derived_metrics" data-name="${safe(name)}">
    <div class="variable-form-heading"><span class="variable-type">지표로 계산하기</span><h3>여러 지표를 계산식으로 조합하기</h3><p>지표 버튼과 숫자·연산자를 차례로 선택합니다. 괄호로 계산 순서를 지정할 수 있습니다.</p></div>
    <div class="variable-form-grid"><section class="variable-step-card"><span class="variable-step">1 · 계산식</span><h4>계산에 사용할 값</h4>
    <label>계산식<input name="formula" data-formula type="text" required spellcheck="false" autocomplete="off" value="${safe(expr ? opsFormulaText(expr) : '')}" placeholder="예: (fixed_status_404_count + requests × 2) ÷ requests"></label>
    <p class="variable-help">지표끼리 직접 계산할 수 있습니다. 곱하기·나누기와 괄호를 우선합니다.</p>
    <p class="variable-subheading">지표 넣기</p><div class="variable-metric-keys">${metrics.map((key) => `<div class="metric-key"><button type="button" data-insert-metric="${safe(key)}"><strong>${safe(opsMetricNames[key] || key)}</strong><small>${safe(key)}</small></button>${opsMetricHelpButton(key, opsMetricNames[key] || key)}</div>`).join('')}</div>
    <p class="variable-subheading">계산기</p><div class="variable-keypad"><button type="button" data-formula-key="(">(</button><button type="button" data-formula-key=")">)</button><button type="button" data-formula-backspace aria-label="마지막 문자 지우기">⌫</button><button type="button" data-formula-clear>전체 지우기</button>${keys.map((key) => `<button type="button" data-formula-key="${safe(key)}">${safe(key)}</button>`).join('')}</div>
    <p data-formula-feedback role="status"></p></section>
    <section class="variable-step-card"><span class="variable-step">2 · 이름 정하기</span><h4>규칙에서 선택할 계산 지표</h4>
    <label>계산 지표 이름<input name="variable_name" type="text" required maxlength="64" pattern="[a-z][a-z0-9_]*" value="${safe(name)}" placeholder="예: not_found_rate" ${name ? 'readonly' : ''}></label>
    <p class="variable-help">이름에는 영문 소문자·숫자·밑줄을 사용합니다.${name ? ' 참조 무결성을 위해 기존 이름은 변경할 수 없습니다.' : ''} 나누는 값이 0이면 평가를 유보합니다.</p></section></div>
    <div class="variable-preview"><span>계산 결과 미리보기</span><p data-variable-preview aria-live="polite">${expr ? opsDerivedVariablePreview(config, name, expr) : '지표와 숫자로 계산식을 구성합니다.'}</p></div>
    <div class="rule-edit-actions"><button type="submit">지표 추가하기</button><button type="button" data-variable-cancel>취소</button></div><p role="status"></p></form>`;
}
function opsRuleCondition(config, condition) {
  const metric = opsMetricNames[condition.metric] || condition.metric;
  const target = 'limit' in condition ? `평소 ${config.limits[condition.limit]?.quantile * 100}백분위`
    : `${condition.value}`;
  return `${metric} ${opsComparisons[condition.op]} ${target}`;
}
// Comparisons over one metric and one fixed value or matching baseline are editable.
function opsEditableComparison(config, node) {
  if (!node || Object.keys(node).sort().join() !== 'args,op' || !Object.hasOwn(opsComparisons, node.op) || !Array.isArray(node.args) || node.args.length !== 2) return null;
  const [left, right] = node.args;
  if (!left || Object.keys(left).join() !== 'metric' || !opsMetrics(config).includes(left.metric) || !right) return null;
  if (Object.keys(right).join() === 'limit' && config.limits[right.limit]?.metric === left.metric)
    return {metric: left.metric, op: node.op, limit: right.limit};
  if (Object.keys(right).join() === 'const' && typeof right.const === 'number' && Number.isFinite(right.const))
    return {metric: left.metric, op: node.op, value: right.const};
  return null;
}
function opsRuleConditionTree(config, rule) {
  if ('all' in rule) return {join: 'and', children: rule.all};
  let count = 0;
  const parse = (node, depth = 1) => {
    if (!node || depth > 15) return null;
    if (Object.keys(node).sort().join() === 'args,op' && ['and', 'or'].includes(node.op) && Array.isArray(node.args) && node.args.length >= 2 && node.args.length <= 16) {
      const children = node.args.map((child) => parse(child, depth + 1));
      return children.every(Boolean) ? {join: node.op, children} : null;
    }
    count++;
    return count <= 16 ? opsEditableComparison(config, node) : null;
  };
  const tree = parse(rule.when);
  return tree?.children ? tree : tree ? {join: 'and', children: [tree]} : null;
}
function opsRuleTreeSummary(config, node) {
  if (!node.children) return opsRuleCondition(config, node);
  let text = opsRuleTreeSummary(config, node.children[0]);
  let previous = null;
  for (const child of node.children.slice(1)) {
    const link = child.link || node.join;
    if (previous && previous !== link) text = `(${text})`;
    text += `${link === 'and' ? ' 그리고 (AND) ' : ' 또는 (OR) '}${opsRuleTreeSummary(config, child)}`;
    previous = link;
  }
  return `(${text})`;
}
function opsRuleList(config, editRules, active = true) {
  return `<div ${active ? 'id="ops-rule-list" ' : ''}class="rule-list">${Object.entries(config.rules).map(([name, rule]) => {
    const tree = opsRuleConditionTree(config, rule);
    const summary = tree && opsRuleTreeSummary(config, tree).slice(1, -1)
      || `복합 조건${['and', 'or'].includes(rule.when?.op) ? ` (상위 ${rule.when.op.toUpperCase()})` : ''} · 설정은 별도 검토 필요`;
    return `<div class="rule-row"><div><strong>${safe(rule.description || opsRuleNames[name] || name)}</strong> <span class="rule-id">${safe(name)}</span>
      <p>${safe(summary)}</p></div>
      <span>${rule.enabled ? '사용 중' : '꺼짐'}</span><span>${rule.alert ? '이상 알림' : '관찰만'}</span>
      ${editRules ? `<div class="rule-row-actions"><button type="button" data-rule-edit="${safe(name)}">편집</button><button type="button" data-rule-delete="${safe(name)}">삭제</button></div>` : ''}</div>`;
  }).join('')}</div>`;
}
function opsRuleReplayResult(result) {
  const verdict = result.alert === true ? '이상 징후' : result.alert === false ? '알림 없음' : '평가 유보';
  const signals = Object.entries(result.signals || {}).map(([name, signal]) =>
    `<div class="variable-row"><strong>${safe(opsRuleNames[name] || name)}</strong><span>${signal.matched === null ? '판정 유보' : signal.matched ? '조건 일치' : '조건 미일치'} · ${safe(Object.entries(signal.observed || {}).map(([metric, value]) =>
      `${opsMetricNames[metric] || metric}: ${value}`).join(' · ') || '관측값 없음')}</span></div>`).join('');
  return `<div class="ops-rule-result"><strong>${verdict}</strong><p class="hint">규칙 일치는 트래픽 이상 신호이며 BOLA 확정 판정이 아닙니다.${result.reason ? ` · ${safe(result.reason)}` : ''}</p>${signals}</div>`;
}
function opsRuleConditionEditor(config, condition) {
  const metric = condition.metric || config.limits[condition.limit]?.metric || opsMetrics(config)[0];
  const limits = Object.entries(config.limits).filter(([, value]) => value.metric === metric);
  const source = 'value' in condition || !limits.length ? 'fixed' : 'normal';
  const selected = condition.limit && limits.some(([key]) => key === condition.limit) ? condition.limit : limits[0]?.[0];
  return `<div class="rule-condition" data-condition><div class="metric-select"><label>관찰 지표<select data-rule-metric>${opsMetrics(config).map((key) =>
    `<option value="${safe(key)}"${key === metric ? ' selected' : ''}>${safe(opsMetricNames[key] || key)} (${safe(key)})</option>`).join('')}</select></label><button type="button" class="metric-help-trigger" data-metric-help-current aria-label="선택한 관찰 지표 설명 보기" title="선택한 관찰 지표 설명 보기">?</button></div>
    <label>비교<select data-rule-op>${Object.entries(opsComparisons).map(([op, symbol]) =>
      `<option value="${op}"${op === condition.op ? ' selected' : ''}>${symbol}</option>`).join('')}</select></label>
    <label>비교 대상<select data-rule-source><option value="normal"${source === 'normal' ? ' selected' : ''}${!limits.length ? ' disabled' : ''}>평소 기준</option><option value="fixed"${source === 'fixed' ? ' selected' : ''}>고정 숫자</option></select></label>
    <label data-normal ${source === 'fixed' ? 'hidden' : ''}>평소 기준<select data-rule-limit>${limits.map(([key, spec]) =>
      `<option value="${safe(key)}" data-limit="${safe(key)}"${key === selected ? ' selected' : ''}>${safe(opsMetricNames[metric] || metric)} (${safe(metric)}) · ${safe(spec.quantile * 100)}백분위 · ${safe(key)}</option>`).join('')}</select></label>
    <label data-normal ${source === 'fixed' ? 'hidden' : ''}>기준 백분위 (%)<input data-quantile type="number" min="0.1" max="99.9" step="any" value="${safe((config.limits[selected]?.quantile || .95) * 100)}"></label>
    <label data-fixed ${source === 'normal' ? 'hidden' : ''}>고정값<input data-rule-value type="number" step="any" value="${safe(condition.value == null ? '' : condition.value)}"></label>
    <button type="button" data-remove-condition aria-label="조건 삭제">삭제</button></div>`;
}
function opsRuleBlockEditor(config, child, join = 'and', first = false) {
  const link = child.link || join;
  return `<div class="rule-block" data-rule-block>
    ${first ? '' : `<label class="rule-link">앞 블록과 연결<select data-rule-link><option value="and"${link === 'and' ? ' selected' : ''}>그리고 (AND)</option><option value="or"${link === 'or' ? ' selected' : ''}>또는 (OR)</option></select></label>`}
    ${child.children ? opsRuleGroupEditor(config, child) : opsRuleConditionEditor(config, child)}</div>`;
}
function opsRuleGroupEditor(config, tree, root = false) {
  return `<div ${root ? 'id="ops-condition-list" ' : ''}class="rule-group${root ? ' rule-group-root' : ''}" data-rule-group data-join="${tree.join}">
    <div class="rule-group-heading"><strong>${root ? '규칙의 조건' : '조건 묶음 (괄호)'}</strong>${root ? '' : '<button type="button" data-remove-group>묶음 삭제</button>'}</div>
    <div class="rule-group-children" data-group-children>${tree.children.map((child, index) => opsRuleBlockEditor(config, child, tree.join, index === 0)).join('')}</div>
    <div class="rule-group-actions"><button type="button" data-add-condition>조건 추가</button><button type="button" data-add-group>조건 묶음 추가</button></div>
  </div>`;
}
function opsRuleEditForm(config, name, template = '') {
  const rule = config.rules[name];
  const tree = opsRuleConditionTree(config, rule);
  return `<form id="ops-rule-edit-form" class="ops-form rule-edit-form" data-name="${safe(name)}"${template ? ` data-new-rule="true" data-template="${safe(template)}"` : ''}><h3>${safe(name)} 규칙 ${template ? '새로 만들기' : '편집'}</h3>
    <label>규칙 설명<input name="description" maxlength="200" required value="${safe(template ? '' : rule.description || opsRuleNames[name] || name)}" placeholder="감시할 요청을 설명합니다"></label>
    <label><input name="enabled" type="checkbox"${rule.enabled ? ' checked' : ''}> 이 규칙 사용</label>
    <label>일치했을 때<select name="alert"><option value="true"${rule.alert ? ' selected' : ''}>이상 알림</option><option value="false"${!rule.alert ? ' selected' : ''}>관찰만 (알림 없음)</option></select></label>
    ${tree ? `<p class="hint">각 블록의 AND/OR는 바로 앞 블록과의 연결에만 적용됩니다. 왼쪽부터 계산하며, 조건 묶음은 괄호처럼 우선합니다. 하위 묶음에는 조건이 2개 이상 필요합니다. 평소 기준을 바꾸면 같은 기준을 쓰는 다른 규칙에도 반영됩니다.</p>${opsRuleGroupEditor(config, tree, true)}`
      : '<p class="hint">이 규칙은 복합 조건입니다. 현재 화면에서는 설명·사용·알림만 수정할 수 있고 조건식은 유지됩니다.</p>'}
    <div class="rule-edit-actions"><button type="submit">변경사항 반영</button><button type="button" data-cancel-rule>취소</button></div>
    <p class="save-status" role="status"></p></form>`;
}
function opsRuleEditorUpdate(config, name, values) {
  if (!Object.hasOwn(config.rules, name)) throw new Error('규칙을 찾을 수 없습니다');
  const description = values.description.trim();
  if (!description || description.length > 200) throw new Error('규칙 설명은 1~200자로 입력해야 합니다');
  if (typeof values.enabled !== 'boolean' || typeof values.alert !== 'boolean') throw new Error('사용·알림 설정을 확인해야 합니다');
  const copy = JSON.parse(JSON.stringify(config));
  const rule = copy.rules[name];
  rule.description = description;
  rule.enabled = values.enabled;
  rule.alert = values.alert;
  if (opsRuleConditionTree(copy, rule)) {
    const join = values.join === undefined ? ('all' in rule ? 'and' : 'or') : values.join;
    const tree = values.tree || {join, children: values.conditions};
    const touched = new Map();
    const condition = ({metric, source, limit, op, quantile, value}) => {
      if (!Object.hasOwn(opsComparisons, op)) throw new Error('조건 비교를 확인해야 합니다');
      metric = metric || copy.limits[limit]?.metric;
      if (!opsMetrics(copy).includes(metric)) throw new Error('조건 지표를 확인해야 합니다');
      source = source || ('limit' in {limit} && limit ? 'normal' : 'fixed');
      if (source === 'fixed') {
        if (typeof value !== 'number' || !Number.isFinite(value) || Math.abs(value) > 1e12)
          throw new Error('고정값은 유효한 숫자로 입력해야 합니다');
        return {metric, op, value};
      }
      if (source !== 'normal') throw new Error('조건 비교 대상을 확인해야 합니다');
      if (!limit) limit = Object.keys(copy.limits).find((key) => copy.limits[key].metric === metric);
      if (!Object.hasOwn(copy.limits, limit)) throw new Error('이 지표에 사용할 기존 평소 기준이 없습니다. 고정 숫자를 선택해야 합니다');
      if (copy.limits[limit].metric !== metric) throw new Error('지표와 평소 기준이 일치하지 않습니다');
      if (quantile !== undefined) {
        if (typeof quantile !== 'number' || !Number.isFinite(quantile) || quantile <= 0 || quantile >= 100)
          throw new Error('백분위는 0보다 크고 100보다 작은 숫자여야 합니다');
        if (touched.has(limit) && touched.get(limit) !== quantile) throw new Error('같은 기준의 백분위는 동일해야 합니다');
        touched.set(limit, quantile);
        copy.limits[limit].quantile = quantile / 100;
      }
      return {metric, op, limit};
    };
    let leaves = 0;
    const convert = (group, depth = 1, root = false) => {
      if (!group || !['and', 'or'].includes(group.join)) throw new Error('조건 결합 방식을 확인해야 합니다');
      if (depth > 15) throw new Error('연결이 너무 깊습니다. 조건을 묶음으로 나눠야 합니다');
      if (!Array.isArray(group.children) || group.children.length < (root ? 1 : 2)
          || group.children.length > 16) throw new Error('묶음에는 조건이 2개 이상 필요합니다');
      if (!values.tree && root && group.join === 'or' && group.children.length < 2)
        throw new Error('OR는 조건이 2개 이상이어야 합니다');
      const children = group.children.map((child) => {
        if (child?.children !== undefined) return convert(child, depth + 1);
        if (++leaves > 16) throw new Error('조건은 최대 16개입니다');
        const item = condition(child || {});
        return {op: item.op, args: [{metric: item.metric}, 'limit' in item ? {limit: item.limit} : {const: item.value}]};
      });
      let expression = children[0];
      let builtHere = false;
      for (let index = 1; index < children.length; index++) {
        const link = group.children[index].link ?? group.join;
        if (!['and', 'or'].includes(link)) throw new Error('블록 연결 방식을 확인해야 합니다');
        if (builtHere && expression.op === link && expression.args.length < 16) expression.args.push(children[index]);
        else { expression = {op: link, args: [expression, children[index]]}; builtHere = true; }
      }
      return expression;
    };
    const expression = convert(tree, 1, true);
    const booleanDepth = (node) => ['and', 'or'].includes(node.op)
      ? 1 + Math.max(...node.args.map(booleanDepth)) : 1;
    if (booleanDepth(expression) > 15) throw new Error('연결이 너무 깊습니다. 조건을 묶음으로 나눠야 합니다');
    // Keep the compact legacy representation for a plain AND of comparisons.
    if (tree.children.every((child, index) => child?.children === undefined && (!index || (child.link ?? tree.join) === 'and'))) {
      const comparisons = ['and', 'or'].includes(expression.op) ? expression.args : [expression];
      rule.all = comparisons.map(({op, args}) => ({metric: args[0].metric, op,
        ...('limit' in args[1] ? {limit: args[1].limit} : {value: args[1].const})}));
      delete rule.when;
    } else {
      rule.when = expression;
      delete rule.all;
    }
  } else if (values.tree || values.conditions) {
    throw new Error('이 조건식은 화면에서 편집할 수 없습니다');
  }
  return copy;
}

function opsRuleHistory(history) {
  return card('규칙 변경 이력', history.map((row) => `<details><summary>${safe(kst(row.at))} · ${safe(row.username)}</summary>${opsRuleList(row.payload.config, false, false)}</details>`).join('') || '<p class="hint">기본 규칙을 사용 중입니다. 저장한 변경 이력이 없습니다.</p>');
}

function opsReplayForm(user, data, editRules) {
  if (user.role === 'viewer') return '';
  if (!editRules) return card('현재 규칙', opsRuleList(data.rules, false));
  const editor = `<p class="hint">현재 적용 규칙: <span id="ops-rule-current-revision">${safe(data.rules_revision || '출고 기본값')}</span>. 관리자만 규칙을 적용할 수 있습니다.</p><div class="inventory-tools"><label>새 규칙 ID<input id="ops-rule-name" placeholder="new_rule"></label><label>만드는 방식<select id="ops-rule-template"><option value="__blank__">처음부터 만들기</option>${Object.keys(data.rules.rules).map((name) => `<option value="${safe(name)}">${safe(name)} 복사</option>`).join('')}</select></label><button type="button" id="ops-add-rule">규칙 추가</button></div><p id="ops-rule-changes" class="hint" role="status">변경 없음</p>`;
  return card('규칙 설정', `${editor}${opsRuleList(data.rules, true)}<div id="ops-rule-editor"></div>
    <details class="ops-variable-panel"><summary>규칙에 쓸 지표 <span>고정 지표를 선택하거나 이름을 지정한 계산 지표를 만들 수 있습니다</span></summary>
      ${opsVariableList(data.rules, true)}<div class="variable-choice"><button type="button" id="ops-add-event-variable"><strong>시간별 요청 수</strong><span>예: 최근 5분 요청 수</span></button><button type="button" id="ops-add-derived-variable"><strong>지표로 계산하기</strong><span>예: 404 응답 수 ÷ 전체 요청 수</span></button></div><div id="ops-variable-editor"></div><p id="ops-variable-status" role="status"></p></details>
    <dialog id="ops-metric-dialog" class="metric-help-dialog" aria-label="지표 계산 도움말"><div id="ops-metric-dialog-content"></div><form method="dialog"><button type="submit">닫기</button></form></dialog>
    <form id="ops-replay" class="ops-form"><input type="hidden" name="config">
      <p class="hint">로그나 시간대 선택 없이 규칙 설정을 저장합니다. 적용만으로 기존 로그를 분석하거나 실시간 감시를 시작하지 않습니다. 평소 기준이 필요한 조건은 기준이 없으면 판정을 유보합니다.</p>
      <button type="submit" id="ops-save-rules">규칙 적용</button>
      <section id="ops-rule-apply-confirm" class="backup-warning" role="alert" hidden><strong>이 규칙을 적용할까요?</strong><p id="ops-rule-apply-changes"></p><p>확인하면 현재 적용 중인 규칙이 새 버전으로 바뀝니다. 취소하면 변경 사항은 화면에만 남습니다. 적용해도 과거 로그를 재분석하거나 실시간 감시를 시작하지 않습니다.</p><div class="backup-confirm-actions"><button type="button" id="ops-confirm-rule-apply">적용 확인</button><button type="button" id="ops-cancel-rule-apply">취소</button></div></section>
      <p id="ops-replay-status" class="save-status" role="status"></p><div id="ops-replay-result"></div></form>`);
}

function opsBindReplay(data, editRules, draft = null, activeRules = null) {
  const form = $('#ops-replay'); if (!form) return;
  const fields = form.elements;
  fields.config.value = JSON.stringify(draft || data.rules);
  const metricDialog = $('#ops-metric-dialog');
  $('#page').addEventListener('click', (event) => {
    const help = event.target.closest('[data-metric-help], [data-metric-help-current]');
    if (!help) return;
    const name = help.hasAttribute('data-metric-help-current')
      ? help.closest('[data-condition]')?.querySelector('[data-rule-metric]')?.value : help.dataset.metricHelp;
    const content = opsMetricHelp(JSON.parse(fields.config.value), name);
    if (!content) return;
    $('#ops-metric-dialog-content').innerHTML = content;
    metricDialog.showModal();
  });
  const status = $('#ops-replay-status');
  const editor = editRules ? $('#ops-rule-editor') : null;
  let appliedRules = activeRules || data.rules;
  let syncSavedRules;
  const confirmation = $('#ops-rule-apply-confirm');
  let pending = null;
  let applying = false;
  const dismiss = () => { pending = null; confirmation.hidden = true; };
  const invalidate = () => { dismiss(); status.textContent = ''; };
  form.addEventListener('input', invalidate);
  form.addEventListener('change', invalidate);
  if (editRules) {
    const changes = $('#ops-rule-changes');
    if (draft) {
      changes.textContent = opsRuleChanges(appliedRules, draft);
      status.textContent = '백업을 검토용으로 불러왔습니다. 아직 적용되지 않았습니다. 내용을 확인한 뒤 규칙을 적용해야 합니다.';
    }
    const current = () => JSON.parse(fields.config.value);
    const variableEditor = $('#ops-variable-editor');
    const variableStatus = $('#ops-variable-status');

    const applyDraft = (next) => {
      fields.config.value = JSON.stringify(next);
      changes.textContent = opsRuleChanges(appliedRules, next);
      $('#ops-rule-list').innerHTML = opsRuleList(next, true).replace(/^<div[^>]*>|<\/div>$/g, '');
      $('#ops-variable-list').innerHTML = opsVariableList(next, true).replace(/^<div[^>]*>|<\/div>$/g, '');
      const template = $('#ops-rule-template'); const selected = template.value;
      template.innerHTML = `<option value="__blank__">처음부터 만들기</option>${Object.keys(next.rules).map((key) => `<option value="${safe(key)}">${safe(key)} 복사</option>`).join('')}`;
      if ([...template.options].some((option) => option.value === selected)) template.value = selected;
      invalidate();
      $('#ops-replay-result').innerHTML = '';
    };
    syncSavedRules = (fresh) => {
      data.rules = fresh.rules;
      data.rules_revision = fresh.rules_revision;
      data.rule_history = fresh.rule_history;
      appliedRules = fresh.rules;
      applyDraft(fresh.rules);
      $('#ops-rule-current-revision').textContent = fresh.rules_revision || '출고 기본값';
      const history = $('#ops-rule-history');
      if (history) history.innerHTML = opsRuleHistory(fresh.rule_history);
      $('#ops-loaded-backup')?.remove();
    };
    $('#ops-rule-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-rule-edit]');
      const remove = event.target.closest('[data-rule-delete]');
      if (!button && !remove) return;
      if (variableEditor.querySelector('form')) { variableStatus.textContent = '편집 중인 변수를 먼저 반영하거나 취소해야 합니다'; return; }
      if (remove) {
        if (editor.querySelector('form')) { status.textContent = '편집 중인 규칙을 먼저 반영하거나 취소해야 합니다'; return; }
        if (remove.dataset.confirmDelete !== 'true') {
          $('#ops-rule-list').querySelectorAll('[data-confirm-delete]').forEach((item) => { delete item.dataset.confirmDelete; item.textContent = '삭제'; });
          remove.dataset.confirmDelete = 'true'; remove.textContent = '삭제 확인';
          status.textContent = '다시 누르면 검토 중인 규칙에서 삭제됩니다. 규칙 적용을 확인해야 저장됩니다.';
          return;
        }
        try { applyDraft(opsRuleEditorDelete(current(), remove.dataset.ruleDelete)); status.textContent = '규칙 삭제를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.'; }
        catch (error) { status.textContent = error.message; }
        return;
      }
      $('#ops-rule-list').querySelectorAll('[data-confirm-delete]').forEach((item) => { delete item.dataset.confirmDelete; item.textContent = '삭제'; });
      editor.innerHTML = opsRuleEditForm(current(), button.dataset.ruleEdit);
      editor.scrollIntoView({block: 'nearest'});
    });
    const openVariable = (name = '', section = 'derived_metrics') => {
      if (editor.querySelector('form')) { status.textContent = '편집 중인 규칙을 먼저 반영하거나 취소해야 합니다'; return; }
      if (variableEditor.querySelector('form')) { variableStatus.textContent = '편집 중인 지표를 먼저 반영하거나 취소해야 합니다'; return; }
      variableEditor.innerHTML = section === 'event_variables' ? opsEventMetricForm(current(), name) : opsDerivedMetricForm(current(), name);
      variableStatus.textContent = '';
      variableEditor.scrollIntoView({block: 'nearest'});
    };
    $('#ops-add-derived-variable').addEventListener('click', () => openVariable());
    $('#ops-add-event-variable').addEventListener('click', () => openVariable('', 'event_variables'));
    $('#ops-variable-list').addEventListener('click', (event) => {
      const edit = event.target.closest('[data-variable-edit]');
      const remove = event.target.closest('[data-variable-delete]');
      if (edit) openVariable(edit.dataset.name, edit.dataset.variableEdit);
      if (remove) {
        try { applyDraft(opsVariableDelete(current(), remove.dataset.variableDelete, remove.dataset.name)); variableStatus.textContent = '변수 삭제를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.'; }
        catch (error) { variableStatus.textContent = error.message; }
      }
    });
    const updateVariablePreview = () => {
      const variableForm = variableEditor.querySelector('form');
      if (!variableForm) return;
      if (variableForm.dataset.kind === 'event_variables') return;
      const value = variableForm.elements;
      const name = variableForm.dataset.name || value.variable_name.value.trim();
      const feedback = variableForm.querySelector('[data-formula-feedback]');
      if (!value.formula.value.trim()) {
        feedback.textContent = ''; feedback.dataset.invalid = 'false';
        variableForm.querySelector('[data-variable-preview]').textContent = '지표와 숫자로 계산식을 구성합니다.';
        return;
      }
      try {
        if (!variableForm.dataset.name && name && Object.hasOwn(current().derived_metrics, name))
          throw new Error('이미 사용 중인 계산 지표 이름입니다');
        const expression = opsParseFormula(value.formula.value, current(), name);
        if (name) opsDerivedMetricUpdate(current(), name, expression);
        feedback.textContent = name ? '계산식이 완성됐습니다. 실제 지표 값은 로그 평가 시 계산됩니다.' : '계산식이 완성됐습니다. 변수 이름을 입력해야 합니다.';
        feedback.dataset.invalid = 'false';
        variableForm.querySelector('[data-variable-preview]').innerHTML = opsDerivedVariablePreview(current(), name, expression);
      } catch (error) {
        feedback.textContent = error.message;
        feedback.dataset.invalid = 'true';
        variableForm.querySelector('[data-variable-preview]').textContent = '계산식을 완성하면 여기에서 확인할 수 있습니다.';
      }
    };
    variableEditor.addEventListener('input', () => { invalidate(); updateVariablePreview(); });
    variableEditor.addEventListener('click', (event) => {
      if (event.target.matches('[data-variable-cancel]')) variableEditor.innerHTML = '';
      const key = event.target.closest('[data-insert-metric], [data-formula-key], [data-formula-backspace], [data-formula-clear]');
      if (!key) return;
      const input = variableEditor.querySelector('[data-formula]');
      if (!input) return;
      const start = input.selectionStart, end = input.selectionEnd;
      if (key.hasAttribute('data-formula-clear')) input.value = '';
      else if (key.hasAttribute('data-formula-backspace')) input.setRangeText('', start === end ? Math.max(0, start - 1) : start, end, 'end');
      else {
        const metric = key.dataset.insertMetric;
        const character = key.dataset.formulaKey;
        const value = metric ? `${metric} ` : ['+', '−', '×', '÷'].includes(character) ? ` ${character} ` : character;
        input.setRangeText(value, start, end, 'end');
      }
      input.focus(); input.dispatchEvent(new Event('input', {bubbles:true}));
    });

    variableEditor.addEventListener('submit', (event) => {
      event.preventDefault();
      const variableForm = event.target;
      try {
        const name = variableForm.dataset.name || variableForm.elements.variable_name.value.trim();
        if (variableForm.dataset.kind === 'event_variables') {
          if (!variableForm.dataset.name && Object.hasOwn(current().event_variables, name))
            throw new Error('이미 사용 중인 집계 변수 이름입니다');
          const minutes = Number(variableForm.elements.window_minutes.value);
          if (!Number.isInteger(minutes) || minutes < 1 || minutes > 1440) throw new Error('관측 기간은 1~1440분이어야 합니다');
          applyDraft(opsEventVariableUpdate(current(), name, {aggregate:'count', window_seconds:minutes * 60}));
          variableEditor.innerHTML = '';
          variableStatus.textContent = '변수를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.';
          return;
        }
        if (!variableForm.dataset.name && Object.hasOwn(current().derived_metrics, name))
          throw new Error('이미 사용 중인 계산 지표 이름입니다');
        const next = opsDerivedMetricUpdate(current(), name,
          opsParseFormula(variableForm.elements.formula.value, current(), name));
        applyDraft(next); variableEditor.innerHTML = '';
        variableStatus.textContent = '변수를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.';
      } catch (error) { variableForm.querySelector('.rule-edit-actions + [role=status]').textContent = error.message; }
    });
    editor.addEventListener('input', () => { invalidate(); const message = editor.querySelector('[role=status]'); if (message) message.textContent = ''; });
    editor.addEventListener('change', (event) => {
      invalidate();

      if (event.target.matches('[data-rule-metric]')) {
        const row = event.target.closest('[data-condition]');
        const source = row.querySelector('[data-rule-source]').value;
        const condition = {metric: event.target.value, op: row.querySelector('[data-rule-op]').value};
        if (source === 'fixed') {
          const value = row.querySelector('[data-rule-value]').value.trim();
          condition.value = value ? Number(value) : null;
        }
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
        const list = event.target.closest('[data-rule-group]').querySelector(':scope > [data-group-children]');
        if (editor.querySelectorAll('[data-condition]').length >= 16) { editor.querySelector('[role=status]').textContent = '조건은 최대 16개입니다'; return; }
        const config = current(); const key = Object.keys(config.limits)[0];
        list.insertAdjacentHTML('beforeend', opsRuleBlockEditor(config, {limit: key, op: 'gt', link: 'and'}, 'and', !list.children.length));
        invalidate(); editor.querySelector('[role=status]').textContent = '';
      }
      if (event.target.matches('[data-add-group]')) {
        if (editor.querySelectorAll('[data-condition]').length >= 16) { editor.querySelector('[role=status]').textContent = '조건은 최대 16개입니다'; return; }
        const group = event.target.closest('[data-rule-group]');
        let depth = 0;
        for (let parent = group; parent; parent = parent.parentElement.closest('[data-rule-group]')) depth++;
        if (depth >= 8) { editor.querySelector('[role=status]').textContent = '묶음은 8단계 이하로 구성해야 합니다'; return; }
        const config = current(); const key = Object.keys(config.limits)[0];
        const list = group.querySelector(':scope > [data-group-children]');
        list.insertAdjacentHTML('beforeend', opsRuleBlockEditor(config,
          {join: 'and', link: 'and', children: [{limit: key, op: 'gt'}]}, 'and', !list.children.length));
        invalidate(); editor.querySelector('[role=status]').textContent = '';
      }
      if (event.target.matches('[data-remove-condition]')) {
        const block = event.target.closest('[data-rule-block]');
        const list = block.parentElement;
        block.remove(); list.firstElementChild?.querySelector(':scope > .rule-link')?.remove(); invalidate();
      }
      if (event.target.matches('[data-remove-group]')) {
        const block = event.target.closest('[data-rule-block]');
        const list = block.parentElement;
        block.remove(); list.firstElementChild?.querySelector(':scope > .rule-link')?.remove(); invalidate();
      }
    });
    editor.addEventListener('submit', (event) => {
      event.preventDefault();
      const editForm = event.target;
      try {
        const config = editForm.dataset.newRule === 'true'
          ? opsRuleEditorAdd(current(), editForm.dataset.name, editForm.dataset.template) : current();
        const rule = config.rules[editForm.dataset.name];
        const readCondition = (row) => ({
          metric: row.querySelector('[data-rule-metric]').value,
          source: row.querySelector('[data-rule-source]').value,
          limit: row.querySelector('[data-rule-limit]').value, op: row.querySelector('[data-rule-op]').value,
          quantile: row.querySelector('[data-quantile]').value.trim() ? Number(row.querySelector('[data-quantile]').value) : NaN,
          value: row.querySelector('[data-rule-value]').value.trim() ? Number(row.querySelector('[data-rule-value]').value) : NaN
        });
        const readGroup = (group) => ({join: group.dataset.join,
          children: [...group.querySelector(':scope > [data-group-children]').children].map((block, index) => {
            const nested = block.querySelector(':scope > [data-rule-group]');
            const value = nested ? readGroup(nested) : readCondition(block.querySelector(':scope > [data-condition]'));
            if (index) value.link = block.querySelector(':scope > .rule-link [data-rule-link]').value;
            return value;
          })});
        const root = editForm.querySelector('#ops-condition-list');
        const next = opsRuleEditorUpdate(config, editForm.dataset.name, {
          description: editForm.elements.description.value, enabled: editForm.elements.enabled.checked,
          alert: editForm.elements.alert.value === 'true', tree: root ? readGroup(root) : undefined
        });
        applyDraft(next); editor.innerHTML = '';
        status.textContent = '화면에 변경사항을 반영했습니다. 규칙 적용을 확인해야 저장됩니다.';
      } catch (error) { editForm.querySelector('[role=status]').textContent = error.message; }
    });
    $('#ops-add-rule').addEventListener('click', () => {
      try {
        if (editor.querySelector('form') || variableEditor.querySelector('form')) throw new Error('편집 중인 규칙·변수를 먼저 반영하거나 취소해야 합니다');
        const name = $('#ops-rule-name').value.trim();
        const template = $('#ops-rule-template').value;
        const next = opsRuleEditorAdd(current(), name, template);
        editor.innerHTML = opsRuleEditForm(next, name, template);
        status.textContent = '새 규칙의 설명과 조건을 입력해야 합니다. 규칙을 적용하기 전까지 저장되지 않습니다.';
      } catch (error) { status.textContent = error.message; }
    });
  }
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    if (applying) return;
    try {
      if (editor.querySelector('#ops-rule-edit-form') || $('#ops-variable-editor').querySelector('form'))
        throw new Error('편집 중인 규칙·변수를 먼저 반영하거나 취소해야 합니다');
      const config = JSON.parse(fields.config.value);
      pending = {config, rules_revision: data.rules_revision, raw: fields.config.value};
      $('#ops-rule-apply-changes').textContent = opsRuleChanges(appliedRules, config);
      confirmation.hidden = false;
      confirmation.scrollIntoView({block: 'nearest'});
    } catch (error) { dismiss(); status.textContent = error.message; }
  });
  $('#ops-cancel-rule-apply').addEventListener('click', () => { if (!applying) dismiss(); });
  $('#ops-confirm-rule-apply').addEventListener('click', async () => {
    if (!pending || applying) return;
    if (fields.config.value !== pending.raw || data.rules_revision !== pending.rules_revision ||
        editor.querySelector('form') || $('#ops-variable-editor').querySelector('form')) {
      invalidate(); status.textContent = '편집 내용이 바뀌었습니다. 다시 확인한 뒤 적용해야 합니다.';
      return;
    }
    const body = {config: pending.config, rules_revision: pending.rules_revision};
    const button = $('#ops-save-rules');
    const confirmButton = $('#ops-confirm-rule-apply');
    const cancelButton = $('#ops-cancel-rule-apply');
    const editing = ['#ops-rule-list', '#ops-rule-editor', '#ops-variable-list', '#ops-variable-editor', '#ops-add-rule', '#ops-add-derived-variable']
      .map((selector) => $(selector)).filter(Boolean);
    applying = true;
    button.disabled = true; confirmButton.disabled = true; cancelButton.disabled = true;
    editing.forEach((element) => { element.inert = true; });
    try {
      const saved = await opsPost('/api/analyzers/rules/apply', body);
      const fresh = await api('/api/operations');
      if (fresh.rules_revision !== saved.id) throw new Error('저장 후 버전을 확인하지 못했습니다. 새로고침하여 확인해야 합니다');
      dismiss();
      syncSavedRules(fresh);
      status.textContent = '규칙을 적용하고 감사 이력에 기록했습니다. 저장만 수행했으며 트래픽 분석은 시작하지 않았습니다.';
    } catch (error) { dismiss(); status.textContent = error.message; }
    finally {
      applying = false;
      button.disabled = false; confirmButton.disabled = false; cancelButton.disabled = false;
      editing.forEach((element) => { element.inert = false; });
    }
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

function opsBackupRows(backups) {
  if (!backups.length) return '<p class="hint">서버에 저장된 규칙 백업이 없어요.</p>';
  return `<div class="rule-list">${backups.map((row) => `<div class="rule-row backup-row"><div><strong>${safe(row.filename)}</strong><p>${safe(kst(row.at))} · ${safe(row.username)} · 적용본 ${safe(row.source_revision || '출고 기본값')}</p></div><div class="rule-row-actions"><a href="/api/analyzers/backups/${encodeURIComponent(row.id)}/download" download="${safe(row.filename)}">파일 다운로드</a><button type="button" data-backup-load="${safe(row.id)}" data-backup-filename="${safe(row.filename)}">백업 불러오기</button><button type="button" data-backup-delete="${safe(row.id)}">삭제</button></div></div>`).join('')}</div>`;
}

async function renderRuleBackups(user) {
  if (user.role !== 'admin') { $('#page').textContent = '관리자만 규칙 백업을 관리할 수 있어요.'; return; }
  const [data, backups] = await Promise.all([api('/api/operations'), api('/api/analyzers/backups')]);
  $('#page-title').textContent = '규칙 백업 관리';
  $('#page').innerHTML = card('규칙 백업 관리', `<p class="hint">백업 하기는 현재 적용된 규칙을 서버에 저장해요. 파일 다운로드는 저장된 백업의 파일을 받아요. 불러온 규칙은 바로 적용되지 않습니다. 트래픽 규칙에서 변경 사항을 확인하고 규칙 적용을 확정해야 해요.</p>
    <div class="backup-actions"><button type="button" id="ops-create-backup">백업 하기</button><button type="button" id="ops-open-restore" aria-expanded="false" aria-controls="ops-backup-restore">백업 불러오기</button></div>
    <p id="ops-backup-status" role="status"></p>
    <section id="ops-backup-confirm" class="backup-warning" role="alert" hidden><strong>이 백업을 불러올까요?</strong><p id="ops-backup-confirm-name"></p><p>현재 적용 중인 규칙은 바뀌지 않지만, 저장하지 않은 편집 내용은 사라질 수 있어요. 불러온 뒤 트래픽 규칙 화면에서 변경 사항을 확인하고 규칙 적용을 확정해야 합니다.</p><div class="backup-confirm-actions"><button type="button" id="ops-confirm-backup-load">불러오기 확인</button><button type="button" id="ops-cancel-backup-load">취소</button></div></section>
    <section id="ops-backup-delete-confirm" class="backup-warning" role="alert" hidden><strong>이 백업을 삭제할까요?</strong><p id="ops-backup-delete-name"></p><p>서버에 저장된 이 백업 파일이 삭제되며 되돌릴 수 없습니다. 현재 적용 중인 규칙은 바뀌지 않습니다.</p><div class="backup-confirm-actions"><button type="button" id="ops-confirm-backup-delete">삭제 확인</button><button type="button" id="ops-cancel-backup-delete">취소</button></div></section>
    <section id="ops-backup-restore" hidden aria-label="백업 불러오기"><h3>서버에 보관된 백업</h3><p class="hint">백업 하기에서 서버에 저장한 규칙입니다. 원하는 백업을 불러오거나 파일 다운로드를 누르세요.</p>
      <div id="ops-backups-list">${opsBackupRows(backups.backups)}</div>
      <h3>내 파일에서 불러오기</h3><div id="ops-backup-dropzone" class="backup-dropzone"><strong>백업 파일을 여기에 끌어다 놓기</strong><span>또는</span><button type="button" id="ops-select-backup-file">파일 선택하기</button><input type="file" id="ops-backup-file" class="sr-only" accept=".json,application/json"><span id="ops-backup-file-name" role="status">선택한 파일 없음</span></div>
      <button type="button" id="ops-import-backup" disabled>선택한 파일 불러오기</button><p class="hint">파일은 서버에서 유효성을 검사하며, 적용 중인 규칙은 바뀌지 않습니다. 최대 1MB.</p>
    </section>`, {wide: true});
  const status = $('#ops-backup-status');
  const restore = $('#ops-backup-restore');
  const confirmation = $('#ops-backup-confirm');
  const deleteConfirmation = $('#ops-backup-delete-confirm');
  let pendingLoad = null;
  let pendingDelete = null;
  const cancelLoad = () => { pendingLoad = null; confirmation.hidden = true; };
  const cancelDelete = () => { pendingDelete = null; deleteConfirmation.hidden = true; };
  const askLoad = (source) => {
    cancelDelete();
    pendingLoad = source;
    $('#ops-backup-confirm-name').textContent = source.name;
    confirmation.hidden = false;
    status.textContent = '';
    confirmation.scrollIntoView({block: 'center'});
  };
  $('#ops-cancel-backup-load').addEventListener('click', cancelLoad);
  $('#ops-cancel-backup-delete').addEventListener('click', cancelDelete);
  $('#ops-open-restore').addEventListener('click', (event) => {
    restore.hidden = !restore.hidden;
    if (restore.hidden) { cancelLoad(); cancelDelete(); }
    event.target.setAttribute('aria-expanded', String(!restore.hidden));
  });
  let selectedFile = null;
  const fileInput = $('#ops-backup-file');
  const dropzone = $('#ops-backup-dropzone');
  const selectFile = (file) => {
    cancelLoad();
    cancelDelete();
    selectedFile = file || null;
    $('#ops-backup-file-name').textContent = selectedFile ? selectedFile.name : '선택한 파일 없음';
    $('#ops-import-backup').disabled = !selectedFile;
    status.textContent = selectedFile && selectedFile.size > 1_000_000 ? '1MB 이하의 백업 파일을 선택하세요' : '';
  };
  $('#ops-select-backup-file').addEventListener('click', () => fileInput.click());
  fileInput.addEventListener('change', () => selectFile(fileInput.files[0]));
  for (const name of ['dragenter', 'dragover']) dropzone.addEventListener(name, (event) => {
    event.preventDefault(); dropzone.classList.add('is-dragging');
  });
  dropzone.addEventListener('dragleave', (event) => {
    if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove('is-dragging');
  });
  dropzone.addEventListener('drop', (event) => {
    event.preventDefault(); dropzone.classList.remove('is-dragging');
    selectFile(event.dataTransfer?.files?.[0]);
  });
  const stage = async (config, name) => {
    const checked = await opsPost('/api/analyzers/backups/validate', {config});
    sessionStorage.setItem('ops-rule-backup-draft', JSON.stringify({...checked, source_name: name}));
    location.assign('/analyzers');
  };
  $('#ops-create-backup').addEventListener('click', async (event) => {
    event.target.disabled = true;
    try {
      const saved = await opsPost('/api/analyzers/backups', {rules_revision: data.rules_revision});
      cancelDelete();
      $('#ops-backups-list').innerHTML = opsBackupRows((await api('/api/analyzers/backups')).backups);
      status.textContent = `${saved.filename} 백업을 서버에 저장했어요. 목록에서 파일을 받을 수 있어요.`;
    } catch (error) { status.textContent = error.message; }
    finally { event.target.disabled = false; }
  });
  $('#ops-import-backup').addEventListener('click', async (event) => {
    if (selectedFile) askLoad({kind: 'file', name: selectedFile.name, file: selectedFile});
  });
  $('#ops-confirm-backup-load').addEventListener('click', async (event) => {
    if (!pendingLoad) return;
    const source = pendingLoad;
    event.target.disabled = true;
    try {
      let config;
      if (source.kind === 'file') {
        if (source.file.size > 1_000_000) throw new Error('1MB 이하의 백업 파일을 선택하세요');
        try { config = JSON.parse(await source.file.text()); }
        catch { throw new Error('백업 파일을 읽을 수 없어요'); }
      } else config = (await api(`/api/analyzers/backups/${encodeURIComponent(source.id)}`)).config;
      await stage(config, source.name);
    } catch (error) { status.textContent = error.message; }
    finally { event.target.disabled = false; cancelLoad(); }
  });
  $('#ops-backups-list').addEventListener('click', async (event) => {
    const load = event.target.closest('[data-backup-load]');
    const remove = event.target.closest('[data-backup-delete]');
    if (!load && !remove) return;
    const button = load || remove;
    if (load) { askLoad({kind: 'stored', name: load.dataset.backupFilename, id: load.dataset.backupLoad}); return; }
    cancelLoad();
    pendingDelete = {id: button.dataset.backupDelete, name: button.closest('.backup-row').querySelector('strong').textContent};
    $('#ops-backup-delete-name').textContent = pendingDelete.name;
    deleteConfirmation.hidden = false;
    status.textContent = '';
    deleteConfirmation.scrollIntoView({block: 'center'});
  });
  $('#ops-confirm-backup-delete').addEventListener('click', async (event) => {
    if (!pendingDelete) return;
    const source = pendingDelete;
    event.target.disabled = true;
    try {
      const url = `/api/analyzers/backups/${encodeURIComponent(source.id)}`;
      const response = await fetch(url, {method:'DELETE'});
      if (response.status === 401) { location.assign('/login'); return; }
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      $('#ops-backups-list').innerHTML = opsBackupRows((await api('/api/analyzers/backups')).backups);
      status.textContent = '백업을 삭제했어요. 적용 중인 규칙은 유지됩니다.';
    } catch (error) { status.textContent = error.message; }
    finally { event.target.disabled = false; cancelDelete(); }
  });
}

function opsTakeBackupDraft(data) {
  const raw = sessionStorage.getItem('ops-rule-backup-draft');
  if (!raw) return {draft: null, notice: '', sourceName: '', activeRules: null};
  sessionStorage.removeItem('ops-rule-backup-draft');
  try {
    const imported = JSON.parse(raw);
    if (imported.rules_revision !== data.rules_revision)
      return {draft: null, notice: '규칙 버전이 바뀌어 백업을 불러오지 않았습니다. 백업 관리에서 다시 선택해야 합니다.'};
    if (!imported.config || !imported.config.rules || !imported.config.limits)
      throw new Error('invalid draft');
    return {draft: imported.config, notice: '', sourceName: imported.source_name || '선택한 백업',
      activeRules: imported.active_config || data.rules};
  } catch { return {draft: null, notice: '백업을 읽지 못했습니다. 백업 관리에서 다시 선택해야 합니다.'}; }
}

function opsBaselineForm(user, data) {
  if (user.role === 'viewer') return '';
  if (!data.groups.length) return card('정상 기준 선택',
    '<p class="hint">먼저 API 인벤토리에서 게이트웨이 로그를 반영해야 과거 정상 구간을 선택할 수 있습니다.</p>');
  return card('정상 기준 선택', `<form id="ops-baseline" class="ops-form"><p class="hint">수집된 요청 중 정상으로 확인한 과거 구간을 직접 지정합니다. 규칙 적용과 별개이며, 저장만으로 과거 결과를 다시 평가하지 않습니다.</p><label>API·요청자<select name="group" required><option value="">선택하세요</option>${data.groups.map((group, index) => `<option value="${index}">${safe(group.api_id)} · ${safe(group.actor)} · ${group.requests}회</option>`).join('')}</select></label><label>확인된 정상 구간 시작 시각 (한 줄에 하나)<textarea name="normal" rows="5" required placeholder="2026-10-30T00:00:00+09:00"></textarea></label><p class="hint">시간대가 포함된 시각을 입력하세요. 필요한 구간 수와 길이는 현재 규칙을 따릅니다. 다른 API·요청자나 자료가 부족한 구간은 정상 판정하지 않습니다.</p><label><input name="complete_windows_confirmed" type="checkbox" required> 선택한 모든 정상 구간에 빠진 요청이 없는지 직접 확인했습니다. 자동으로 완전성을 증명하지는 않습니다.</label><button type="submit">정상 기준 저장</button><p id="ops-baseline-status" class="save-status" role="status"></p></form>`);
}

function opsBindBaseline(data) {
  const form = $('#ops-baseline');
  if (!form) return;
  const status = $('#ops-baseline-status');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const button = form.querySelector('[type=submit]');
    button.disabled = true;
    status.textContent = '';
    try {
      const fields = form.elements;
      const group = data.groups[fields.group.value];
      if (!group) throw new Error('API·요청자를 선택하세요');
      const normal_starts = fields.normal.value.split('\n').map((value) => value.trim()).filter(Boolean);
      if (!normal_starts.length) throw new Error('확인된 정상 구간을 입력하세요');
      const selected = await opsPost('/api/analyzers/baseline',
        {api_id: group.api_id, actor: group.actor, normal_starts,
         complete_windows_confirmed: fields.complete_windows_confirmed.checked});
      status.textContent = `정상 기준 ${selected.normal_starts.length}구간 저장됐습니다. ${data.ingest?.state === 'running' ? '다음 자동 수집에서' : '다음 게이트웨이 로그 반영 시'} 완료된 구간을 평가합니다.`;
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
}

async function renderOps(user, path) {
  const data = await api('/api/operations');
  if (path === '/traffic') {
    $('#page-title').textContent = '트래픽 분석';
    const apis = [...new Set(data.analyses.map((row) => row.payload.result?.api_id).filter(Boolean))];
    const filters = `<div class="inventory-tools"><label>API<select id="analysis-api"><option value="all">전체</option>${apis.map((name) => `<option value="${safe(name)}">${safe(name)}</option>`).join('')}</select></label><label>검증 결과<select id="analysis-outcome"><option value="all">전체</option><option value="alert">알림 조건 충족</option><option value="clear">알림 조건 미충족</option><option value="hold">평가 유보</option></select></label><span id="analysis-count" role="status"></span></div>`;
    $('#page').innerHTML = (data.ingest?.state === 'running'
      ? '<div class="analysis-notice"><strong>게이트웨이 요청 자동 수집</strong><span>설정된 로그의 새 요청을 백그라운드에서 반영합니다. 닫힌 구간을 규칙으로 평가하며, 이상 징후는 BOLA 확정 판정이 아닙니다.</span></div>'
      : '<div class="analysis-notice"><strong>수집 반영 시 규칙 평가</strong><span>지정된 정상 기준으로 게이트웨이 로그를 반영할 때 완료된 구간을 평가합니다. 자동 수집은 실행 중이지 않으며 BOLA 판정은 아닙니다.</span></div>')
      + card('API 요청 추이', trafficChartPanel())
      + opsBaselineForm(user, data)
      + card('규칙 평가 결과와 조치 상태', '<p class="hint">최근 50개 평가 기준입니다. 평가 유보는 정상 판정이 아니며 알림도 BOLA 확정 판정이 아닙니다.</p>' + filters + '<div id="analysis-results"></div>', { period: '트래픽 규칙', href: '/analyzers' });
    const drawResults = () => {
      const rows = data.analyses.filter((row) => ($('#analysis-api').value === 'all' || row.payload.result?.api_id === $('#analysis-api').value)
        && ($('#analysis-outcome').value === 'all' || (row.payload.result?.alert === true ? 'alert' : row.payload.result?.alert === false ? 'clear' : 'hold') === $('#analysis-outcome').value));
      $('#analysis-count').textContent = `${rows.length} / ${data.analyses.length}회`;
      $('#analysis-results').innerHTML = rows.length ? opsResults(rows, 'analysis', user, data.rule_history, data.explanations) : '<p class="hint">표시할 규칙 평가 결과가 없습니다. 먼저 게이트웨이 로그를 반영하세요.</p>';
      opsBindStates(); opsBindExplain(data.explanations, drawResults);
    };
    $('#analysis-api').addEventListener('change', drawResults);
    $('#analysis-outcome').addEventListener('change', drawResults);
    drawResults(); bindTrafficChart(); opsBindBaseline(data);
  } else if (path === '/analyzers') {
    $('#page-title').textContent = '트래픽 규칙';
    const {draft, notice, sourceName, activeRules} = user.role === 'admin' ? opsTakeBackupDraft(data) : {draft: null, notice: ''};
    const changeSummary = draft ? opsRuleChanges(activeRules || data.rules, draft) : '';
    const sameRules = draft && opsSameConfig(activeRules || data.rules, draft);
    const otherChanges = changeSummary === '추가: 없음 · 수정: 없음 · 삭제: 없음 · 기준값·변수·구간 설정: 동일';
    $('#page').innerHTML = '<div class="analysis-notice"><strong>규칙 설정</strong><span>관리자는 조건을 수정하고 바로 적용할 수 있습니다. 저장만으로 과거 로그 분석이나 실시간 감시는 시작되지 않습니다.</span></div>'
      + (draft ? `<div id="ops-loaded-backup" class="backup-loaded" role="status"><strong>백업 불러옴 · ${safe(sourceName)}</strong><p>현재 적용본과 비교한 ${sameRules ? '변경 없음' : `변경 사항: ${otherChanges ? '기타 설정이 다릅니다' : safe(changeSummary)}`}</p><span>아직 적용되지 않았습니다. 내용을 확인한 뒤 ‘규칙 적용’을 누르고 경고를 확인해야 적용됩니다.</span></div>` : '')
      + (user.role === 'admin' ? `<p class="backup-shortcut"><a href="/analyzers/backups">규칙 백업 관리 · 파일 불러오기</a></p>` : '')
      + (notice ? `<p class="form-error" role="status">${safe(notice)}</p>` : '')
      + (user.role === 'viewer' ? card('현재 규칙', opsRuleList(data.rules, false)) : opsReplayForm(user, draft ? {...data, rules: draft} : data, user.role === 'admin'))
      + `<div id="ops-rule-history">${opsRuleHistory(data.rule_history)}</div>`
      + '<details class="analyzer-connections"><summary>추가 분석기 연결 상태</summary>' + data.analyzers.filter((item) => item.name !== 'baseline-rules').map((item) => `<p>${safe(item.name)} · ${safe(item.meaning)}</p>`).join('') + '</details>';
    opsBindReplay(data, user.role === 'admin', draft, activeRules);
  } else {
    $('#page-title').textContent = '능동 검사';
    $('#page').innerHTML = card('허용 범위 확인과 검사 승인', opsScanForm(user)) + card('읽기 검사 결과와 근거', '<p class="hint">정상·보류·BOLA는 두 계정 응답과 별도 접근 정책에 따른 판정입니다. 분석 알림이 검사를 자동 실행하지 않습니다. 최근 50개 실행을 표시합니다.</p>' + opsResults(data.scans, 'scan', user));
    opsBindScan();
  }
  if (path !== '/traffic') opsBindStates();
}
