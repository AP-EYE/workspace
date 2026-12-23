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
const opsStatus = { ok: '평가 완료', insufficient_data: '자료 부족', disabled: '알림 기준 없음, 관측 전용', completed: '검사 완료', failed: '검사 실패', running: '검사 중', queued: '준비 대기', stopping: '종료 확인 중', cancelled: '취소됨', timed_out: '기한 초과', interrupted: '재시작으로 중단', termination_unconfirmed: '실제 종료 미확인' };
const opsAnalysisOrigin = { manual_replay: '수동 재생 검증', import_window: '수집 반영 시 평가', auto_window: '자동 수집 평가', log_replay: '로그 재분석' };
opsStatus.cancelled = '검사 중단';
opsStatus.starting = '실행 요청 중';
let opsScanList = null;

function opsMountScanList(user, initialRows) {
  const container = $('#ops-scan-results');
  const notice = $('#ops-scan-list-status');
  let rows = initialRows, signature = '', request = 0;
  const pending = new Map();
  const current = () => container.isConnected && $('#ops-scan-results') === container;
  function draw() {
    if (!current()) return;
    const recorded = new Set(rows.map(row => row.payload.plan_id));
    const combined = [...pending.values()].filter(row => !recorded.has(row.payload.plan_id)).concat(rows);
    const next = JSON.stringify(combined);
    if (signature === next) return;
    signature = next;
    const expanded = new Map([...container.querySelectorAll('[data-scan-row]')].map(row =>
      [row.dataset.scanRow, [...row.querySelectorAll('details')].map(detail => detail.open)]));
    container.innerHTML = combined.length ? combined.map(row => `<div data-scan-row="${safe(row.id)}" data-scan-state="${safe(row.payload.status)}">${opsResults([row], 'scan', user)}</div>`).join('') : `<div class="empty"><strong>아직 검사한 결과가 없습니다</strong><p>${user.role === 'admin' ? '후보를 선택하고 검사를 승인하면 진행 상태와 결과가 여기에 표시됩니다.' : '관리자가 검사를 시작하면 결과가 여기에 표시됩니다.'}</p>${user.role === 'admin' ? '<button type="button" id="empty-scan-start">검사 후보 찾기</button>' : '<a href="/inventory">API 목록 보기</a>'}</div>`;
    container.querySelector('#empty-scan-start')?.addEventListener('click', () => { $('#candidate-form').scrollIntoView({block:'start'}); $('#candidate-discover').focus(); });
    container.querySelectorAll('[data-scan-row]').forEach(row => {
      const state = expanded.get(row.dataset.scanRow);
      if (state) row.querySelectorAll('details').forEach((detail, index) => { detail.open = !!state[index]; });
      if (row.dataset.scanRow.startsWith('pending-')) row.querySelectorAll('[data-result-state]').forEach(select => { select.disabled = true; });
    });
    opsBindStates(container); opsBindScanActions(user);
  }
  async function refresh() {
    if (!current()) return;
    const sequence = ++request;
    try {
      const result = await api('/api/scans');
      if (!current() || sequence !== request) return;
      rows = result.scans; draw();
      notice.textContent = '자동 갱신 중';
    } catch (error) {
      if (current() && sequence === request) notice.textContent = `갱신 지연: ${error.message}`;
    }
  }
  async function poll() {
    if (!current()) return;
    if (!document.hidden) await refresh();
    if (current()) setTimeout(poll, 1500);
  }
  opsScanList = {
    begin(planId) {
      pending.set(planId, {id:`pending-${planId}`, username:user.username, at:new Date().toISOString(),
        payload:{plan_id:planId, status:'starting', target:'승인한 읽기 검사', state:'open', result:null}});
      draw();
    },
    async follow(planId, accepted) {
      pending.delete(planId);
      rows = [{id:accepted.id, username:user.username, at:new Date().toISOString(),
        payload:{...accepted, plan_id:planId, state:'open', result:null}}, ...rows.filter(row => row.id !== accepted.id)];
      draw();
      const deadline = Date.now() + 90_000;
      while (current() && Date.now() < deadline) {
        await refresh();
        const record = rows.find(row => row.id === accepted.id);
        if (record && ['completed', 'failed', 'cancelled'].includes(record.payload.status)) return {id:record.id, ...record.payload};
        await new Promise(resolve => setTimeout(resolve, 750));
      }
      throw new Error('실행 상태 확인을 계속하려면 아래 목록을 확인하세요. 결과가 확정될 때 자동 갱신됩니다.');
    },
    async finish(planId) {
      await refresh();
      pending.delete(planId); draw();
    }
  };
  draw(); setTimeout(poll, 1500);
}

function trafficChartPanel() {
  return `<div class="traffic-chart-tools"><div class="chart-range" role="group" aria-label="트래픽 표시 범위"><button type="button" data-chart-range="0" aria-pressed="true">전체</button><button type="button" data-chart-range="60" aria-pressed="false">1h</button><button type="button" data-chart-range="360" aria-pressed="false">6h</button><button type="button" data-chart-range="1440" aria-pressed="false">24h</button></div><select id="chart-source" aria-label="데이터 출처"><option value="auto">로컬 로그 우선</option><option value="local">로컬 게이트웨이</option><option value="imported">반영한 로그</option></select><label for="chart-status-breakdown" class="chart-status-toggle"><input id="chart-status-breakdown" type="checkbox">응답 상태별 보기</label><span id="chart-summary" role="status">로그를 읽고 있습니다</span></div><div id="traffic-charts"></div>`;
}

function drawTrafficChart(data) {
  if (!data.available) {
    $('#chart-summary').textContent = data.reason;
    $('#traffic-charts').innerHTML = window.opsTestMode ? '<div class="empty"><strong>시험 요청 자료 없음</strong><p>Memos 게이트웨이를 통해 요청하면 표시됩니다.</p></div>' : '<div class="empty"><strong>실제 트래픽 미연결</strong><p>실제 API의 로그를 연결하면 표시됩니다. 데모, 테스트 데이터는 표시하지 않습니다.</p></div>';
    return;
  }
  const breakdown = Boolean($('#chart-status-breakdown')?.checked);
  const max = Math.max(...data.timeline.map((row) => row.requests || 0), 1);
  const ceiling = Math.max(4, Math.ceil(max / 4) * 4);
  const containerWidth = $('#traffic-charts').clientWidth;
  const plotWidth = window.matchMedia('(max-width: 850px)').matches ? containerWidth : containerWidth - 384;
  const height = 174, left = 40, top = 14;
  const width = Math.max(220, Math.floor(plotWidth) - left - 16);
  const svgWidth = width + left + 16;
  const count = Math.max(1, data.timeline.length);
  const column = width / count;
  const y = (value) => top + height - value / ceiling * height;
  const lines = [0, 1, 2, 3, 4].map((index) => {
    const value = ceiling * index / 4;
    return `<line x1="${left}" x2="${left + width}" y1="${y(value)}" y2="${y(value)}" class="chart-grid"/><text x="${left - 8}" y="${y(value) + 4}" text-anchor="end">${value}</text>`;
  }).join('');
  const bars = breakdown ? data.timeline.map((row, index) => {
    if (row.requests === null) return '';
    const good = row.requests - row.client_errors - row.server_errors;
    const x = left + column * index + column * .15;
    const title = `${kst(row.start)}, 요청 ${row.requests}건, 4xx ${row.client_errors}건, 5xx ${row.server_errors}건`;
    return `<g><title>${safe(title)}</title>${[[good, 0, 'chart-http-other'], [row.client_errors, good, 'chart-http-client'], [row.server_errors, good + row.client_errors, 'chart-http-server']].map(([value, base, className]) => `<rect x="${x}" y="${y(base + value)}" width="${Math.max(1, column * .7)}" height="${value / ceiling * height}" class="${className}"/>`).join('')}</g>`;
  }).join('') : '';
  let path = '', gapPath = '', connected = false, lastPoint = null;
  const points = breakdown ? '' : data.timeline.map((row, index) => {
    if (!Number.isFinite(row.requests)) { connected = false; return ''; }
    const px = left + column * (index + .5), py = y(row.requests);
    if (!connected && lastPoint) gapPath += `M${lastPoint[0]},${lastPoint[1]} L${px.toFixed(2)},${py.toFixed(2)} `;
    path += `${connected ? 'L' : 'M'}${px.toFixed(2)},${py.toFixed(2)} `;
    connected = true;
    lastPoint = [px.toFixed(2), py.toFixed(2)];
    return `<circle cx="${px}" cy="${py}" r="2.5" class="chart-request-point"><title>${safe(kst(row.start))}, 전체 요청 ${row.requests}건</title></circle>`;
  }).join('');
  const requestLine = breakdown ? '' : `${gapPath ? `<path d="${gapPath.trim()}" class="chart-request-gap"><title>관측점 사이의 연결선입니다. 기록이 없는 중간 구간의 요청량을 뜻하지 않습니다.</title></path>` : ''}<path d="${path.trim()}" class="chart-request-line"/>${points}`;
  const indices = data.timeline.length ? [...new Set([0, Math.floor((count - 1) / 2), count - 1])] : [];
  const ticks = indices.map((index) => `<text x="${left + column * (index + .5)}" y="212" text-anchor="${index === 0 ? 'start' : index === count - 1 ? 'end' : 'middle'}">${safe(kst(data.timeline[index].start).slice(11, 16))}</text>`).join('');
  const topCount = data.apis[0]?.requests || 1;
  const ranking = data.apis.map((row) => `<li><div><code>${safe(row.api_id)}</code><strong>${row.requests}건</strong></div><div class="rank-track"><span style="width:${row.requests / topCount * 100}%"></span></div></li>`).join('');
  const legend = breakdown
    ? '<span class="legend-http-other">1xx~3xx 응답</span><span class="legend-http-client">요청 거절 또는 요청 오류 (4xx)</span><span class="legend-http-server">서버 오류 (5xx)</span>'
    : `<span class="legend-total">전체 요청량</span>${gapPath ? '<span class="legend-gap">기록 없는 구간 연결</span>' : ''}`;
  $('#traffic-charts').innerHTML = `${[data.truncated && '로그 일부만 읽음', data.failed && `해석 실패 ${data.failed}줄 제외`, data.stale && '명세 변경 전 분류, 로그 재반영 필요'].filter(Boolean).map((text) => `<p class="chart-period">${safe(text)}</p>`).join('')}<div class="traffic-chart-layout"><section><h3>${breakdown ? '응답 상태별 요청량' : '시간별 요청량'} <small>${data.interval_seconds / 60}분 단위</small></h3><div class="chart-scroll"><svg viewBox="0 0 ${svgWidth} 238" role="img" aria-label="시간별 API 요청 ${data.total}건. 상세 수치는 아래 표에서 확인할 수 있습니다">${lines}${bars}${requestLine}${ticks}</svg></div><p class="chart-legend">${legend}</p></section><section><h3>API별 상위 10개</h3><ol class="api-ranking">${ranking}</ol></section></div><details class="chart-data"><summary>구간별 수치 보기</summary><div class="table-wrap" role="region" aria-label="구간별 요청량 표" tabindex="0"><table><caption class="sr-only">시간 구간별 전체 요청과 HTTP 응답 상태</caption><thead><tr><th scope="col">구간 시작</th><th scope="col">요청</th><th scope="col">요청 거절 또는 요청 오류 (4xx)</th><th scope="col">서버 오류 (5xx)</th></tr></thead><tbody>${data.timeline.map((row) => `<tr><td>${safe(kst(row.start))}</td><td>${row.requests ?? '관측 자료 없음'}</td><td>${row.client_errors ?? '-'}</td><td>${row.server_errors ?? '-'}</td></tr>`).join('')}</tbody></table></div></details>`;
}

function bindTrafficChart() {
  let request = 0;
  let minutes = '0';
  let chartData = null;
  let loading = false;
  let resizeTimer;
  const summary = $('#chart-summary');
  const charts = $('#traffic-charts');
  const format = new Intl.NumberFormat('ko-KR');

  function showTotal(total, previous) {
    const exact = `${format.format(total)}건`;
    if (opsMotionQuery.matches || !Number.isFinite(previous) || total === previous) {
      if (summary.textContent !== `전체 요청 ${exact}`) summary.textContent = `전체 요청 ${exact}`;
      return;
    }
    summary.innerHTML = `<span class="sr-only">전체 요청 ${safe(exact)}</span><span aria-hidden="true">전체 요청 <span class="ops-chart-number"><span>${safe(format.format(previous))}건</span><span>${safe(exact)}</span></span></span>`;
    const [oldValue, newValue] = summary.querySelector('.ops-chart-number').children;
    oldValue.animate([{transform:'translateY(0)', opacity:1}, {transform:'translateY(-100%)', opacity:0}],
      {duration:150, easing:opsMotionEase}).finished.then(() => oldValue.remove(), () => oldValue.remove());
    newValue.animate([{transform:'translateY(100%)', opacity:0}, {transform:'translateY(0)', opacity:1}],
      {duration:150, easing:opsMotionEase});
  }

  async function refresh(interaction = false, roll = false) {
    if (!$('#chart-source') || (!interaction && loading)) return;
    const current = ++request;
    loading = true;
    if (interaction) { summary.textContent = '요청량 불러오는 중'; charts.setAttribute('aria-busy', 'true'); }
    try {
      const data = await api(`/api/traffic/chart?minutes=${minutes}&source=${$('#chart-source').value}`);
      if (current !== request) return;
      const previous = roll && chartData?.available ? chartData.total : undefined;
      chartData = data;
      drawTrafficChart(data);
      if (data.available) showTotal(data.total, previous);
    } catch (error) {
      if (current === request) summary.textContent = `그래프를 불러오지 못했습니다: ${error.message}`;
    } finally {
      if (current === request) { loading = false; charts.removeAttribute('aria-busy'); }
    }
  }
  document.querySelectorAll('[data-chart-range]').forEach((button) => button.addEventListener('click', event => {
    if (minutes === button.dataset.chartRange) return;
    minutes = button.dataset.chartRange;
    document.querySelectorAll('[data-chart-range]').forEach((item) => item.setAttribute('aria-pressed', String(item === button)));
    refresh(true, event.detail > 0);
  }));
  $('#chart-source')?.addEventListener('change', () => refresh(true));
  $('#chart-status-breakdown')?.addEventListener('change', () => { if (chartData) drawTrafficChart(chartData); });
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (chartData) drawTrafficChart(chartData); }, 150);
  });
  refresh();
  setInterval(() => { if (!document.hidden) { refresh(); } }, 15000);
}

// ML 참고 신호 전용 헬퍼: 규칙용 숫자 헬퍼와 분리한다. 표시용 반올림만 하며 원본 값은 바꾸지 않는다.
const opsMlSuperscript = {'-': '⁻', '0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹'};
const opsMlStates = {
  anomalous: {label: 'ML 이상 신호', color: 'red'},
  clear: {label: 'ML 이상 신호 없음', color: 'teal'},
  not_run: {label: 'ML 미실행', color: 'gray'},
  insufficient_data: {label: 'ML 자료 부족', color: 'gray'},
  error: {label: 'ML 분석 오류', color: 'gray'},
  unavailable: {label: 'ML 사용 불가', color: 'gray'},
  unknown: {label: 'ML 상태 확인 필요', color: 'gray'},
  missing: {label: 'ML 기록 없음', color: 'gray'},
};
const opsMlPlaceholderApi = 'ops-default-window-screening';
function opsMlParts(value) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return null;
  if (value === 0) return {text: '0', label: '0'};
  const abs = Math.abs(value);
  if (abs < 0.0001 || abs >= 1000000) {
    const [mantissa, exponent] = value.toExponential(3).split('e');
    const m = String(Number(mantissa)); const e = Number(exponent);
    return {text: `${m} × 10${[...String(e)].map((char) => opsMlSuperscript[char]).join('')}`,
      label: `${m} 곱하기 10의 ${e}승`, scientific: true};
  }
  const text = String(Number(value.toPrecision(4)));
  return {text, label: text};
}
function opsMlNumber(value) { return opsMlParts(value)?.text ?? '값 없음'; }
function opsMlNumberHtml(value) {
  const parts = opsMlParts(value);
  if (!parts) return '값 없음';
  return parts.scientific ? `<span aria-hidden="true">${safe(parts.text)}</span><span class="ml-sr-only">${safe(parts.label)}</span>` : safe(parts.text);
}
function opsMlState(ml) {
  let key = 'missing';
  if (ml && typeof ml === 'object' && !Array.isArray(ml)) {
    if (ml.status === 'ok') key = ml.anomalous === true ? 'anomalous' : ml.anomalous === false ? 'clear' : 'unknown';
    else key = ['insufficient_data', 'error', 'unavailable', 'not_run'].includes(ml.status) ? ml.status : 'unknown';
  }
  return {key, ...opsMlStates[key]};
}
function opsMlUploaded(ml) {
  return ml?.detail?.model_source === 'uploaded' || ml?.model_source === 'uploaded';
}
function opsMlModelLabel(ml) {
  return String(ml?.detail?.model_name ?? ml?.model_name ?? ml?.detail?.model_id ?? ml?.model_id ?? '이름 없음');
}
const opsMlNotRunNotes = {
  rule_hit: '규칙에서 이미 의심으로 잡혀 ML 점수는 계산하지 않았어요.',
  semif_owner_hit: 'SemIf 소유자 규칙에서 의심 신호가 나와 ML 점수는 계산하지 않았어요.',
  rule_not_clear: '1차 선별 규칙이 ML 실행 조건을 충족하지 않아 ML을 건너뛰었어요.',
  prefilter_drop: '사전 필터를 통과한 요청이 없어 ML을 건너뛰었어요.',
};
function opsMlNotRunNote(ml) {
  return Object.hasOwn(opsMlNotRunNotes, ml?.reason) ? opsMlNotRunNotes[ml.reason] : 'ML 점수는 계산하지 않았어요.';
}
// 요청 단위 ML: 구간의 모든 요청 수(coverage)와 제한된 요청별 행. 행에는 request_key·상태·점수만 보이고 경로·쿼리·본문·원본 요청 ID는 없다.
const opsMlRowLimit = 50;
const opsMlCount = (value) => (Number.isInteger(value) && value >= 0 ? value : null);
const opsMlContractIds = ['ap-eye.ml-request-features/2'];
const opsMlHeldReasons = {missing_feature: '필수 측정값 없음', invalid_feature: '값 형식 오류', api_mismatch: 'API 불일치'};
// /2 계약·소유자 확인 범위·점수 불가 사유·표시 제한: 숫자와 고정 어휘만 렌더링한다(식별자·원본 값 없음).
function opsMlContractNotes(ml) {
  const notes = [];
  const schema = ml?.detail?.feature_schema;
  if (schema !== undefined) notes.push(opsMlContractIds.includes(schema)
    ? `<span data-ml-schema>요청 단위 · ${safe(schema)} (특징 8개 + 결측 표시 8개 = 16차원)</span>`
    : '<span data-ml-schema>특징 계약 확인 불가 (요청 단위 /2 아님)</span>');
  const c = ml?.coverage;
  if (c && typeof c === 'object') {
    const known = opsMlCount(c.owner_known), other = opsMlCount(c.owner_other), unknown = opsMlCount(c.owner_unknown);
    if (known !== null && other !== null && unknown !== null)
      notes.push(`<span data-ml-owner-coverage>소유자 확인 ${known}건 · 타인 소유 ${other}건 · 소유자 미확인 ${unknown}건 (미확인은 타인 소유가 아니며 소유자 검증을 뜻하지도 않습니다)</span>`);
  }
  const reasons = Object.entries(ml?.held_reasons && typeof ml.held_reasons === 'object' ? ml.held_reasons : {})
    .filter(([name, count]) => Object.hasOwn(opsMlHeldReasons, name) && opsMlCount(count) !== null && count > 0);
  if (reasons.length) notes.push(`<span data-ml-held-reasons>점수 불가 사유: ${reasons.map(([name, count]) => `${opsMlHeldReasons[name]} ${count}건`).join(' · ')}</span>`);
  if (ml?.requests_truncated === true) notes.push(`<span data-ml-truncated>요청별 행은 최대 ${opsMlRowLimit}건만 저장·표시합니다 (건수는 전체 요청 기준)</span>`);
  return notes.length ? `<p class="ml-contract hint" data-ml-contract>${notes.join('<br>')}</p>` : '';
}
function opsMlCoverage(ml) {
  if (ml?.unit !== 'request' || !['ok', 'insufficient_data', 'error'].includes(ml.status)) return '';
  const total = opsMlCount(ml.request_count), scored = opsMlCount(ml.scored_count), hits = opsMlCount(ml.anomalous_count);
  if (total === null || scored === null) return '<p class="ml-coverage hint" data-ml-coverage>요청별 점수 범위가 기록되지 않았습니다.</p>';
  const unscorable = opsMlCount(ml.unscorable_count) ?? total - scored;
  return `<p class="ml-coverage hint" data-ml-coverage>구간 요청 ${total}건 중 점수 산출 ${scored}건 · 이상 신호 ${hits ?? 0}건 · 점수 산출 불가 ${unscorable}건${unscorable > 0 ? ' (측정되지 않은 값이 있어 신호 없음으로 보지 않습니다)' : ''}</p>${opsMlContractNotes(ml)}`;
}
const opsMlRowStatus = {ok: '점수 산출', insufficient_data: '측정값 부족', unavailable: '모델 사용 불가', error: '오류'};
function opsMlRequestRows(ml) {
  if (ml?.unit !== 'request' || !Array.isArray(ml.requests) || !ml.requests.length) return '';
  const shown = ml.requests.slice(0, opsMlRowLimit).filter((item) => item && typeof item === 'object' && typeof item.request_key === 'string');
  const rows = shown.map((item) => {
    const measured = item.status === 'ok';
    const verdict = measured ? (item.anomalous === true ? '이상 신호' : item.anomalous === false ? '신호 없음' : '확인 필요')
      : (opsMlRowStatus[item.status] || '확인 필요');
    const key = measured ? (item.anomalous === true ? 'anomalous' : item.anomalous === false ? 'clear' : 'unknown') : 'unscorable';
    return `<tr data-ml-request-state="${key}"><td><code>${safe(opsMlKeyLabel(item.request_key))}</code></td><td>${safe(verdict)}</td><td>${measured ? opsMlNumberHtml(item.score) : '값 없음'}</td></tr>`;
  }).join('');
  const hidden = Math.max(0, (opsMlCount(ml.request_count) ?? ml.requests.length) - shown.length);
  return `<table class="ml-requests" data-ml-requests><caption>요청별 ML 점수 (최대 ${opsMlRowLimit}건 · 이상 신호·점수 불가 우선)</caption><thead><tr><th>요청 키</th><th>상태</th><th>점수</th></tr></thead><tbody>${rows}</tbody></table>${hidden ? `<p class="hint">나머지 ${hidden}건은 표시하지 않았습니다.</p>` : ''}`;
}
function opsMlSummary(ml, describedBy) {
  const state = opsMlState(ml);
  const name = ml?.detail?.detector_name || ml?.analyzer;
  const measured = state.key === 'anomalous' || state.key === 'clear';
  const metrics = measured ? `<dl class="ml-metrics"><div><dt>점수</dt><dd>${opsMlNumberHtml(ml.score)}</dd></div><div><dt>임계값</dt><dd>${opsMlNumberHtml(ml.threshold)}</dd></div></dl>` : '';
  return `<section class="ml-signal" data-ml-result data-ml-state="${state.key}" aria-label="ML 참고 신호"${describedBy ? ' aria-describedby="ml-screening-notice"' : ''}><div class="ml-signal-header"><span class="ml-badge ${state.color}">${state.label}</span>${measured && name ? `<span class="ml-analyzer">${safe(name)}</span>` : ''}${metrics}<span class="ml-note">${state.key === 'not_run' ? opsMlNotRunNote(ml) : opsMlUploaded(ml) ? `업로드 모델 · ${safe(opsMlModelLabel(ml))} · 미검증` : ml?.unit === 'request' ? '요청 단위 모델 · 미검증' : '합성 모델 · 미검증'}</span></div>${opsMlCoverage(ml)}</section>`;
}
// 규칙→ML 순차 경로: 규칙을 먼저 보고, 규칙 이상이면 ML 없이 2차 분석, 규칙 정상일 때만 ML을 본 서버 저장 경로. 규칙 카드, ML 배지와 별개이며,
// "신호 없음"은 선별에서 이상 신호가 없었다는 뜻일 뿐 안전이나 인가 준수를 입증하지 않는다.
const opsRoutingNotice = '이 경로는 인가 위반 여부를 판정하지 않습니다.';
const opsRoutingNotes = {
  rule_hit: '규칙에서 의심 신호가 나와 2차 분석 대상으로 넘겼어요. ML 점수는 계산하지 않았어요.',
  semif_owner_hit: 'SemIf 소유자 규칙에서 의심 신호가 나와 2차 분석 대상으로 넘겼어요. ML 점수는 계산하지 않았어요.',
  ml_hit: '규칙은 이상 없음, ML 이상 신호가 있어 2차 분석 대상입니다.',
  rule_unusable: '규칙 결과를 사용할 수 없어 ML을 실행하지 않고 판단을 보류합니다.',
  ml_unusable: '규칙은 이상 없었으나 ML 결과를 사용할 수 없어 판단을 보류합니다.',
  both_clear: '규칙과 ML 선별 결과 모두 이상 신호가 없어 2차 분석을 생략합니다.',
};
const opsRoutingUnverified = '구간 전체가 수집됐는지 확인되지 않았습니다.';
// #234: with the SemIf first stage the card title shows the SemIf result, while the route is decided from the
// rule and ML results only (#238/#239). Say so, so a SemIf suspect next to a held route does not look contradictory.
const opsRoutingSemifNote = '제목의 판정은 1차 선별(SemIf) 결과이고, 2차 분석 경로는 규칙과 ML 결과로 정합니다.';
const opsRoutingSemifOwnerNote = 'SemIf 소유자 규칙 신호를 2차 분석 대상으로 전달합니다. 이 신호만으로 권한 위반이 확정되지는 않습니다.';
function opsRoutingView(routing, selector, ownerConfirmed) {
  if (!routing || typeof routing !== 'object' || Array.isArray(routing)) return {key: 'unknown', label: '경로 기록 없음', color: 'gray', note: ''};
  const {state, reason, rule_state: ruleState, ml_state: mlState, screen} = routing;
  const ruleCanDefer = ['clear', 'insufficient', 'error', 'unavailable', 'disabled', 'absent', 'invalid'].includes(ruleState);
  const passed = screen?.prefilter_passed, kept = screen?.jev_kept;
  if (routing.version === 'ap-eye.first-stage-routing/3' && ruleCanDefer
      && Number.isInteger(passed) && Number.isInteger(kept) && passed >= 0 && kept >= 0 && kept <= passed) {
    if (state === 'no_signal' && reason === 'prefilter_drop' && screen.state === 'dropped' && passed === 0 && mlState === 'not_run')
      return {key: state, label: '2차 분석 생략', color: 'gray', requestScreened: true, note: '사전 필터를 통과한 요청이 없습니다.'};
    const canUseRequestScreen = passed > 0 && (ruleState === 'clear'
      ? ['hit', 'insufficient', 'error', 'unavailable', 'disabled', 'absent', 'invalid', 'not_run'].includes(mlState)
      : mlState === 'not_run');
    if (canUseRequestScreen && state === 'suspect' && reason === 'jev_kept' && screen.state === 'kept' && kept > 0)
      return {key: state, label: '2차 분석 대상', color: 'red', requestScreened: true, note: '요청 선별을 거쳐 2차 분석 대상이 남았습니다.'};
    if (canUseRequestScreen && state === 'no_signal' && reason === 'jev_normal' && screen.state === 'normal' && kept === 0)
      return {key: state, label: '2차 분석 생략', color: 'gray', requestScreened: true, note: '요청 선별을 거쳐 2차 분석 대상이 남지 않았습니다.'};
  }
  if (state === 'suspect' && ((reason === 'semif_owner_hit' && selector === 'semif' && ownerConfirmed === true && routing.semif_owner_hit === true
      && ruleState === 'clear' && mlState === 'not_run')
      || (reason === 'rule_hit' && ruleState === 'hit' && mlState === 'not_run')
      || (reason === 'ml_hit' && ruleState === 'clear' && mlState === 'hit')))
    return {key: state, label: '2차 분석 대상', color: 'red', note: opsRoutingNotes[reason]};
  // 신호 없음은 규칙, ML 두 결과가 모두 유효한 이상 없음일 때만 표시한다. 구간 완전성은 별도 사실로 덧붙인다.
  if (state === 'no_signal' && ruleState === 'clear' && mlState === 'clear' && reason === 'both_clear')
    return {key: state, label: '신호 없음', color: 'teal',
            note: opsRoutingNotes.both_clear + (routing.window_verified === true ? '' : ' ' + opsRoutingUnverified)};
  if (state === 'insufficient' && ((reason === 'rule_unusable' && mlState === 'not_run' && !['hit', 'clear'].includes(ruleState))
      || (reason === 'ml_unusable' && ruleState === 'clear' && !['hit', 'clear'].includes(mlState))))
    return {key: state, label: '판단 보류', color: 'gray', note: opsRoutingNotes[reason]};
  return {key: 'unknown', label: '경로 상태 확인 필요', color: 'gray', note: ''};
}
function opsRoutingSummary(routing, selector, ownerConfirmed) {
  const view = opsRoutingView(routing, selector, ownerConfirmed);
  // The owner-handoff note is only accurate when the route actually resolved to semif_owner_hit (view suspect);
  // a rule_hit (rule priority) or a forged/unknown route does not carry the SemIf owner observation to the 2nd stage.
  const ownerRoute = view.key === 'suspect' && routing?.reason === 'semif_owner_hit' && ownerConfirmed === true;
  return `<section class="routing-signal" data-routing-state="${view.key}" aria-label="2차 분석 경로"><span class="routing-badge ${view.color}">${view.label}</span>${view.note ? `<span class="routing-note">${safe(view.note)}</span>` : ''}${selector === 'semif' && !view.requestScreened ? `<span class="routing-note" data-routing-semif>${ownerRoute ? opsRoutingSemifOwnerNote : opsRoutingSemifNote}</span>` : ''}<span class="routing-note">${opsRoutingNotice}</span></section>`;
}
function opsMlRaw(value) {
  if (value === undefined || value === null) return '기록 없음';
  return safe(typeof value === 'string' ? value : JSON.stringify(value));
}
function opsMlKeyLabel(key) {
  const at = key.lastIndexOf('#');
  const base = at > 0 ? key.slice(0, at) : key;
  const suffix = at > 0 ? key.slice(at) : '';
  return (base.length > 16 ? `${base.slice(0, 12)}…${base.slice(-4)}` : base) + suffix;
}

function opsMlEvidence(ml, actualApiId, mlMode) {
  const title = '<strong>ML 참고 신호 근거</strong>';
  if (!ml || typeof ml !== 'object' || Array.isArray(ml))
    return `<section class="ml-evidence">${title}<p class="hint">ML 결과가 기록되지 않았습니다.</p></section>`;
  if (ml.status === 'not_run')
    return `<section class="ml-evidence">${title}<p class="hint">${safe(opsMlNotRunNote(ml))} ML이 정상으로 본 것은 아니에요.</p></section>`;
  const detail = ml.detail && typeof ml.detail === 'object' && !Array.isArray(ml.detail) ? ml.detail : {};
  const state = opsMlState(ml);
  const validated = detail.threshold_validated === false ? '미검증' : detail.threshold_validated === true
    ? '검증 표시됨 (전체 모델 성능 검증을 뜻하지 않음)' : '기록 없음';
  const modelApi = ml.api_id === opsMlPlaceholderApi ? `${safe(ml.api_id)}, 모델용 대체 식별자, 실제 API 아님` : opsMlRaw(ml.api_id);
  const modeLabel = mlMode === 'request' ? '요청 단위 모드 (활성 /2 모델만 사용)'
    : mlMode === 'window' ? '구간 호환 모드 (기존 구간 경로, 요청 단위 모델 아님)' : '기록 없음';
  const entries = [
    ['ML 모드', modeLabel],
    ['상태', `${safe(state.label)} (${opsMlRaw(ml.status)})`],
    ['점수', opsMlNumberHtml(ml.score)],
    ['임계값', opsMlNumberHtml(ml.threshold)],
    ['anomalous 원값', opsMlRaw(ml.anomalous)],
    ['탐지기', opsMlRaw(detail.detector_name)],
    [detail.trained_unit === 'request' ? '학습 요청 표본 수' : '학습 구간 수', opsMlRaw(detail.trained_windows)],
    ['임계값 출처', opsMlRaw(detail.threshold_source)],
    ['임계값 검증', validated],
    ['분석기', opsMlRaw(ml.analyzer)],
    ['버전', opsMlRaw(ml.version)],
    ['분석 대상 API', actualApiId ? safe(actualApiId) : '기록 없음'],
    ['모델 api_id', modelApi],
    ['오류', opsMlRaw(ml.error)],
    ['기록된 caveat', opsMlRaw(detail.caveat)],
  ];
  if (opsMlUploaded(ml)) entries.push(['모델 출처', '관리자가 올린 모델 (학습 데이터 출처는 보증하지 않음)'],
    ['모델 이름', opsMlRaw(detail.model_name ?? ml.model_name)], ['모델 ID', opsMlRaw(detail.model_id ?? ml.model_id)],
    ['번들 SHA-256', opsMlRaw(detail.bundle_sha256 ?? ml.bundle_sha256)]);
  return `<section class="ml-evidence">${title}<dl>${entries.map(([name, value]) => `<div><dt>${name}</dt><dd>${value}</dd></div>`).join('')}</dl>${opsMlCoverage(ml)}${opsMlRequestRows(ml)}<details class="ml-raw"><summary>ML 원본 값</summary>${opsJson(ml.unit === 'request' ? {...ml, requests: undefined} : ml)}</details></section>`;
}
function opsEvidenceValue(metric, value) {
  if (value === null || !Number.isFinite(value)) return '값 없음';
  if (metric === 'distinct_ratio' || metric === 'error_ratio' || (Object.hasOwn(opsScreeningNames, metric) && /_ratio$/.test(metric)))
    return `${Number((value * 100).toFixed(1))}%`;
  const unit = metric === 'distinct_ids' || metric === 'fixed_distinct_status_count' ? '개'
    : metric === 'requests' || /^fixed_(status_\d+|status_5xx|missing_object_id)_count$/.test(metric) ? '건'
    : ['median_gap_seconds', 'min_gap_seconds', 'fixed_request_span_seconds'].includes(metric) ? '초' : '';
  return `${value}${unit}`;
}
function opsHoldReason(result) {
  if (result?.status === 'insufficient_baseline') {
    const counts = /^needs (\d+) earlier non-empty windows of this actor and API, found (\d+)$/.exec(result.reason || '');
    if (counts) return `같은 요청자와 API의 이전 요청 구간이 ${counts[1]}개 필요하지만 ${counts[2]}개만 확인됐습니다.`;
    return '비교할 이전 요청 구간이 부족하거나 기준 자료를 사용할 수 없습니다.';
  }
  if (result?.status === 'insufficient_data') return '요청 자료가 부족해 이 구간을 평가할 수 없습니다.';
  return '';
}

function opsBaselineProgress(result) {
  if (result?.status !== 'insufficient_baseline') return null;
  const match = /^needs (\d+) earlier non-empty windows of this actor and API, found (\d+)$/.exec(result.reason || '');
  return match ? {required: Number(match[1]), found: Number(match[2])} : null;
}

function opsAnalysisResults(rows, user, ruleHistory, explanations, stage2, allRows = rows) {
  // Keep an ML anomaly visible as its own card even if SemIf needs more history.
  const preparing = rows.filter((row) => opsBaselineProgress(row.payload.result) && opsMlState(row.payload.ml_result).key !== 'anomalous');
  const other = rows.filter((row) => !opsBaselineProgress(row.payload.result) || opsMlState(row.payload.ml_result).key === 'anomalous');
  let group = '';
  if (preparing.length) {
    const latest = new Map();
    for (const row of allRows) {
      const key = JSON.stringify([row.payload.api_id, row.payload.actor]);
      const previous = latest.get(key);
      if (!previous || String(row.payload.start || row.at) > String(previous.payload.start || previous.at)) latest.set(key, row);
    }
    const selected = new Set(preparing.map((row) => JSON.stringify([row.payload.api_id, row.payload.actor])));
    const current = [...latest.entries()].filter(([key, row]) => selected.has(key) && opsBaselineProgress(row.payload.result)).map(([, row]) => row);
    const progresses = current.map((row) => opsBaselineProgress(row.payload.result));
    const required = progresses[0]?.required ?? '';
    const found = Math.max(0, ...progresses.map((progress) => Number(progress.found || 0)));
    const entries = current.map((row, index) => {
      const progress = progresses[index];
      const actor = row.payload.actor ? String(row.payload.actor).slice(0, 8) : '미확인';
      return `<tr><td><code>${safe(row.payload.api_id || row.payload.result?.api_id || 'API 미확인')}</code></td><td>${safe(actor)}</td><td>${safe(progress.found)} / ${safe(progress.required)} 구간</td></tr>`;
    }).join('');
    const summary = current.length
      ? `${current.length}개 대상, 가장 많이 쌓인 기록 ${found}/${safe(required)} 구간. SemIf는 같은 요청자와 API의 이전 구간이 ${safe(required)}개 쌓여야 판단해요. 정상 판정이 아니에요.`
      : '이전 평가에서 기준 기록이 부족했던 이력입니다.';
    const table = current.length ? `<details class="analysis-preparing-targets"><summary>대상 목록 보기</summary><table class="analysis-preparing-table"><thead><tr><th>API</th><th>요청자</th><th>기록</th></tr></thead><tbody>${entries}</tbody></table></details>` : '';
    group = `<section class="analysis-preparing" aria-label="기준 기록 부족 이력"><div class="analysis-preparing-head"><strong>${current.length ? '분석 준비 중' : '이전 기준 기록 부족'}</strong><p>${summary}</p></div>${table}<details class="analysis-preparing-history" data-preparing-history><summary>기준 기록 부족 평가 ${preparing.length}건 보기</summary><div class="analysis-history-grid">${opsResults(preparing, 'analysis', user, ruleHistory, explanations, {mlNotice:true}, stage2)}</div></details></section>`;
  }
  // Results that need attention come first; the waiting-for-history note sits below them.
  return (other.length ? opsResults(other, 'analysis', user, ruleHistory, explanations, {mlNotice:true}, stage2) : '') + group;
}

const opsEvidenceMetricName = (metric) => opsMetricNames[metric] || opsShippedEventNames[metric] || metric;
function opsAnalysisEvidence(result, ruleInfo = {}, investigation = false) {
  const observed = Object.entries(result?.observed_variables || {}).map(([name, entry]) =>
    `<div class="variable-row evidence-row"><div class="evidence-name"><strong>${safe(name)}</strong></div><span>최근 ${safe(Number(entry.window_seconds) / 60)}분, ${entry.value === null ? '자료 부족' : '관측값 ' + safe(entry.value)}</span></div>`).join('');
  const signals = result?.signals || {};
  const ids = [...new Set([...Object.keys(ruleInfo).filter((id) => ruleInfo[id]?.enabled),
    ...Object.keys(signals).filter((id) => ruleInfo[id]?.enabled !== false)])];
  if (!ids.length) return observed || (opsHoldReason(result) ? '' : '<p class="hint">평가 당시 규칙 정보나 규칙별 판정이 기록되지 않았습니다.</p>');
  return observed + ids.map((id) => {
    const info = ruleInfo[id] || {};
    const name = info.name || info.description || (Object.hasOwn(ruleInfo, id) ? opsRuleNames[id] : null)
      || opsScreeningSignalName(id) || '이름 기록 없음';
    const signal = signals[id];
    const verdict = !signal || signal.matched === null ? '확인 필요' : signal.matched ? '조건 일치' : '조건 미일치';
    const measures = (values) => Object.entries(values || {}).map(([key, value]) =>
      `${opsMetricNames[key] || opsScreeningNames[key] || key} ${opsEvidenceValue(key, value)}`).join(', ');
    const comparisonsIn = (node) => {
      if (['and', 'or'].includes(node?.op) && Array.isArray(node.args))
        return node.args.flatMap(comparisonsIn);
      if (!['lt', 'lte', 'eq', 'gte', 'gt'].includes(node?.op) || !node.args?.[0]?.metric) return [];
      const target = node.args[1];
      if (!target || !Object.hasOwn(target, 'const')) return [];
      return [{metric: node.args[0].metric, op: node.op, value: target.const}];
    };
    const conditions = info.all || comparisonsIn(info.when);
    const uniqueMetrics = conditions?.length === new Set(conditions.map((condition) => condition.metric)).size;
    const pendingConditions = (conditions || []).map((condition) => {
      const metric = condition.metric;
      const observedValue = signal?.observed?.[metric];
      const observed = Number.isFinite(observedValue) ? opsEvidenceValue(metric, observedValue) : '관측값 없음';
      return `${opsEvidenceMetricName(metric)} ${observed}, 고정 기준 ${opsEvidenceValue(metric, condition.value)}`;
    }).join(', ');
    const comparisons = uniqueMetrics && conditions?.length && conditions.every((condition) =>
      Number.isFinite(signal?.observed?.[condition.metric]) && Number.isFinite(condition.value))
      ? conditions.map((condition) => {
        const metric = condition.metric;
        const observed = opsEvidenceValue(metric, signal.observed[metric]);
        return `${opsEvidenceMetricName(metric)} ${observed} ${opsComparisons[condition.op]} 고정 기준 ${opsEvidenceValue(metric, condition.value)}`;
      }).join(', ') : '';
    const detail = !signal ? ['규칙별 평가 자료가 부족합니다.', pendingConditions].filter(Boolean).join(', ')
      : comparisons || pendingConditions || [measures(signal.observed) && `관측 ${measures(signal.observed)}`,
        measures(signal.limits) && `기준 ${measures(signal.limits)}`]
        .filter(Boolean).join(', ') || '관측값이 없어 비교하지 못했습니다.';
    const tone = !signal || signal.matched === null ? 'unknown' : signal.matched ? 'matched' : 'unmatched';
    const badge = `<span class="evidence-verdict ${tone}">${verdict}</span>${info.alert === false ? '<span class="evidence-verdict unknown">관찰 전용</span>' : ''}`;
    // #234: first-stage (SemIf) signals have no rule conditions. Show the number that matters ("관측 3, 기준 1")
    // instead of a sentence repeating the row's name, and fold the score's full feature list away.
    // Only screening signals: a rule's name does not say which value it measured, so rule rows keep the value names.
    const screening = !Object.hasOwn(ruleInfo, id) && opsScreeningSignalName(id) !== null;
    let value = detail ? safe(detail) : '', features = '';
    const limits = Object.keys(signal?.limits || {}), seen = Object.keys(signal?.observed || {});
    const main = screening && signal ? (limits.length === 1 && seen.includes(limits[0]) ? limits[0]
      : seen.length === 1 ? seen[0] : null) : null;
    if (main) {
      value = `관측 <strong>${safe(opsEvidenceValue(main, signal.observed[main]))}</strong>`
        + (limits.includes(main) ? `, 기준 ${safe(opsEvidenceValue(main, signal.limits[main]))}` : '');
      const rest = seen.filter((key) => key !== main);
      if (rest.length) features = `<details class="evidence-features"><summary>관측한 피처 ${rest.length}개 보기</summary><dl>${rest.map((key) =>
        `<div><dt>${safe(opsScreeningNames[key] || opsMetricNames[key] || key)}</dt><dd>${safe(opsEvidenceValue(key, signal.observed[key]))}</dd></div>`).join('')}</dl></details>`;
    }
    if (investigation) {
      const measurements = conditions.length ? conditions : [...new Set([...seen, ...limits])]
        .map(metric => ({metric, value: signal?.limits?.[metric]}));
      const figures = measurements.map(({metric, op, value: threshold}) => {
        const observed = signal?.observed?.[metric];
        const criteria = Number.isFinite(threshold)
          ? [opsComparisons[op], opsEvidenceValue(metric, threshold)].filter(Boolean).join(' ') : '기록 없음';
        return `<div class="iv-rule-measurement">
          <h6>${safe(opsEvidenceMetricName(metric))}</h6>
          <dl><div><dt>관측값</dt><dd>${Number.isFinite(observed) ? safe(opsEvidenceValue(metric, observed)) : '기록 없음'}</dd></div>
          <div><dt>기준</dt><dd>${safe(criteria)}</dd></div></dl>
        </div>`;
      });
      const ruleStatus = tone === 'unknown' ? '평가 미확인' : verdict;
      return `<article class="iv-screening-rule">
        <header><h5>${safe(name)}</h5><div class="iv-rule-meta"><span${tone === 'matched' ? ' class="iv-rule-matched"' : ''}>${ruleStatus}</span>${info.alert === false ? '<span>관찰 전용</span>' : ''}<code>${safe(id)}</code></div></header>
        ${figures.length ? figures.join('') : `<p>${safe(detail)}</p>`}
      </article>`;
    }
    // Rule IDs stay visible (they match the rule editor, and an old result without rule info has only the ID);
    // screening signal IDs are developer detail, kept as a tooltip.
    // A rule name is its stored description and may be a long sentence (e.g. the shipped rules, #228): show a long one
    // in regular weight so it reads as a description, not a heading. Any rule gets the same treatment.
    const long = String(name).length > 40 ? ' class="evidence-long-name"' : '';
    const label = screening ? `<strong title="${safe(id)}">${safe(name)}</strong>`
      : `<strong${long}>${safe(name)}</strong><code>${safe(id)}</code>`;
    return `<div class="variable-row evidence-row"><div class="evidence-name">${label}</div><span>${badge}${value ? ' ' + value : ''}${features}</span></div>`;
  }).join('');
}
const opsExplainStatus = { ok: 'LLM 보조 설명', unavailable: '분석 불가', error: '분석 오류', skipped: '설명 생략' };

function opsExplain(id, saved, user, analysis) {
  const disabled = analysis?.status === 'disabled';
  const skipped = {
    skipped_disabled: '이 결과는 활성 규칙이 없을 때 만들어져 LLM이 설명할 규칙이 없습니다.',
    skipped_insufficient_data: '이 구간은 평가할 자료가 부족해 설명을 만들지 않았습니다.',
    skipped_insufficient_baseline: '비교할 기준 자료가 부족해 설명을 만들지 않았습니다.',
    skipped_no_alert: '이 결과에는 조건에 맞은 규칙이 없어 상세 설명을 생략했습니다.',
    skipped_no_signals: '설명에 사용할 규칙별 관측 근거가 없어 상세 설명을 생략했습니다.'
  };
  const message = disabled ? skipped.skipped_disabled : saved?.status === 'skipped' ? skipped[saved.error_code] : null;
  const button = user.role === 'viewer' || disabled ? '' : `<button type="button" data-explain="${safe(id)}">${saved ? '다시 분석' : 'LLM 상세 분석'}</button>`;
  const next = disabled ? `<div class="explain-next"><p>${user.role === 'admin' ? '규칙을 설정한 뒤 새 로그를 반영하세요. 이 과거 결과는 그대로 유지됩니다.' : '관리자에게 규칙 설정을 요청하세요. 설정 후 새 로그를 반영해야 새 결과를 볼 수 있습니다.'}</p><a href="/analyzers">트래픽 규칙 확인</a><a href="/inventory#inputs">명세, 로그 반영하기</a></div>` : '';
  const body = !saved ? '<p class="hint">아직 상세 분석을 요청하지 않았습니다.</p>'
    : saved.status === 'ok' ? `<p>${safe(saved.explanation)}</p>`
    : `<p class="hint">${safe(opsExplainStatus[saved.status] || saved.status)}, ${safe(message || saved.error_code)}</p>`;
  const meta = saved ? `<p class="hint">${safe(saved.model)} ${safe(saved.model_version)}, ${safe(kst(saved.created_at))}, LLM 보조 설명이며 BOLA 판정이 아닙니다</p>` : '';
  return `<section class="llm-explain" aria-label="LLM 상세 분석"><strong>LLM 상세 분석</strong> ${button}<span class="explain-status" role="status"></span>${disabled && !saved ? `<p class="hint">${safe(message)}</p>` : body}${next}${meta}</section>`;
}

function opsBindExplain(explanations, redraw) {
  document.querySelectorAll('[data-explain]').forEach((button) => button.addEventListener('click', async () => {
    const status = button.parentElement.querySelector('.explain-status');
    button.disabled = true; status.textContent = '분석 중… (최대 60초)';
    try { explanations[button.dataset.explain] = await opsPost(`/api/results/${encodeURIComponent(button.dataset.explain)}/explain`, {}); redraw(); }
    catch (error) { status.textContent = error.message; button.disabled = false; }
  }));
}

// Small decorative line icons; the adjacent text remains the accessible label.
function opsLineIcon(name) {
  const shapes = {
    analysis: '<path d="M4 19h16M6 15V9m6 6V5m6 10v-4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    evidence: '<path d="M9 3H5v18h14V3h-4M9 3v4h6V3M8 12h8M8 16h6"/>',
    model: '<rect x="5" y="5" width="14" height="14" rx="3"/><path d="M9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3M9 10h6v4H9z"/>',
  };
  return `<svg class="result-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${shapes[name] || ''}</svg>`;
}

const opsStage2States = {pending:'분석 대기', running:'분석 중', completed:'', failed:'분석 실패',
  interrupted:'분석 중단, 재시도 필요', superseded:'입력 변경, 이전 분석', skipped:'2차 분석 생략',
  held:'입력 부족, 2차 모델 호출 없음'};
const opsStage2State = (job) => job?.state === 'held' && job?.reason === 'decision_disagreement'
  ? '3회 판정 불일치, 결과 미확정' : opsStage2States[job?.state];
const opsStage2Decisions = {normal:'정상 의견', suspect:'의심 의견', insufficient:'추가 확인 필요'};

// One line on the card; the full judgment lives in the detail drawer.
function opsStage2Brief(job) {
  const body = job?.result?.status === 'ok' ? job.result.analysis : null;
  const text = body ? opsStage2Decisions[body.decision] || body.decision : job ? opsStage2State(job) || '결과 확인 필요' : '분석 미요청';
  const label = body && job?.result?.model === 'log-facts' ? '규칙 판정' : 'AI 의견';
  return `<p class="stage2-brief">${label}<strong>${safe(text)}</strong></p>`;
}

function opsStage2(id, job, user, analysis) {
  const disabled = analysis?.status === 'disabled' || job?.state === 'skipped';
  const busy = ['pending', 'running'].includes(job?.state);
  const button = user.role === 'viewer' || disabled ? ''
    : `<button type="button" data-stage2="${safe(id)}"${busy ? ' disabled' : ''}>${job ? '다시 분석' : '2차 분석 요청'}</button>`;
  const result = job?.result;
  const body = result?.status === 'ok' ? result.analysis : null;
  const byFacts = Boolean(body && result?.model === 'log-facts');
  const basisNames = {identity:'요청자 신원', object:'대상 객체 대응', authorization:'읽기 허용 여부', access:'실제 반환, 차단'};
  const basisStates = {confirmed:'확인됨', unknown:'미확인', conflicting:'근거 충돌', allowed:'허용', denied:'금지', returned:'내용 반환', blocked:'안전한 차단'};
  const confidence = body && Number.isFinite(body.confidence) && body.confidence >= 0 && body.confidence <= 1
    ? `${Number((body.confidence * 100).toFixed(1))}%` : '미확인';
  const errorNames = {model_unreachable:'로컬 모델에 연결할 수 없습니다', model_timeout:'모델 응답 시간이 초과됐습니다',
    config_invalid:'로컬 모델 설정을 확인하세요', model_error:'모델 서버 오류', response_truncated:'모델 응답이 잘렸습니다',
    invalid_first_stage_result:'1차 분석 결과의 상태를 해석할 수 없습니다', stage2_input_too_large:'2차 분석 입력이 32KB를 초과했습니다',
    invalid_input:'2차 분석 입력을 준비할 수 없습니다',
    signature_v2_requeue_required:'이전 버전에서 대기하던 작업이라 자동 실행을 중단했습니다.',
    session_unavailable:'ES에서 기준 요청을 찾지 못했습니다. 수집 상태를 확인한 뒤 다시 분석하세요',
    session_invalid:'세션 입력을 준비하지 못했습니다. 요청 ID와 수집 설정을 확인하세요',
    mcp_empty:'ES MCP 도구에서 기준 요청을 찾지 못했습니다. 수집 상태를 확인한 뒤 다시 분석하세요',
    mcp_unavailable:'ES MCP 도구 연결 또는 조회에 실패했습니다',
    mcp_not_called:'모델이 ES MCP 조회 도구를 호출하지 않았습니다',
    mcp_invalid_call:'허용 범위를 벗어난 ES MCP 호출을 차단했습니다',
    invalid_stage2_json:'모델이 올바른 JSON을 반환하지 않았습니다', invalid_stage2_analysis:'모델 판단이 근거, 형식 검증을 통과하지 못했습니다',
    unknown_stage2_reference:'제공하지 않은 근거를 인용했습니다', empty_response:'모델 응답이 비었습니다',
    decision_disagreement:'같은 입력의 3회 판정이 일치하지 않아 결과를 확정하지 않았습니다'};
  const errorCode = result?.error_code || (job?.state === 'failed' ? job.reason : null);
  const detail = body ? `<p class="stage2-reason"><strong>판단 이유</strong> ${safe(body.reason)}</p>
    ${body.context.suggested_checks.length ? `<div class="stage2-checks"><strong>담당자가 확인할 것</strong><ul>${body.context.suggested_checks.map(text => `<li>${safe(text)}</li>`).join('')}</ul></div>` : ''}
    <p class="stage2-label">항목별 확인 결과</p>
    <dl class="stage2-basis">${Object.entries(body.basis).map(([kind, item]) => `<div><dt>${safe(basisNames[kind] || kind)}</dt><dd>${safe(basisStates[item.state] || item.state)}${item.refs.length ? `, ${item.refs.map(safe).join(', ')}` : ''}</dd></div>`).join('')}</dl>
    <p class="stage2-label">${byFacts ? '규칙이 사용한' : 'AI가 인용한'} 로그 근거</p>
    ${body.evidence.map(item => `<p class="stage2-evidence"><code>${safe(item.ref)}</code> ${safe(item.reason)}</p>`).join('')}
    ${body.context.limitations.length ? `<p class="hint">AI 판단의 한계: ${body.context.limitations.map(safe).join(', ')}</p>` : ''}`
    : job?.reason === 'signature_v2_requeue_required' ? '<p class="hint">기존 기록은 보존됩니다. 이전 버전의 작업은 자동으로 실행되지 않습니다.</p>'
    : errorCode ? `<p>${safe(errorNames[errorCode] || errorCode)}</p>`
    : `<p class="hint">${disabled ? '1차에서 분석 대상으로 선택되지 않았습니다.' : busy ? '1차 후보를 로컬 모델이 분석하면 결과가 자동 표시됩니다.' : '이전에 저장한 결과입니다. 분석을 요청할 수 있습니다.'}</p>`;
  const decisions = opsStage2Decisions;
  const summary = body ? `<strong class="stage2-decision">${safe(decisions[body.decision] || body.decision)}</strong><span class="stage2-confidence">신뢰도 ${confidence}</span>` : '';
  const session = job?.session ? `<details><summary>판단에 사용한 세션 흐름</summary><p class="hint">정찰, 로그인, 객체 조회와 응답을 시간순으로 모은 가명 처리 요약입니다.</p>${opsJson(job.session)}</details>` : '';
  const source = byFacts ? '수집 로그 규칙' : 'LLM';
  const heading = byFacts ? '2차 규칙 판정' : '2차 LLM';
  return `<section class="llm-explain stage2" data-stage2-section="${safe(id)}" aria-label="${heading} 판단"><div class="stage2-heading"><strong class="result-icon-label">${opsLineIcon(byFacts ? 'analysis' : 'model')}${heading}</strong><span class="stage2-status" role="status">${safe(opsStage2State(job) ?? '분석 미요청')}</span>${summary}</div>
    ${errorCode ? `<p class="stage2-error">${safe(errorNames[errorCode] || errorCode)}</p>` : ''}
    ${job?.reason === 'session_waiting' ? '<p role="status">ES에 로그가 들어오기를 기다리고 있습니다.</p>' : ''}${session}
    <div class="stage2-details">${detail}
    ${result ? `<p class="hint">출처 ${source}, ${safe(result.model)}, ${safe(result.model_version)}, ${safe(kst(result.created_at))}, 실제 호출 ${safe(job.model_calls)}회, ${safe(Number(job.elapsed_seconds).toFixed(1))}초</p>` : ''}${button}</div></section>`;
}

function opsBindStage2(refresh) {
  document.querySelectorAll('[data-stage2]').forEach(button => button.addEventListener('click', async () => {
    button.disabled = true;
    const status = button.closest('[data-stage2-section]').querySelector('.stage2-status');
    status.textContent = '분석 요청 중…';
    try { await opsPost(`/api/results/${encodeURIComponent(button.dataset.stage2)}/stage2`, {}); await refresh(); }
    catch (error) { status.textContent = error.message; button.disabled = false; }
  }));
}

function opsMcpContext(trace) {
  if (!trace) return '';
  const states = {ok:'조회 완료', mcp_empty:'ES에서 기준 요청을 찾지 못함', mcp_unavailable:'도구 연결 또는 조회 실패',
    mcp_not_called:'모델이 조회 도구를 호출하지 않음', mcp_invalid_call:'허용 범위를 벗어난 도구 호출 차단'};
  return `<details data-mcp-context><summary>ES MCP: ${safe(states[trace.status] || '상태 확인 필요')}</summary><p>도구 선택 모델 호출 ${safe(trace.context_model_calls)}회. 최종 판단 호출과 별도로 기록합니다.</p>${opsJson(trace)}</details>`;
}

function opsReputation(value) {
  if (!value?.counts) return '';
  const states = {listed:'목록에 있음', not_listed:'목록에 없음', not_applicable:'사설, 예약 IP라 조회 대상 아님',
    invalid:'IP 형식 확인 필요', unavailable:'조회 실패 또는 수집 전', stale:'목록이 오래됨', rate_limited:'다운로드 제한'};
  return `<details data-ip-reputation><summary>IP 평판 조회</summary><p>출처: Spamhaus Project DROP. 목록에 없다는 결과는 안전하다는 뜻이 아닙니다. BOLA 판정 근거로 단독 사용하지 않습니다.</p><dl>${Object.entries(value.counts).map(([state, count]) => `<dt>${safe(states[state] || state)}</dt><dd>${safe(count)}건</dd>`).join('')}</dl>${opsJson(value.results)}</details>`;
}

function opsScanExecution(result) {
  const execution = result?.execution;
  const names = { configured: '설정 기반 두 계정 GET', get_adapter: 'GET 어댑터', artex: 'ARTEX Worker' };
  const scanner = Object.hasOwn(names, execution?.scanner) ? names[execution.scanner] : (execution?.scanner || '미기록');
  const model = execution?.llm_used === true ? '사용' : execution?.llm_used === false ? '사용 안 함' : '미기록';
  return `<p class="hint" data-scan-execution>검사 방식: ${safe(scanner)}, 검사 중 AI: ${model}</p>`;
}

function opsBaselineHold(result) {
  if (result?.status !== 'insufficient_baseline') return '';
  const match = /^needs (\d+) earlier non-empty windows of this actor and API, found (\d+)$/.exec(result.reason || '');
  return match ? `같은 요청자와 API의 이전 요청 구간 ${match[1]}개 중 ${match[2]}개를 확인했습니다.` : '비교할 이전 요청 기록을 확인해야 합니다.';
}

function opsObservedSummary(data, ruleInfo) {
  // Explain stored observations, never invent a baseline or an ML feature attribution.
  // An other-owner response (#233) is the read-BOLA case, so it leads even when a demo rule also hit.
  const result = data.result?.signals?.owner_is_other?.matched ? data.result
    : data.routing?.reason === 'rule_hit' ? data.rule_result || data.result : data.result;
  const signals = Object.entries(result?.signals || {}).filter(([id, signal]) =>
    signal?.matched === true && ruleInfo[id]?.alert !== false && ruleInfo[id]?.enabled !== false);
  const seconds = data.duration_seconds ?? result?.duration_seconds;
  const period = Number.isFinite(seconds) && seconds > 0 ? (seconds % 60 === 0 ? `${seconds / 60}분` : `${seconds}초`) : '해당 구간';
  const compare = {gte:'이상', gt:'초과', lte:'이하', lt:'미만', eq:'일치'};
  const comparisons = node => ['and', 'or'].includes(node?.op) && Array.isArray(node.args)
    ? node.args.flatMap(comparisons) : compare[node?.op] && node.args?.[0]?.metric && Number.isFinite(node.args?.[1]?.const)
      ? [{metric:node.args[0].metric, op:node.op, value:node.args[1].const}] : [];
  let title, note, facts = [], positive = false;
  if (signals.length) {
    positive = true;
    const [id, signal] = signals[0];
    const conditions = ruleInfo[id]?.all || comparisons(ruleInfo[id]?.when);
    const observed = signal.observed || {};
    const valid = value => Number.isFinite(value) && value >= 0;
    const entries = Object.entries(observed).filter(([, value]) => valid(value));
    const satisfied = conditions.filter(item => valid(observed[item.metric]) && valid(item.value) &&
      ({gte:observed[item.metric] >= item.value, gt:observed[item.metric] > item.value,
        lte:observed[item.metric] <= item.value, lt:observed[item.metric] < item.value,
        eq:observed[item.metric] === item.value})[item.op]);
    const metric = valid(observed.owner_other_ratio) && observed.owner_other_ratio > 0 ? 'owner_other_ratio'
      : satisfied.find(item => item.metric === 'distinct_ids')?.metric || satisfied[0]?.metric || entries[0]?.[0];
    const value = observed[metric];
    const condition = satisfied.find(item => item.metric === metric);
    const labels = {distinct_ids:'조회한 객체', requests:'요청 수', owner_other_ratio:'타인 소유 응답 비율'};
    const label = labels[metric] || opsMetricNames[metric] || opsScreeningNames[metric] || metric;
    if (metric === 'distinct_ids') {
      title = `${period} 동안 서로 다른 객체 ${value}개 조회`;
      note = '여러 객체를 조회한 패턴이 설정한 조건에 해당해 추가 분석 대상으로 선별됐어요.';
    } else if (metric === 'owner_other_ratio') {
      title = '요청자와 소유자가 다른 객체가 반환됐어요';
      note = '타인 소유 객체가 응답에 포함됐어요. 공개 또는 공유가 허용된 객체인지 확인해야 해요.';
    } else {
      title = metric ? `${label} ${opsEvidenceValue(metric, value)}` : '설정한 이상 조건에 해당하는 요청 패턴';
      note = '관측한 요청 패턴이 설정한 조건에 해당해 추가 분석 대상으로 선별됐어요.';
    }
    facts = [['관측 구간', period], ...(metric ? [[label, opsEvidenceValue(metric, value)]] : []),
      ...(condition ? [['설정 기준', `${opsEvidenceValue(metric, condition.value)} ${compare[condition.op]}`]] : [])];
  } else if (opsMlState(data.ml_result).key === 'anomalous') {
    positive = true;
    title = 'ML이 요청 패턴을 이상 신호로 분류했어요';
    note = '이상 점수와 모델의 판단 기준을 비교한 결과예요. 어떤 피처가 원인인지는 이 점수만으로 단정하지 않아요.';
    facts = [['관측 구간', period], ['이상 점수', opsMlNumber(data.ml_result.score)], ['모델 판단 기준', opsMlNumber(data.ml_result.threshold)]];
  } else if (result?.alert === true) {
    title = '이상 신호의 상세 근거를 확인해야 해요';
    note = '이상 신호가 기록됐지만 비교할 관측값이 저장되지 않았어요. 아래 근거에서 확인해 주세요.';
  } else {
    title = result?.alert === false ? '설정한 이상 조건에 해당하지 않았어요' : '아직 이상 여부를 판단할 근거가 부족해요';
    note = opsHoldReason(result) || (result?.alert === false ? '이번 구간의 선별 결과예요. 권한 위반 여부는 별도로 확인해요.' : '관측 근거와 분석 상태를 확인해 주세요.');
  }
  return `<section class="observation-summary${positive ? ' is-suspect' : ''}" data-observation-summary aria-label="요청 패턴과 선별 근거"><p class="observation-eyebrow">${positive ? '확인된 요청 패턴' : '현재 확인된 내용'}</p><h3>${safe(title)}</h3><p>${safe(note)}</p>${facts.length ? `<dl class="observation-facts">${facts.map(([name, value]) => `<div><dt>${safe(name)}</dt><dd>${safe(value)}</dd></div>`).join('')}</dl>` : ''}</section>`;
}

const opsJevChoiceLabels = {suspect:'의심', normal:'정상', insufficient:'판단 불가', error:'실행 오류'};
const opsFirstStageLabels = {hit:'의심 신호', clear:'신호 없음', insufficient:'자료 부족', error:'오류',
  unavailable:'사용 불가', disabled:'비활성', absent:'기록 없음', invalid:'기록 오류'};

function opsInvestigationStages(data, job) {
  const passed = data.screen?.prefilter_passed;
  const retained = data.screen?.jev_kept;
  const ml = opsMlState(data.ml_result);
  const choice = data.screen?.anchor_jev?.choice;
  const jev = Object.hasOwn(opsJevChoiceLabels, choice) ? opsJevChoiceLabels[choice] : null;
  const routeReason = data.routing?.reason;
  const firstState = Object.hasOwn(opsFirstStageLabels, data.routing?.rule_state)
    ? opsFirstStageLabels[data.routing.rule_state] : '기록 없음';
  const firstName = data.first_stage_selector === 'semif' ? '1차 SemIf'
    : data.first_stage_selector === 'rules' ? '1차 규칙' : '1차 규칙/SemIf';
  const decision = job?.state === 'completed' && job.result?.status === 'ok' ? job.result.analysis?.decision : null;
  const byFacts = Boolean(decision && job?.result?.model === 'log-facts');
  const byModel = Boolean(decision && !byFacts && job.result?.model && job.model_calls !== 0);
  const source = decision && (byFacts ? '규칙으로 판정' : byModel ? 'LLM으로 판정' : '판정 방식 미기록');
  const tone = decision === 'BOLA' ? 'danger' : decision === '보류' ? 'hold' : '';
  const stage2Rules = byFacts ? '판정 완료' : byModel ? 'LLM으로 이관'
    : job?.state === 'pending' ? '대기' : job?.state === 'running' ? '평가 중'
    : job?.state === 'skipped' ? '생략' : job?.state === 'failed' ? '오류'
    : job ? '기록 없음' : '미요청';
  const llm = byFacts || job?.state === 'skipped' ? '생략'
    : byModel ? (Number.isInteger(job?.model_calls) ? `${job.model_calls}회 호출` : '호출 완료')
    : job?.state === 'pending' ? '대기' : job?.state === 'running' ? '호출 대기'
    : job?.state === 'failed' ? '오류' : decision ? '기록 없음' : '미요청';
  const finalStatus = opsInvestigationStatus(job);
  const verdict = decision || (finalStatus.key === 'pending' ? '대기'
    : finalStatus.key === 'busy' ? '판정 중' : finalStatus.key === 'skipped' ? '2차 생략'
    : finalStatus.key === 'error' ? '오류' : finalStatus.key === 'disagreement' ? '판정 불일치' : '미판정');
  const jevState = jev || (routeReason === 'jev_kept' && Number.isInteger(retained) ? `${retained}건 유지`
    : data.screen ? '생략' : '기록 없음');
  const steps = [
    {id:'prefilter', name:'요청 사전 필터', state: Number.isInteger(passed) ? `${passed}건 통과` : '기록 없음', muted: !Number.isInteger(passed)},
    {id:'filter', name:firstName, state:firstState, muted: !Object.hasOwn(opsFirstStageLabels, data.routing?.rule_state)},
    {id:'ml', name:'ML 선별', state: ml.key === 'not_run' ? '건너뜀' : ml.label.replace(/^ML /, ''), muted: ['not_run', 'missing'].includes(ml.key)},
    {id:'jev', name:'Jev 선별', state:jevState, muted: !jev && routeReason !== 'jev_kept'},
    {id:'rules', name:'2차 로그 규칙', state:stage2Rules, muted: ['미요청', '생략', '기록 없음'].includes(stage2Rules)},
    {id:'llm', name:'2차 LLM', state:llm, muted: ['미요청', '생략'].includes(llm)},
    {id:'verdict', name:'최종 판정', state:verdict, final:Boolean(decision), muted:!decision},
  ];
  return {steps, source, tone, decision, byFacts, byModel, ml, jev};
}

const opsLiveLabels = {running:'진행 중', done:'완료', skipped:'건너뜀', error:'오류', waiting:'대기'};

// A window can be evaluated again and a decision can be retried. Never fall
// back to the newest record of another window or a different decision attempt.
function opsLiveProgress(records, selected, job) {
  if (!selected) return null;
  const matches = records.filter(entry => {
    if (entry.analysis_id !== selected) return false;
    if (entry.job_id) return entry.job_id === job?.id;
    return entry.steps.filter && (entry.state === 'running' || !job?.id);
  });
  if (!matches.length) return null;
  const item = matches[0];
  const first = item.job_id && matches.find(entry => entry.job_id === item.job_id && entry.steps.filter);
  const steps = {...first?.steps, ...item.steps};
  if (steps.filter) steps.prefilter ??= 'done';
  if (['skipped','held','completed','failed','superseded','interrupted'].includes(item.state)) {
    for (const id of ['prefilter','filter','ml','jev','rules','llm','verdict']) {
      if (item.steps.filter || ['rules','llm','verdict'].includes(id)) steps[id] ??= 'skipped';
    }
    steps.verdict = item.state === 'completed' ? 'done'
      : ['failed','interrupted','superseded'].includes(item.state) ? 'error' : 'skipped';
  }
  return {steps, run:item.run};
}

function opsPinnedLiveRows(rows, picked) {
  const chosen = picked || rows.find(row => row.job?.state === 'running')?.id || null;
  return {picked:chosen, rows:chosen ? rows.filter(row => row.id === chosen) : []};
}

function opsLiveSavedSelection(data, picked) {
  const state = row => data.stage2?.[row.id]?.state;
  const jev = row => row.payload.routing?.reason === 'jev_kept';
  const active = data.analyses.find(row => state(row) === 'running' && jev(row))
    || data.analyses.find(row => state(row) === 'pending' && jev(row))
    || data.analyses.find(row => state(row) === 'running')
    || data.analyses.find(row => state(row) === 'pending');
  return active?.id || picked || null;
}

function opsInvestigationPath({steps, source, tone}, pending = false) {
  return `<section class="iv-path" aria-labelledby="iv-path-title">
    <div class="iv-section-heading"><h3 id="iv-path-title">분석 경로</h3><span role="status">${source || ''}</span></div>
    <ol class="iv-path-steps" role="list">${steps.map(({id, name, state, final, muted}, index) => `<li data-stage="${id}" data-path-state="${final ? 'final' : muted ? 'muted' : ''}"${final ? ` data-verdict-tone="${tone}"` : ''}>
      ${pending ? '<div>' : `<a href="#iv-stage-${id}" data-stage-link>`}
        <span class="iv-path-node" aria-hidden="true">${index + 1}</span>
        <strong>${safe(name)}</strong><span class="iv-path-result">${safe(state)}</span>
      ${pending ? '</div>' : '</a>'}</li>`).join('')}</ol>
  </section>`;
}

function opsResults(rows, kind, user, ruleHistory = [], explanations = {}, options = {}, stage2 = {}) {
  if (!rows.length) return '<p class="hint">아직 결과가 없습니다.</p>';
  return rows.map((row) => {
    const data = row.payload;
    const result = data.result;
    const title = kind === 'analysis' ? result?.api_id || data.api_id || 'API 미확인' : (result?.target || data.target || '읽기 검사');
    const signalLabel = result?.status === 'disabled' ? '관측 전용' : result?.alert === true || opsMlState(data.ml_result).key === 'anomalous' ? '이상 징후' : result?.alert === false ? '신호 없음' : opsBaselineProgress(result) ? '분석 준비 중' : '추가 확인 필요';
    const state = data.state || 'open';
    const control = user.role === 'viewer' || ['starting', 'running'].includes(data.status) ? `<span class="result-state-label">${opsState[state]}</span>` : `<select class="result-state-select" aria-label="조치 상태" data-result-state="${safe(row.id)}">${Object.entries(opsState).map(([key, name]) => `<option value="${key}"${state === key ? ' selected' : ''}>${name}</option>`).join('')}</select>`;
    const historical = ['auto_window', 'import_window'].includes(data.origin)
      ? ruleHistory.find((entry) => data.rules_revision && entry.id === data.rules_revision) : null;
    const savedRules = historical?.payload?.config?.rules || {};
    const ruleInfo = data.rule_info ? Object.fromEntries(Object.entries(data.rule_info).map(([id, info]) =>
      [id, { ...(!info.all && !info.when ? savedRules[id] || {} : {}), ...info }])) : savedRules;
    let evidence = kind === 'analysis' ? opsAnalysisEvidence(result, ruleInfo) + opsMlEvidence(data.ml_result, result?.api_id, data.ml_mode)
      : kind === 'scan' && result ? result.findings.map((finding) => `<article class="inventory-row"><strong>${safe(finding.verdict)}</strong> <code>${safe(finding.path)}</code><p>${safe(finding.reason)}</p>${opsJson({ policy: finding.access_policy, evidence: finding.evidence })}</article>`).join('') : opsJson(result || { error: data.error });
    const ml = data.ml_result;
    const firstStageNames = {rules:'규칙', semif:'SemIf'};
    const firstStage = kind === 'analysis' ? `<p class="hint">1차 선별: ${safe(Object.hasOwn(firstStageNames, data.first_stage_selector) ? firstStageNames[data.first_stage_selector] : result?.analyzer || '기록 없음')}</p>` : '';
    const origin = Object.hasOwn(opsAnalysisOrigin, data.origin) ? opsAnalysisOrigin[data.origin] : '출처 미기록';
    if (kind === 'scan' && result) evidence = `<p>검사 경로: ${result.execution?.scanner === 'candidate-discovery' ? '명세, 트래픽 후보 선택' : '수동 설정'}${result.incomplete ? ', 중단되어 판정이 완결되지 않았습니다' : ''}</p>` + evidence + (result.candidate_provenance?.length ? `<details><summary>후보, 정책 출처</summary>${opsJson(result.candidate_provenance)}</details>` : '');
    if (kind === 'scan' && ['running', 'starting'].includes(data.status)) evidence = `<p>${data.status === 'running' ? '승인한 범위에서 검사 중입니다.' : '서버에 실행을 요청했습니다. 시작 상태를 확인하고 있습니다.'}${data.expected_requests ? `, 예상 GET ${safe(data.expected_requests)}회` : ''}</p><p class="hint">완료되면 이 항목에 판정과 근거가 자동으로 표시됩니다.</p>`;
    const execution = kind === 'scan' && result ? opsScanExecution(result) : '';
    const coverage = kind === 'analysis' && result?.status === 'insufficient_data' &&
      (data.origin === 'import_window' || data.origin === 'auto_window')
      ? '<p class="hint">수집이 해당 구간 전체를 포함했는지 확인할 수 없어 정상 여부를 판단할 수 없습니다.</p>' : '';
    const metadata = `${kind === 'analysis' ? safe(origin) : '실행'}${data.source_name ? ', 출처 ' + safe(data.source_name) : ''}${data.start ? ', 구간 ' + safe(kst(data.start)) : ''}, 실행자 ${safe(row.username)}${data.batch_id ? ', 입력 배치 ' + safe(data.batch_id) : ''}${kind === 'analysis' && data.rules_digest ? ', 규칙 해시 ' + safe(data.rules_digest) : ''}${kind === 'analysis' && data.rules_revision ? ', 평가 당시 적용본 ' + safe(data.rules_revision) : ''}`;
    if (kind === 'analysis') {
      const observed = opsObservedSummary(data, ruleInfo);
      const drawer = `<dialog class="result-drawer" data-result-drawer="${safe(row.id)}" aria-label="${safe(title)} 상세"><div class="result-drawer-header"><div><h2>${safe(title)}</h2><p class="result-time">${safe(signalLabel)}, ${safe(kst(row.at))}</p></div><form method="dialog"><button type="submit" aria-label="닫기">×</button></form></div><div class="result-drawer-body">`
        + `<section class="drawer-section"><h3><span class="drawer-step">1</span>왜 이 요청을 골랐나요?</h3><p class="drawer-lead">미리 정한 규칙에 걸린 요청 패턴이에요. 아직 공격으로 확정된 건 아니에요.</p>${observed}${coverage}${evidence}</section>`
        + `<section class="drawer-section"><h3><span class="drawer-step">2</span>AI는 어떻게 봤나요?</h3><p class="drawer-lead">이 서버 안의 AI가 로그인부터 조회까지의 요청 흐름을 다시 읽고 남긴 의견이에요. 최종 판단은 담당자가 해요.</p>${opsStage2(row.id, stage2[row.id], user, result)}</section>`
        + `<section class="drawer-section"><h3><span class="drawer-step">3</span>확인했다면</h3><p class="drawer-lead">권한이 있는 접근이었는지 확인한 뒤, 카드 오른쪽 위의 조치 상태를 바꿔 주세요.</p></section>`
        + (explanations[row.id] ? `<section class="drawer-section"><h3>이전 평문 설명</h3>${opsExplain(row.id, explanations[row.id], user, result)}</section>` : '')
        + `<details class="drawer-section drawer-tech"><summary>기술 기록 (문제가 생겼을 때 확인)</summary>${firstStage}${opsRoutingSummary(data.routing, data.first_stage_selector, data.result?.detail?.owner_rule_triggered === true)}${opsMlSummary(ml, options.mlNotice)}${opsMcpContext(stage2[row.id]?.mcp)}${opsReputation(data.ip_reputation)}<p class="hint result-metadata">${metadata}</p></details>`
        + '</div></dialog>';
      return `<article class="inventory-row result-row"><div class="inventory-heading"><strong class="result-icon-label">${opsLineIcon('analysis')}${safe(title)}</strong><span class="result-status">${safe(signalLabel)}</span>${control}<span class="save-status" role="status"></span></div><p class="result-time result-icon-label">${opsLineIcon('clock')}${safe(kst(row.at))}${data.revised ? ' 새 입력으로 재평가됨(조치 상태 재확인 필요)' : ''}</p>${observed}<div class="result-actions">${opsStage2Brief(stage2[row.id])}<button type="button" class="result-open" data-result-open aria-haspopup="dialog">상세 보기</button></div>${drawer}</article>`;
    }
    return `<article class="inventory-row result-row"><div class="inventory-heading"><strong class="result-icon-label">${safe(title)}</strong><span class="result-status">${safe(opsStatus[result?.status || data.status] || '')}</span>${control}<span class="save-status" role="status"></span></div><p class="result-time result-icon-label">${safe(kst(row.at))}${data.revised ? ' 새 입력으로 재평가됨(조치 상태 재확인 필요)' : ''}</p>${coverage}${execution}${kind === 'scan' ? opsScanLifecycle(row, user) : ''}<details><summary>근거 보기</summary>${kind === 'scan' && result ? `<p>${safe(result.authorized_scope || '')} 실제 GET ${safe(result.requests_sent)}회</p>` : ''}${evidence}<details class="result-technical"><summary>기술 정보</summary><p class="hint result-metadata">${metadata}</p></details></details></article>`;
  }).join('');
}

function opsScanLifecycle(row, user) {
  const p = row.payload;
  if (p.engine !== 'artex') return '';
  const cancel = user.role === 'admin' && !p.termination_confirmed && p.status !== 'termination_unconfirmed'
    ? `<button type="button" data-scan-cancel="${safe(row.id)}">취소 요청</button>` : '';
  return `<section data-run-id="${safe(row.id)}"><p>실행 ID <code>${safe(row.id)}</code>, 실제 종료 ${p.termination_confirmed ? '확인' : '미확인'}, 모델 호출 ${safe(p.usage?.admitted_calls ?? '미확인')} / ${safe(p.max_llm_calls)}, 토큰/비용 ${p.usage?.accounting_complete ? '기록됨' : '미확인'}</p><p>${p.cancel_requested_at ? '취소 접수됨, ' : ''}${p.admission_closed_at ? '추가 대상 요청 차단됨, ' : ''}${safe(p.stop_reason || '')}</p>${cancel}<button type="button" data-scan-history="${safe(row.id)}">정책, 판정 이력 보기</button><div data-scan-history-result="${safe(row.id)}"></div>${user.role === 'admin' && p.evidence_ref ? `<details><summary>과거 근거와 새 객체 정책 대조</summary><p>새 검사를 실행하지 않습니다. 독립적으로 확인한 당시 설정과 객체 정책을 입력하세요. 현재 신원은 운영자 입력으로만 기록되어 있어 새 정책 판정은 보류되며, 정책 소비자, 신원 검증 연결이 필요합니다.</p><form data-rejudge="${safe(row.id)}"><label>과거 설정과 새 객체 정책 JSON<textarea name="historical_config" rows="6" required></textarea></label><label>정책 ID<input name="policy_id" pattern="[A-Za-z0-9_-]+" required></label><label>새 정책 버전<input name="policy_version" type="number" min="1" required></label><label>확인 근거 참조<input name="source_ref" required></label><label><input name="adopt" type="checkbox" required> 검사 실행 승인과 별도로 이 객체 정책을 채택합니다</label><button>정책, 보류 판정 이력 저장</button><p role="status"></p></form></details>` : ''}</section>`;
}

function opsBindScanActions(user) {
  document.querySelectorAll('[data-scan-cancel]').forEach((button) => button.addEventListener('click', async () => {
    button.disabled = true;
    try { await opsPost(`/api/scans/${encodeURIComponent(button.dataset.scanCancel)}/cancel`, {}); button.textContent = '취소 접수 · 종료 확인 중'; }
    catch (error) { button.textContent = error.message; button.disabled = false; }
  }));
  document.querySelectorAll('[data-scan-history]').forEach((button) => button.addEventListener('click', async () => {
    try {
      const result = await api(`/api/scans/${encodeURIComponent(button.dataset.scanHistory)}`);
      button.parentElement.querySelector('[data-scan-history-result]').innerHTML = opsJson({evidence_ref: result.payload.evidence_ref, policies: result.policies, judgments: result.judgments});
    } catch (error) { button.parentElement.querySelector('[data-scan-history-result]').textContent = error.message; }
  }));
  document.querySelectorAll('[data-rejudge]').forEach((form) => form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const status = form.querySelector('[role=status]'); const fields = form.elements;
    try {
      const result = await opsPost(`/api/scans/${encodeURIComponent(form.dataset.rejudge)}/judgments`, {
        historical_config: JSON.parse(fields.historical_config.value), policy_id: fields.policy_id.value,
        policy_version: Number(fields.policy_version.value), source_ref: fields.source_ref.value, adopt: fields.adopt.checked});
      status.textContent = `정책과 판정 이력 저장됨 · ${result.id} · 원래 검사 근거는 유지됩니다`;
    } catch (error) { status.textContent = error.message; }
  }));
}

function opsBindStates(root = document) {
  root.querySelectorAll('[data-result-state]').forEach((select) => {
    if (select.dataset.stateBound) return;
    select.dataset.stateBound = 'true';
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

function opsSecurityStatus(batch, stale = false) {
  if (stale) return '<p class="hint">수집 갭 뒤 이전 수집 세대의 경고는 현재 신호가 아닙니다. 새 요청이 반영되기 전까지 확인할 수 없습니다.</p>';
  const security = batch?.security;
  if (!security) return '<p class="hint">이 입력에는 요청별 보안 징후 평가가 없습니다. 기존 반영분은 다시 반영해야 합니다.</p>';
  const count = (value) => Number.isInteger(value) && value >= 0 ? `${safe(value)}건` : '미집계';
  const alerts = Array.isArray(security.alerts) ? security.alerts.slice(-10) : [];
  return `<p class="security-summary"><strong>경로 탐색 시도 ${count(security.alert_count)}</strong><span>확인한 요청 ${count(security.evaluated)}, 확인할 수 없는 요청 ${count(security.unavailable)}</span></p>`
    + (alerts.length ? `<details class="security-detail"><summary>최근 징후 ${alerts.length}건 보기</summary><ul>${alerts.map((row) => `<li>경로 탐색 시도, ${safe(kst(row.timestamp))}, ${safe(row.method)}, HTTP ${safe(row.http_status)}</li>`).join('')}</ul></details>` : '<p class="hint">일치한 요청이 없습니다. 안전 판정은 아닙니다.</p>')
    + '<details class="security-detail"><summary>확인 범위</summary><p class="hint">요청 경로에서 경로 탐색 패턴을 확인합니다. 쿼리 값과 다른 공격 유형은 평가하지 않으며, 발견된 징후는 취약점 확정이 아닙니다.</p></details>';
}

function opsInputStatus(data) {
  const spec = data.input.spec;
  const traffic = data.input.traffic;
  const batch = traffic?.payload;
  const ingest = data.ingest || {state: 'unconfigured'};
  const automatic = ingest.state === 'running';
  const hasIngest = ingest.state && ingest.state !== 'unconfigured';
  const source = `${ingest.source_name || batch?.source_name || '미반영'}${(data.environment || batch?.environment) === 'test' ? ', 시험 요청' : ''}`;
  const count = (value, unit) => Number.isInteger(value) && value >= 0 ? `${safe(value)}${unit}` : '미집계';
  const gatewayState = ingest.state === 'gap' ? '로그 누락, 자동 수집 중단' : ingest.state === 'error' ? '자동 수집 오류' : ingest.state === 'stalled' ? '자동 수집 응답 없음' : ingest.state === 'stopped' ? '자동 수집 중단' : ingest.state === 'waiting' ? '새 요청 대기' : automatic ? '자동 수집 중' : traffic?.stale ? '재반영 필요' : traffic ? '반영됨' : data.local_gateway_available ? '파일 확인, 반영 대기' : '반영 기록 없음';
  return `<div class="input-status-grid"><section class="input-status-card" aria-label="명세 입력 상태"><header><h3>OpenAPI, Swagger 명세</h3><span class="input-state">${spec ? '반영됨' : '반영 기록 없음'}</span></header><dl><dt>최근 반영 API</dt><dd data-input-count="apis">${count(spec?.payload?.apis, '개')}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(spec))}</dd></dl><p class="hint">검증을 통과한 명세만 반영합니다. 기존 CLI로 넣은 API는 이 반영 기록에 포함되지 않습니다.</p></section>`
    + `<section class="input-status-card" aria-label="게이트웨이 입력 상태"><header><h3>게이트웨이 로그</h3><span class="input-state${traffic?.stale ? ' input-state-warning' : ''}">${safe(gatewayState)}</span></header><p class="input-source">출처 ${safe(source)}</p><div class="input-counts"><div><span>${hasIngest ? '받은 로그 누적' : '받은 로그'}</span><strong data-input-count="received">${count(hasIngest ? ingest.received : batch?.received, '줄')}</strong></div><div><span>${hasIngest ? '해석 성공 누적' : '해석 성공'}</span><strong data-input-count="parsed">${count(hasIngest ? ingest.parsed : batch?.parsed, '건')}</strong></div><div><span>${hasIngest ? '해석 실패 누적' : '해석 실패'}</span><strong data-input-count="failed">${count(hasIngest ? ingest.failed : batch?.failed, '줄')}</strong></div><div><span>${hasIngest ? '보존된 분석용 입력' : '분석용 입력'}</span><strong data-input-count="analyzable">${count(hasIngest ? batch?.events_retained : batch?.analyzable, '건')}</strong></div></div><dl><dt>마지막 요청</dt><dd>${(ingest.last_seen || batch?.last_seen) ? safe(kst(ingest.last_seen || batch.last_seen)) : '관측 기록 없음'}</dd><dt>마지막 반영</dt><dd>${safe(opsTime(traffic))}</dd><dt>로컬 로그 파일</dt><dd>${data.local_gateway_available ? '파일 확인됨, 수동 반영' : '미설정 또는 파일 없음'}</dd></dl></section></div>`
    + (hasIngest ? '<p class="input-status-note">누적 건수는 자동 수집 커서 기준이고, 보존 건수는 현재 분석 스냅샷 기준입니다. 누락, 기준 부족은 정상 판정하지 않으며 화면 조회는 수집을 실행하지 않습니다.</p>' : '<p class="input-status-note">건수는 최근 반영한 입력 기준이며 누적 수집량이 아닙니다. 자동 수집이 중단됐거나 설정되지 않은 경우 차트 조회로 수집이 시작되지 않습니다.</p>')
    + (['gap', 'error', 'stalled'].includes(ingest.state) ? '<p class="form-error">자동 수집에 문제가 있습니다. 수집원과 서비스 상태를 확인하세요. 누락 구간을 정상으로 판단하지 않습니다.</p>' : '')
    + (traffic?.stale ? '<p class="form-error">명세 경로가 변경됐습니다. 분석 전에 게이트웨이 로그를 다시 반영하세요.</p>' : '')
    + ((batch?.security || traffic?.security_stale) ? `<section class="input-status-card" aria-label="요청별 API 보안 징후"><header><h3>요청별 API 보안 징후</h3></header>${opsSecurityStatus(batch, traffic?.security_stale)}</section>` : '');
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
  return card('명세, 게이트웨이 입력', status + `<button type="button" id="ops-local-gateway" ${data.local_gateway_available ? '' : 'disabled'}>현재 로컬 게이트웨이 로그 반영</button><p class="hint">${data.local_gateway_available ? '로그 파일 확인됨. 최근 최대 5000줄, 2MB를 읽어 분석 입력 배치를 교체합니다.' : '실제 API 로그 경로가 미설정이거나 파일이 없습니다. 데모 로그는 사용하지 않습니다.'}</p><p id="ops-local-status" role="status"></p><div class="ops-columns">${[['spec', 'OpenAPI, Swagger 명세', '명세 전체를 교체하고 추가, 변경, 삭제를 반영합니다.'], ['gateway', '게이트웨이 JSONL 로그', '최대 5000건. 분석용 입력 배치를 교체합니다. 요청, 응답 본문과 헤더는 보관하지 않습니다.']].map(([key, title, note]) => `<form class="ops-form" data-input-kind="${key}"><h3>${title}</h3><p class="hint">${note}</p><input type="file" aria-label="${title} 파일"><textarea aria-label="${title}" rows="7" required placeholder="파일을 선택하거나 내용을 붙여 넣으세요"></textarea>${key === 'spec' ? '<label><input type="checkbox" required> 기존 명세 전체를 이 문서로 교체합니다</label>' : ''}${key === 'gateway' ? opsRealSourceFields() : ''}<button type="submit">반영</button><p class="save-status" role="status"></p></form>`).join('')}</div>`);
}

function opsRealSourceFields() {
  if (window.opsTestMode) return '<input type="hidden" name="source_name" value="Memos test"><input type="checkbox" name="confirmed_real" hidden disabled><p class="hint">시험 출처로만 반영합니다. 운영 트래픽으로 지정할 수 없습니다.</p>';
  return '<label>실제 API, 서비스 이름<input name="source_name" maxlength="200" required placeholder="로그를 수집한 실제 API 이름"></label><label><input name="confirmed_real" type="checkbox" required> 내장 데모, 테스트 요청이 아닌 실제 API 로그임을 확인했습니다</label>';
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
    `변수·구간 설정: ${['event_variables', 'derived_metrics', 'window_seconds']
      .some((key) => !opsSameConfig(before[key], after[key])) ? '변경' : '동일'}`].join(' · ');
}

const opsMetricNames = {requests: '요청 수', distinct_ids: '서로 다른 객체 수', distinct_ratio: '서로 다른 객체 비율',
  median_gap_seconds: '요청 간격 중앙값', error_ratio: '오류 응답 비율',
  fixed_status_401_count: '401 응답 수', fixed_status_403_count: '403 응답 수',
  fixed_status_404_count: '404 응답 수', fixed_status_5xx_count: '5xx 서버 오류 수',
  fixed_missing_object_id_count: '객체 ID 없는 요청 수', fixed_distinct_status_count: '상태 코드 종류 수',
  fixed_request_span_seconds: '첫 요청~마지막 요청 간격(초)', fixed_avg_status: '평균 상태 코드',
  fixed_min_status: '최소 상태 코드', fixed_max_status: '최대 상태 코드'};
const opsMetricLabel = (name) => opsMetricNames[name] || ({recent_requests:'최근 요청 수', recent_errors:'최근 오류 응답 수'}[name]) || name;
const opsRuleNames = {many_objects: '여러 객체 조회', burst: '요청 급증', denials: '거부 응답 증가'};
// Common screening features used by the semif first stage (#174, #188, #189, #234). Kept apart from
// opsMetricNames, which also lists the metrics the rule editor can choose from.
const opsScreeningNames = {anomaly_score: '1차 선별 점수', request_count: '요청 수', requests_per_second: '초당 요청 수',
  distinct_object_count: '서로 다른 객체 수', sequential_object_ratio: '순차 탐색 비율',
  median_gap_seconds: '요청 간격 중앙값', min_gap_seconds: '요청 간격 최솟값',
  auth_failure_ratio: '401·403 비율', not_found_ratio: '404 비율', other_error_ratio: '기타 오류 비율',
  response_bytes_mean: '응답 크기 평균', response_bytes_max: '응답 크기 최대', response_bytes_sum: '응답 크기 합',
  request_bytes_mean: '요청 크기 평균', duration_ms_mean: '응답 시간 평균', response_object_sum: '응답 객체 수 합',
  ip_distinct_count: '사용한 IP 수', ua_distinct_count: '사용한 UA 수', ua_automation_ratio: '자동화 UA 비율',
  ip_reputation: 'IP 평판', owner_other_ratio: '남의 소유 객체 비율', sequential_owner_count: '연속 조회 객체의 소유자 수'};
function opsScreeningSignalName(id) {
  if (id === 'first_stage_selection') return '1차 선별 점수';
  if (id === 'owner_is_other') return '응답 소유자가 요청자가 아님';  // #233 소유자 규칙
  const feature = id.startsWith('reference_deviation_') ? id.slice('reference_deviation_'.length) : null;
  return feature ? `평소 범위 벗어남: ${opsScreeningNames[feature] || feature}` : null;
}
const opsComparisons = {lt: '<', lte: '≤', eq: '=', gte: '≥', gt: '>'};
const opsMetrics = (config) => [...Object.keys(opsMetricNames), ...Object.keys(config.event_variables), ...Object.keys(config.derived_metrics)];
const opsShippedEventNames = {denied_distinct_objects: '거부된 서로 다른 객체 수',
  path_query_conflict_requests: '경로·쿼리 객체 ID 충돌 요청 수'};
const opsEventFields = {status: '응답 상태 코드', record_id: '객체 ID', actor: '요청자 ID', api_id: 'API ID', timestamp: '요청 시각',
  path_query_conflict: '경로·쿼리 객체 ID 충돌 플래그'};
// Keep the definitions aligned with aggregate_window and FIXED_EVENT_METRICS.
const opsBuiltinHelp = {
  requests: ['구간에 포함된 요청 건수를 셉니다.', '건', '요청이 0건이면 규칙을 평가할 수 없습니다.'],
  distinct_ids: ['record_id(객체 ID)의 서로 다른 값 개수를 셉니다.', '개', '요청 중 객체 ID가 식별되지 않으면 이 지표를 사용하는 조건은 평가할 수 없습니다.'],
  distinct_ratio: ['서로 다른 객체 ID 수 ÷ 구간 요청 수입니다. 퍼센트가 아닌 0~1의 비율입니다.', '비율(0~1)', '요청이 0건이거나 객체 ID가 식별되지 않으면 이 지표를 사용하는 조건은 평가할 수 없습니다.'],
  median_gap_seconds: ['시간순으로 이웃한 요청의 시각 차이(초)들을 구해 중앙값을 취합니다.', '초', '요청이 1건 이하이면 간격을 구할 수 없어 이 지표를 사용하는 조건은 평가할 수 없습니다.'],
  error_ratio: ['HTTP 응답 상태가 403·404인 요청 수 ÷ 구간 요청 수입니다. 401·5xx 등 다른 오류는 포함하지 않습니다.', '비율(0~1)', '요청이 0건이면 분모가 없어 평가할 수 없습니다.'],
  fixed_status_401_count: ['HTTP 응답 상태가 401인 요청 수를 셉니다.', '건', '요청이 0건이면 평가할 수 없습니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_403_count: ['HTTP 응답 상태가 403인 요청 수를 셉니다.', '건', '요청이 0건이면 평가할 수 없습니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_404_count: ['HTTP 응답 상태가 404인 요청 수를 셉니다.', '건', '요청이 0건이면 평가할 수 없습니다. 해당 코드가 없으면 0건입니다.'],
  fixed_status_5xx_count: ['HTTP 응답 상태가 500 이상인 요청 수를 셉니다(유효 상태 범위 100~599).', '건', '요청이 0건이면 평가할 수 없습니다. 해당 코드가 없으면 0건입니다.'],
  fixed_missing_object_id_count: ['record_id(객체 ID)가 없는 요청을 셉니다. 식별된 ID가 없다는 사실 자체를 측정합니다.', '건', '요청이 0건이면 평가할 수 없습니다. ID가 모두 있으면 0건입니다.'],
  fixed_distinct_status_count: ['서로 다른 HTTP 응답 상태 코드의 개수를 셉니다.', '개', '요청이 0건이면 평가할 수 없습니다.'],
  fixed_request_span_seconds: ['마지막 요청 시각 − 첫 요청 시각입니다. 요청을 시간순으로 정렬합니다.', '초', '요청이 1건 이하이면 구간 내 경과 시간을 구할 수 없어 이 지표를 사용하는 조건은 평가할 수 없습니다.'],
  fixed_avg_status: ['구간의 응답 상태 코드 합계 ÷ 요청 수입니다. 성공률이 아닌 코드의 산술평균입니다.', '상태 코드 평균값', '요청이 0건이면 평균을 구할 수 없어 평가할 수 없습니다.'],
  fixed_min_status: ['구간에서 관측된 응답 상태 코드 중 최솟값입니다.', 'HTTP 상태 코드', '요청이 0건이면 최솟값을 구할 수 없어 평가할 수 없습니다.'],
  fixed_max_status: ['구간에서 관측된 응답 상태 코드 중 최댓값입니다.', 'HTTP 상태 코드', '요청이 0건이면 최댓값을 구할 수 없어 평가할 수 없습니다.']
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
    else if (spec.aggregate === 'distinct') { calculation = Number.isInteger(spec.status)
      ? `응답 상태 코드가 ${spec.status}인 요청에서 ${field}의 빈 값(null)을 제외한 서로 다른 값의 개수를 셉니다.`
      : `${field}에서 빈 값(null)을 제외한 서로 다른 값의 개수를 셉니다.`; unit = '개'; }
    else if (spec.aggregate === 'span_seconds') { calculation = '마지막 요청 시각 − 첫 요청 시각입니다.'; unit = '초'; }
    else { calculation = `${field}의 ${{sum:'합계',avg:'산술평균',min:'최솟값',max:'최댓값'}[spec.aggregate]}을 계산합니다.`; unit = '상태 코드 값'; }
    const needsIds = spec.field === 'record_id' && (spec.aggregate === 'distinct' ||
      spec.aggregate === 'count_if' && !(spec.compare === 'eq' && spec.value === null));
    const missing = needsIds ? (spec.aggregate === 'distinct' && Number.isInteger(spec.status)
        ? `${spec.status} 응답 중 객체 ID를 식별하지 못한 요청이 있으면 이 지표를 사용하는 조건은 평가할 수 없습니다. 다른 상태 코드 요청의 객체 ID 누락은 영향을 주지 않습니다.`
        : '객체 ID를 식별하지 못한 요청이 있으면 이 지표를 사용하는 조건은 평가할 수 없습니다.')
      : ['span_seconds', 'avg', 'min', 'max'].includes(spec.aggregate) ? `요청이 ${spec.aggregate === 'span_seconds' ? '1건 이하' : '0건'}이면 계산할 수 없어 평가할 수 없습니다.`
      : '요청이 0건이면 평가할 수 없습니다. 조건에 맞는 요청이 없으면 0입니다.';
    info = [calculation, unit, missing];
    if (spec.field === 'path_query_conflict') info = ['응답이 400 미만이고 같은 이름의 쿼리 파라미터가 경로의 객체 ID와 다른 값을 가진 요청을 셉니다. 원문 값은 저장하지 않고 수집 단계에서 만든 1·0·−1 플래그만 씁니다. BOLA 판정이 아닙니다.',
      '건', 'analyzers/path_query_routes.json에 명시한 경로에만 적용됩니다. 그 경로에서 쿼리 수집 누락·중복·잘못된 인코딩·숫자 표기 모호 등으로 판단할 수 없는 요청이 있고 충돌이 하나도 없으면 이 지표를 사용하는 조건은 평가할 수 없습니다. 명시하지 않은 경로는 해당 없음으로 0입니다.'];
  }
  if (!info && Object.hasOwn(config.derived_metrics, name)) {
    info = [`설정한 계산식: ${opsFormulaText(config.derived_metrics[name])}. 같은 구간의 지표와 숫자로 계산합니다.`,
      '피연산자의 단위와 수식에 따라 달라집니다.',
      '참조한 지표가 없거나 나누는 값이 0 또는 결과가 유한하지 않으면 이 지표를 사용하는 조건은 평가할 수 없습니다.'];
  }
  if (!info) return '';
  return `<h3>${safe(opsMetricNames[name] || opsShippedEventNames[name] || name)} <small>${safe(name)}</small></h3>
    <p><strong>계산·집계</strong> ${safe(info[0])}</p><p><strong>단위</strong> ${safe(info[1])}</p>
    <p><strong>집계 범위</strong> 선택한 API·가명 요청자의 평가 구간에 포함된 요청을 집계합니다. 시작 포함·끝 제외입니다. 규칙은 지표를 고정 숫자와 비교합니다.</p>
    <p><strong>자료 부족</strong> ${safe(info[2])}</p>`;
}
function opsMetricHelpButton(name, label) {
  return `<button type="button" class="metric-help-trigger" data-metric-help="${safe(name)}" aria-label="${safe(label)} 설명 보기" title="${safe(label)} 설명 보기">?</button>`;
}
const opsIdentifier = /^[a-z][a-z0-9_]{0,63}$/;
const opsReserved = new Set([...Object.keys(opsMetricNames), 'identified_requests', 'api_id', 'actor', 'start', 'end', 'duration_seconds']);
function opsVariableName(config, name, section) {
  if (!opsIdentifier.test(name) || opsReserved.has(name) || Object.hasOwn(config[section === 'event_variables' ? 'derived_metrics' : 'event_variables'], name))
    throw new Error('변수 이름은 다른 지표·예약된 이름과 겹치지 않는 영문 소문자·숫자·밑줄이어야 합니다');
  if (!Object.hasOwn(config[section], name) && Object.keys(config[section]).length >= 64)
    throw new Error('변수는 종류별 최대 64개입니다');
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
  if (referenced(config.rules) ||
      Object.entries(config.derived_metrics).some(([key, expr]) => key !== name && referenced(expr)))
    throw new Error('이 변수는 규칙·다른 계산 변수에서 사용 중입니다');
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
    meaning = spec.field === 'path_query_conflict' ? '경로·쿼리 객체 ID 충돌(같은 이름의 쿼리 값이 경로 객체 ID와 다름) 플래그가 1인 요청을 세어'
      : spec.field === 'record_id' && spec.value === null
      ? `객체 ID가 ${spec.compare === 'ne' ? '있는' : '없는'} 요청을 세어`
      : `${field}가 ${spec.value === '' || spec.value === undefined ? '입력한 값' : spec.value}${suffix} 요청을 세어`;
  } else if (spec.aggregate === 'distinct') meaning = Number.isInteger(spec.status)
    ? `응답 상태 코드가 ${spec.status}인 요청의 ${field} 서로 다른 값 개수를 세어`
    : `${field}의 서로 다른 값 개수를 세어`;
  else if (spec.aggregate === 'span_seconds') meaning = '첫 요청부터 마지막 요청까지 걸린 시간을 초 단위로 계산해';
  else meaning = `${field}의 ${{sum:'합계',avg:'평균',min:'최솟값',max:'최댓값'}[spec.aggregate] || '집계값'}을 계산해`;
  return `${safe(meaning)} <strong>${safe(name || '변수 이름')}</strong>(으)로 사용합니다.`;
}
function opsDerivedVariablePreview(config, name, spec) {
  const operand = (arg) => 'metric' in arg ? (opsMetricNames[arg.metric] || arg.metric || '지표') : String(arg.const ?? '숫자');
  if ('metric' in spec || 'const' in spec) return `<strong>${safe(name || '계산 변수')}</strong> = ${safe(operand(spec))}`;
  const symbol = {add:'+',sub:'−',mul:'×',div:'÷'}[spec.op] || '+';
  const args = spec.args || [{metric:'requests'}, {const:1}];
  if (args.some((arg) => 'op' in arg)) return `<strong>${safe(name || '계산 변수')}</strong> · 중첩 계산식: ${safe(opsFormulaText(spec))}${opsFormulaText(spec).includes('÷') ? '<br><small>나누는 값이 0이면 평가할 수 없습니다.</small>' : ''}`;
  const formula = `${operand(args[0])} ${symbol} ${operand(args[1])}`;
  return `<strong>${safe(name || '계산 변수')}</strong> = ${safe(formula)}${spec.op === 'div' ? '<br><small>나누는 값이 0이면 평가할 수 없습니다.</small>' : ''}`;
}
function opsVariableList(config, editRules) {
  const rows = (section) => Object.entries(config[section]).map(([name, spec]) =>
    `<div class="variable-row"><div class="variable-identity"><span class="variable-type">${section === 'event_variables' ? '기존 집계 지표' : '지표로 계산'}</span><div class="metric-help-label"><strong>${safe(name)}</strong>${opsMetricHelpButton(name, name)}</div></div>
    <span class="variable-meaning">${section === 'event_variables' ? opsEventVariablePreview(name, spec) : opsDerivedVariablePreview(config, name, spec)}</span>
    ${editRules && section === 'derived_metrics' ? `<div class="variable-row-actions"><button type="button" data-variable-edit="${section}" data-name="${safe(name)}">편집</button><button type="button" data-variable-delete="${section}" data-name="${safe(name)}">삭제</button></div>` : ''}</div>`).join('');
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
    <label>계산식<input name="formula" data-formula type="text" required spellcheck="false" autocomplete="off" aria-describedby="formula-help formula-feedback" value="${safe(expr ? opsFormulaText(expr) : '')}" placeholder="예: (fixed_status_404_count + requests × 2) ÷ requests"></label>
    <p id="formula-help" class="variable-help">지표끼리 직접 계산할 수 있습니다. 곱하기·나누기와 괄호를 우선합니다.</p>
    <p class="variable-subheading">지표 넣기 <span class="variable-subheading-hint">선택하면 위 계산식에 들어갑니다</span></p><div class="variable-metric-keys">${metrics.map((key) => `<div class="metric-key"><button type="button" data-insert-metric="${safe(key)}"><strong>${safe(opsMetricLabel(key))}</strong><small>${safe(key)}</small></button>${opsMetricHelpButton(key, opsMetricLabel(key))}</div>`).join('')}</div>
    <p class="variable-subheading">계산기</p><div class="variable-keypad"><button type="button" data-formula-key="(">(</button><button type="button" data-formula-key=")">)</button><button type="button" data-formula-backspace aria-label="마지막 문자 지우기">⌫</button><button type="button" data-formula-clear>전체 지우기</button>${keys.map((key) => `<button type="button" data-formula-key="${safe(key)}">${safe(key)}</button>`).join('')}</div>
    <p id="formula-feedback" data-formula-feedback></p></section>
    <section class="variable-step-card"><span class="variable-step">2 · 이름 정하기</span><h4>규칙에서 선택할 계산 지표</h4>
    <label>계산 지표 이름<input name="variable_name" type="text" required maxlength="64" pattern="[a-z][a-z0-9_]*" value="${safe(name)}" placeholder="예: not_found_rate" ${name ? 'readonly' : ''}></label>
    <p class="variable-help">이름에는 영문 소문자·숫자·밑줄을 사용합니다.${name ? ' 참조 무결성을 위해 기존 이름은 변경할 수 없습니다.' : ''} 나누는 값이 0이면 평가할 수 없습니다.</p></section></div>
    <div class="variable-preview"><span>계산 결과 미리보기</span><p data-variable-preview aria-live="polite">${expr ? opsDerivedVariablePreview(config, name, expr) : '지표와 숫자로 계산식을 구성합니다.'}</p></div>
    <div class="rule-edit-actions"><button type="submit">지표 추가하기</button><button type="button" data-variable-cancel>취소</button></div><p role="status"></p></form>`;
}
function opsRuleCondition(config, condition) {
  const metric = opsMetricNames[condition.metric] || condition.metric;
  return `${metric} ${opsComparisons[condition.op]} ${condition.value}`;
}
// Comparisons over one metric and one fixed value are editable.
function opsEditableComparison(config, node) {
  if (!node || Object.keys(node).sort().join() !== 'args,op' || !Object.hasOwn(opsComparisons, node.op) || !Array.isArray(node.args) || node.args.length !== 2) return null;
  const [left, right] = node.args;
  if (!left || Object.keys(left).join() !== 'metric' || !opsMetrics(config).includes(left.metric) || !right) return null;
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
      <p>${safe(summary)} · ${safe(rule.scope?.type === 'last_requests' ? `최근 ${rule.scope.count}건 요청` : `최근 ${rule.scope?.seconds || config.window_seconds}초`)}</p></div>
      <span>${rule.enabled ? '사용 중' : '꺼짐'}</span><span>${rule.alert ? '이상 알림' : '관찰만'}</span>
      ${editRules ? `<div class="rule-row-actions"><button type="button" data-rule-edit="${safe(name)}">편집</button><button type="button" data-rule-delete="${safe(name)}">삭제</button></div>` : ''}</div>`;
  }).join('')}</div>`;
}
function opsRuleReplayResult(result) {
  const verdict = result.alert === true ? '이상 징후' : result.alert === false ? '알림 없음' : '추가 확인 필요';
  const signals = Object.entries(result.signals || {}).map(([name, signal]) => {
    const scope = signal.scope?.type === 'last_requests' ? `최근 ${signal.scope.count}건 요청`
      : signal.scope?.type === 'time_window' ? `최근 ${signal.scope.seconds}초` : '';
    const evidence = signal.evidence ? ` · 관측 ${signal.evidence.requests}건 (${signal.evidence.start} ~ ${signal.evidence.end})` : '';
    return `<div class="variable-row"><strong>${safe(opsRuleNames[name] || name)}</strong><span>${signal.matched === null ? '확인 필요' : signal.matched ? '조건 일치' : '조건 미일치'} · ${safe(scope + evidence)} · ${safe(Object.entries(signal.observed || {}).map(([metric, value]) =>
      `${opsMetricNames[metric] || metric}: ${value}`).join(' · ') || '관측값 없음')}</span></div>`;
  }).join('');
  return `<div class="ops-rule-result"><strong>${verdict}</strong><p class="hint">규칙 일치는 트래픽 이상 신호이며 BOLA 확정 판정이 아닙니다.${result.reason ? ` · ${safe(result.reason)}` : ''}</p>${signals}</div>`;
}
function opsRuleConditionEditor(config, condition) {
  const metric = condition.metric || opsMetrics(config)[0];
  return `<div class="rule-condition" data-condition><div class="metric-select"><label>관찰 지표<select data-rule-metric>${opsMetrics(config).map((key) =>
    `<option value="${safe(key)}"${key === metric ? ' selected' : ''}>${safe(opsMetricNames[key] || key)} (${safe(key)})</option>`).join('')}</select></label><button type="button" class="metric-help-trigger" data-metric-help-current aria-label="선택한 관찰 지표 설명 보기" title="선택한 관찰 지표 설명 보기">?</button></div>
    <label>비교<select data-rule-op>${Object.entries(opsComparisons).map(([op, symbol]) =>
      `<option value="${op}"${op === condition.op ? ' selected' : ''}>${symbol}</option>`).join('')}</select></label>
    <label>고정값<input data-rule-value type="number" step="any" value="${safe(condition.value == null ? '' : condition.value)}"></label>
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
    <p class="rule-create-guide">1. 이름과 조건 입력　2. 사용 여부와 알림 방식 선택　3. 반영 후 ‘규칙 적용’으로 저장</p>
    <label>규칙 설명 · 어떤 상황을 찾나요?<input name="description" maxlength="200" required value="${safe(template ? '' : rule.description || opsRuleNames[name] || name)}" placeholder="예: 짧은 시간에 요청이 많을 때"></label>
    <div class="rule-choice-grid"><label><input name="enabled" type="checkbox"${rule.enabled ? ' checked' : ''}> 이 규칙 사용 <small>새 규칙은 확인 전까지 꺼져 있습니다.</small></label>
    <label>조건이 맞으면<select name="alert"><option value="true"${rule.alert ? ' selected' : ''}>이상 알림</option><option value="false"${!rule.alert ? ' selected' : ''}>관찰만 (알림 없음)</option></select></label></div>
    <div class="inventory-tools"><label>평가 범위<select name="scope_type"><option value="default"${!rule.scope ? ' selected' : ''}>공통 시간 구간 (${safe(config.window_seconds)}초)</option><option value="time_window"${rule.scope?.type === 'time_window' ? ' selected' : ''}>규칙별 시간 구간 (초)</option><option value="last_requests"${rule.scope?.type === 'last_requests' ? ' selected' : ''}>최근 요청 N건 (1건 = 단일 요청)</option></select></label>
    <label>초 또는 요청 건수<input name="scope_value" type="number" min="1" step="1" value="${safe(rule.scope?.seconds ?? rule.scope?.count ?? config.window_seconds)}"></label></div>
    ${tree ? `<p class="hint">각 블록의 AND/OR는 바로 앞 블록과의 연결에만 적용됩니다. 왼쪽부터 계산하며, 조건 묶음은 괄호처럼 우선합니다. 하위 묶음에는 조건이 2개 이상 필요합니다.</p>${opsRuleGroupEditor(config, tree, true)}`
      : '<p class="hint">이 규칙은 복합 조건입니다. 현재 화면에서는 설명·사용·알림·평가 범위만 수정할 수 있고 조건식은 유지됩니다.</p>'}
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
  if (values.scope !== undefined) {
    if (values.scope.type === 'default') delete rule.scope;
    else {
      const key = values.scope.type === 'time_window' ? 'seconds' : 'count';
      const limit = key === 'seconds' ? 86400 : 5000;
      if (!['time_window', 'last_requests'].includes(values.scope.type) ||
          !Number.isInteger(values.scope.value) || values.scope.value < 1 || values.scope.value > limit)
        throw new Error(`평가 범위는 1~${limit} 사이의 정수여야 합니다`);
      rule.scope = {type: values.scope.type, [key]: values.scope.value};
    }
  }
  if (opsRuleConditionTree(copy, rule)) {
    const join = values.join === undefined ? ('all' in rule ? 'and' : 'or') : values.join;
    const tree = values.tree || {join, children: values.conditions};
    const condition = ({metric, op, value}) => {
      if (!Object.hasOwn(opsComparisons, op)) throw new Error('조건 비교를 확인해야 합니다');
      if (!opsMetrics(copy).includes(metric)) throw new Error('조건 지표를 확인해야 합니다');
      if (typeof value !== 'number' || !Number.isFinite(value) || Math.abs(value) > 1e12)
        throw new Error('고정값은 유효한 숫자로 입력해야 합니다');
      return {metric, op, value};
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
        return {op: item.op, args: [{metric: item.metric}, {const: item.value}]};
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
      rule.all = comparisons.map(({op, args}) => ({metric: args[0].metric, op, value: args[1].const}));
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
  const editor = `<div class="rule-start"><div><strong>새 규칙 만들기</strong></div><div class="rule-start-fields"><label>규칙 ID<input id="ops-rule-name" placeholder="비우면 자동 생성"></label><label>시작 방법<select id="ops-rule-template"><option value="__blank__">처음부터 만들기</option>${Object.keys(data.rules.rules).map((name) => `<option value="${safe(name)}">${safe(name)} 복사</option>`).join('')}</select></label><button type="button" id="ops-add-rule">규칙 만들기</button></div></div><p class="hint">현재 적용 규칙: <span id="ops-rule-current-revision">${safe(data.rules_revision || '출고 기본값')}</span> · <span id="ops-rule-changes" role="status">변경 없음</span></p>`;
  return card('규칙 설정', `${editor}${opsRuleList(data.rules, true)}<div id="ops-rule-editor"></div>
    <details class="ops-variable-panel"><summary>규칙에 쓸 지표</summary>
      ${opsVariableList(data.rules, true)}<div class="variable-choice"><button type="button" id="ops-add-derived-variable"><strong>지표로 계산하기</strong><span>예: 404 응답 수 ÷ 전체 요청 수</span></button></div><div id="ops-variable-editor"></div><p id="ops-variable-status" role="status"></p></details>
    <dialog id="ops-metric-dialog" class="metric-help-dialog" aria-label="지표 계산 도움말"><div id="ops-metric-dialog-content"></div><form method="dialog"><button type="submit">닫기</button></form></dialog>
    <form id="ops-replay" class="ops-form"><input type="hidden" name="config">
      <button type="submit" id="ops-save-rules">규칙 적용</button>
      <section id="ops-rule-apply-confirm" class="backup-warning" role="alert" hidden><strong>이 규칙을 적용할까요?</strong><p id="ops-rule-apply-changes"></p><p>확인하면 현재 적용 중인 규칙이 새 버전으로 바뀝니다. 취소하면 변경 사항은 화면에만 남습니다. 적용해도 과거 로그를 재분석하거나 실시간 감시를 시작하지 않습니다.</p><div class="backup-confirm-actions"><button type="button" id="ops-confirm-rule-apply">적용 확인</button><button type="button" id="ops-cancel-rule-apply">취소</button></div></section>
      <p id="ops-replay-status" class="save-status" role="status"></p><div id="ops-replay-result"></div></form>`);
}

function opsBindReplay(data, editRules, draft = null, activeRules = null) {
  const form = $('#ops-replay'); if (!form) return;
  const fields = form.elements;
  fields.config.value = JSON.stringify(draft || data.rules);
  const metricDialog = $('#ops-metric-dialog');
  let metricTrigger;
  metricDialog.addEventListener('close', () => metricTrigger?.focus({preventScroll:true}));
  $('#page').addEventListener('click', (event) => {
    const help = event.target.closest('[data-metric-help], [data-metric-help-current]');
    if (!help) return;
    const name = help.hasAttribute('data-metric-help-current')
      ? help.closest('[data-condition]')?.querySelector('[data-rule-metric]')?.value : help.dataset.metricHelp;
    const content = opsMetricHelp(JSON.parse(fields.config.value), name);
    if (!content) return;
    $('#ops-metric-dialog-content').innerHTML = content;
    metricTrigger = help;
    const origin = event.detail > 0 ? help.getBoundingClientRect() : null;
    metricDialog.showModal();
    if (origin && !opsMotionQuery.matches) {
      const box = metricDialog.getBoundingClientRect();
      const dx = Math.max(-12, Math.min(12, origin.left - box.left - box.width / 2));
      const dy = Math.max(-12, Math.min(12, origin.top - box.top - box.height / 2));
      opsMotionEntry(metricDialog, `translate(${dx}px,${dy}px) scale(.98)`);
    }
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
      if (editor.querySelector('form')) { status.textContent = '편집 중인 규칙을 먼저 반영하거나 취소해야 합니다'; return; }
      editor.innerHTML = opsRuleEditForm(current(), button.dataset.ruleEdit);
      editor.scrollIntoView({block: 'nearest'});
    });
    const openVariable = (name = '') => {
      if (editor.querySelector('form')) { status.textContent = '편집 중인 규칙을 먼저 반영하거나 취소해야 합니다'; return; }
      if (variableEditor.querySelector('form')) { variableStatus.textContent = '편집 중인 지표를 먼저 반영하거나 취소해야 합니다'; return; }
      variableEditor.innerHTML = opsDerivedMetricForm(current(), name);
      variableStatus.textContent = '';
      variableEditor.scrollIntoView({block: 'nearest'});
    };
    $('#ops-add-derived-variable').addEventListener('click', () => openVariable());
    $('#ops-variable-list').addEventListener('click', (event) => {
      const edit = event.target.closest('[data-variable-edit]');
      const remove = event.target.closest('[data-variable-delete]');
      if (edit) openVariable(edit.dataset.name);
      if (remove) {
        try { applyDraft(opsVariableDelete(current(), remove.dataset.variableDelete, remove.dataset.name)); variableStatus.textContent = '변수 삭제를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.'; }
        catch (error) { variableStatus.textContent = error.message; }
      }
    });
    const updateVariablePreview = () => {
      const variableForm = variableEditor.querySelector('form');
      if (!variableForm) return;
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
        feedback.textContent = '';
        feedback.dataset.invalid = 'false';
        variableForm.querySelector('[data-variable-preview]').textContent = '계산식을 완성하면 여기에서 확인할 수 있습니다.';
      }
    };
    variableEditor.addEventListener('input', (event) => { invalidate(); event.target.removeAttribute('aria-invalid'); const message = variableEditor.querySelector('.rule-edit-actions + [role=status]'); if (message) message.textContent = ''; updateVariablePreview(); });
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
      let invalidField = variableForm.elements.variable_name;
      try {
        const name = variableForm.dataset.name || variableForm.elements.variable_name.value.trim();
        if (!variableForm.dataset.name && Object.hasOwn(current().derived_metrics, name))
          throw new Error('이미 사용 중인 계산 지표 이름입니다');
        opsVariableName(current(), name, 'derived_metrics');
        invalidField = variableForm.elements.formula;
        const next = opsDerivedMetricUpdate(current(), name,
          opsParseFormula(variableForm.elements.formula.value, current(), name));
        applyDraft(next); variableEditor.innerHTML = '';
        variableStatus.textContent = '변수를 변경사항에 반영했습니다. 규칙 적용을 확인해야 저장됩니다.';
      } catch (error) { variableForm.querySelector('.rule-edit-actions + [role=status]').textContent = error.message; invalidField.setAttribute('aria-invalid', 'true'); invalidField.focus(); }
    });
    editor.addEventListener('input', () => { invalidate(); const message = editor.querySelector('[role=status]'); if (message) message.textContent = ''; });
    editor.addEventListener('change', (event) => {
      invalidate();

      if (event.target.matches('[data-rule-metric]')) {
        const row = event.target.closest('[data-condition]');
        const value = row.querySelector('[data-rule-value]').value.trim();
        row.outerHTML = opsRuleConditionEditor(current(), {metric: event.target.value,
          op: row.querySelector('[data-rule-op]').value, value: value ? Number(value) : null});
      }
    });
    editor.addEventListener('click', (event) => {
      if (event.target.matches('[data-cancel-rule]')) editor.innerHTML = '';
      if (event.target.matches('[data-add-condition]')) {
        const list = event.target.closest('[data-rule-group]').querySelector(':scope > [data-group-children]');
        if (editor.querySelectorAll('[data-condition]').length >= 16) { editor.querySelector('[role=status]').textContent = '조건은 최대 16개입니다'; return; }
        const config = current();
        list.insertAdjacentHTML('beforeend', opsRuleBlockEditor(config, {op: 'gt', value: 0, link: 'and'}, 'and', !list.children.length));
        const added = list.lastElementChild;
        added?.querySelector('[data-rule-metric]')?.focus();
        if (event.detail > 0) opsMotionEntry(added);
        invalidate(); editor.querySelector('[role=status]').textContent = '';
      }
      if (event.target.matches('[data-add-group]')) {
        if (editor.querySelectorAll('[data-condition]').length >= 16) { editor.querySelector('[role=status]').textContent = '조건은 최대 16개입니다'; return; }
        const group = event.target.closest('[data-rule-group]');
        let depth = 0;
        for (let parent = group; parent; parent = parent.parentElement.closest('[data-rule-group]')) depth++;
        if (depth >= 8) { editor.querySelector('[role=status]').textContent = '묶음은 8단계 이하로 구성해야 합니다'; return; }
        const config = current();
        const list = group.querySelector(':scope > [data-group-children]');
        list.insertAdjacentHTML('beforeend', opsRuleBlockEditor(config,
          {join: 'and', link: 'and', children: [{op: 'gt', value: 0}]}, 'and', !list.children.length));
        const added = list.lastElementChild;
        added?.querySelector('[data-rule-metric]')?.focus();
        if (event.detail > 0) opsMotionEntry(added);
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
          op: row.querySelector('[data-rule-op]').value,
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
          alert: editForm.elements.alert.value === 'true', tree: root ? readGroup(root) : undefined,
          scope: {type: editForm.elements.scope_type.value, value: Number(editForm.elements.scope_value.value)}
        });
        applyDraft(next); editor.innerHTML = '';
        if (editForm.dataset.newRule === 'true') $('#ops-rule-name').value = '';
        status.textContent = '화면에 변경사항을 반영했습니다. 규칙 적용을 확인해야 저장됩니다.';
      } catch (error) { editForm.querySelector('[role=status]').textContent = error.message; }
    });
    $('#ops-add-rule').addEventListener('click', () => {
      try {
        if (editor.querySelector('form') || variableEditor.querySelector('form')) throw new Error('편집 중인 규칙·변수를 먼저 반영하거나 취소해야 합니다');
        let name = $('#ops-rule-name').value.trim();
        if (!name) { let index = 1; while (Object.hasOwn(current().rules, `rule_${index}`)) index++; name = `rule_${index}`; $('#ops-rule-name').value = name; }
        const template = $('#ops-rule-template').value;
        const next = opsRuleEditorAdd(current(), name, template);
        editor.innerHTML = opsRuleEditForm(next, name, template);
        editor.scrollIntoView({block:'start'}); editor.querySelector('[name=description]')?.focus();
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
    confirmButton.textContent = '적용 중';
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
      confirmButton.textContent = '적용 확인';
      editing.forEach((element) => { element.inert = false; });
    }
  });
}

function opsScanForm(user) {
  if (user.role !== 'admin') return '<p class="hint">검사 설정 확인·승인·실행은 관리자만 할 수 있습니다.</p>';
  return `<form id="ops-scan" class="ops-form"><label>검사 방식<select name="engine"><option value="configured">설정 기반 GET (기존)</option><option value="artex">ARTEX Worker</option></select></label><label>ARTEX 모델 호출 상한<input name="max_llm_calls" type="number" min="1" max="1000" value="20"></label><label>검사 대상 설정 JSON<input type="file" accept=".json"><textarea name="config" rows="12" required placeholder="로컬 대상 설정 JSON을 선택하거나 붙여 넣으세요"></textarea></label><p class="hint">인증값은 입력하지 않습니다. 인증 환경변수 이름은 AP_EYE_TARGET_로 시작해야 하며 서버를 켤 때 설정해야 합니다. 로컬 GET은 최대 200회입니다. 설정 기반 GET은 60초, ARTEX는 준비 시간을 포함해 최대 900초까지 승인할 수 있습니다. 실제 기한은 설정 JSON을 따릅니다. 설정 기반 GET은 AI를 호출하지 않습니다. ARTEX는 서버에 설정한 AI를 사용합니다. 미리보기에서 모델과 외부 API 사용 여부를 확인하세요. 계정 신원과 접근 정책은 운영자가 확인해야 합니다.</p><button type="submit">허용 범위 미리보기</button><div id="ops-scan-preview"></div><label><input type="checkbox" id="ops-approve"> 표시된 대상·경로·객체·계정·정책·요청 한도를 확인하고 이번 검사를 승인합니다</label><button type="button" id="ops-run-scan" disabled>승인한 읽기 검사 실행</button><p id="ops-scan-status" class="save-status" role="status"></p></form>`;
}

function opsScanPreview(preview) {
  const warnings = (preview.warnings || []).map((message) => `<li>${safe(message)}</li>`).join('');
  const model = preview.model;
  const modelNote = model ? `<p>AI: ${safe(model.provider)} / ${safe(model.model)} · ${model.external_api ? '외부 API: 승인 후 작업 지시와 도구 응답이 모델 제공자에게 전송됩니다.' : '로컬 모델'}</p>` : '';
  return modelNote + (warnings ? `<div role="alert"><strong>쿼리 보존 설정 확인</strong><ul>${warnings}</ul></div>` : '') + opsJson(preview);
}

function opsBindScan(user) {
  const form = $('#ops-scan'); if (!form) return;
  const config = form.elements.config;
  const approve = $('#ops-approve'); const run = $('#ops-run-scan');
  const status = $('#ops-scan-status');
  let plan = null;
  form.addEventListener('input', (event) => { if (event.target === approve) return; plan = null; approve.checked = false; run.disabled = true; $('#ops-scan-preview').innerHTML = ''; });
  form.querySelector('[type=file]').addEventListener('change', async (event) => {
    try { await opsLoadFile(event.target, config); } catch (error) { status.textContent = error.message; }
  });
  approve.addEventListener('change', () => { run.disabled = !plan || !approve.checked; });
  form.addEventListener('submit', async (event) => {
    event.preventDefault(); plan = null; run.disabled = true; approve.checked = false;
    delete status.dataset.runId;
    try {
      const preview = await opsPost('/api/scans/preview', { config: JSON.parse(config.value), engine: form.elements.engine.value, max_llm_calls: Number(form.elements.max_llm_calls.value) });
      $('#ops-scan-preview').innerHTML = opsScanPreview(preview);
      if (preview.accounts.every((account) => account.configured)) { plan = preview.plan_id; status.textContent = '위 범위를 확인한 뒤 승인하세요'; }
      else { status.textContent = '인증 환경변수가 설정되지 않았습니다. 서버에 설정한 뒤 다시 확인하세요'; }
    } catch (error) { status.textContent = error.message; }
  });
  run.addEventListener('click', async () => {
    if (!plan || !approve.checked) return;
    const id = plan; plan = null; run.disabled = true;
    const list = opsScanList; list?.begin(id);
    status.textContent = '검사 중입니다. 같은 승인을 재사용할 수 없습니다.';
    try {
      const accepted = await opsPost('/api/scans/run', {plan_id:id, approved:true, background:true});
      const result = await list.follow(id, accepted);
      if (!result.result) throw new Error(result.error || '검사를 완료하지 못했습니다');
      status.textContent = `검사 완료 · 실제 GET ${result.result.requests_sent}회. 아래 결과 목록에 반영했습니다.`;
    }
    catch (error) { status.textContent = error.message + '. 범위 미리보기부터 다시 확인하세요.'; }
    finally { await list?.finish(id); }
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
    status.textContent = '현재 규칙을 백업하는 중';
    try {
      const saved = await opsPost('/api/analyzers/backups', {rules_revision: data.rules_revision});
      cancelDelete();
      $('#ops-backups-list').innerHTML = opsBackupRows((await api('/api/analyzers/backups')).backups);
      status.textContent = `${saved.filename} 백업을 서버에 저장했어요.`;
      const download = [...$('#ops-backups-list').querySelectorAll('a[download]')]
        .find(link => link.download === saved.filename);
      if (download) {
        restore.hidden = false;
        $('#ops-open-restore').setAttribute('aria-expanded', 'true');
        opsHighlight(download.closest('.backup-row'));
      }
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

const OPS_ML_MODELS = '/api/analyzers/ml-models';
const OPS_ML_MODEL_MAX_BYTES = 6_000_000;
const OPS_ML_PAGE = 50;

async function opsRequest(url, method) {
  const response = await fetch(url, { method });
  if (response.status === 401) { location.href = '/login'; throw new Error('로그인이 필요합니다'); }
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error), { status: response.status });
  return result;
}

function opsMlModelScope(model) {
  return model.api_id === opsMlPlaceholderApi ? `공유 · 모든 API에 적용 (${model.api_id})` : `API 전용 · ${model.api_id}`;
}

function opsMlTrainedLabel(model) {
  const n = model.trained_windows;
  if (model.unit === 'request') return `학습 요청 표본 ${n}개`;
  if (model.unit === 'window') return `학습 구간 ${n}개 (예전 시간 구간 모델)`;
  return `학습 표본 ${n}개 (단위 기록 없음)`;
}

function opsMlModelRows(view) {
  if (!view.models.length) return '<p class="hint" id="ml-models-empty">업로드한 모델이 없어요. 모델을 활성화하기 전까지는 ML 점수를 계산하지 않고 보류합니다(기본 모델 없음).</p>';
  return `<div class="rule-list">${view.models.map((model) => `<div class="rule-row ml-model-row${model.active ? ' is-active' : ''}" data-ml-model-row="${safe(model.id)}"><div><strong class="ml-model-name">${safe(model.name)}</strong>${model.active ? ' <span class="ml-model-active">사용 중</span>' : ''}<p>${safe(model.detector_name)} · ${safe(opsMlModelScope(model))}</p><p>특징 순서: ${safe((model.features || []).join(', '))} · ${safe(opsMlTrainedLabel(model))} · 임계값 ${safe(opsMlNumber(model.threshold))} (${model.threshold_validated ? '검증 표시됨' : '미검증'})</p><p>${safe(kst(model.at))} · ${safe(model.username)} · ID ${safe(String(model.id).slice(0, 8))}</p></div><div class="rule-row-actions"><button type="button" data-ml-activate="${safe(model.id)}"${model.active ? ' disabled' : ''}>활성화</button><button type="button" data-ml-delete="${safe(model.id)}"${model.active ? ' disabled title="사용 중인 모델은 삭제할 수 없어요"' : ''}>삭제</button></div></div>`).join('')}</div>`;
}

async function renderMlModels(user) {
  if (user.role !== 'admin') { $('#page').textContent = '관리자만 ML 모델을 관리할 수 있어요.'; return; }
  $('#page-title').textContent = 'ML 모델 관리';
  $('#page').innerHTML = card('ML 모델 관리', `<p class="hint">관리자가 학습·검증한 skops 모델 파일(.skops, 최대 6MB)을 이름과 함께 보관하고, 하나를 골라 활성화합니다. 활성화한 모델은 <strong>다음 평가부터</strong>만 쓰이고 과거 결과와 규칙은 바뀌지 않아요. 활성 모델이 없으면 ML 점수를 계산하지 않고 보류합니다. 요청 단위 특징 모델만 활성화할 수 있습니다. 임계값은 검증되지 않았고 BOLA 판정이 아닙니다.</p>
    <p id="ml-models-status" role="status"></p>
    <p id="ml-models-current"></p>
    <section id="ml-models-confirm" class="backup-warning" role="alert" hidden><strong id="ml-models-confirm-title"></strong><p id="ml-models-confirm-name"></p><p id="ml-models-confirm-body"></p><div class="backup-confirm-actions"><button type="button" id="ml-models-confirm-ok">확인</button><button type="button" id="ml-models-confirm-cancel">취소</button></div></section>
    <h3>모델 올리기</h3>
    <form id="ml-models-upload" class="ml-upload"><label>모델 이름<input id="ml-models-name" maxlength="100" required autocomplete="off"></label><label>탐지기<select id="ml-models-detector"><option value="iforest">iforest</option><option value="hbos">hbos</option><option value="ocsvm">ocsvm</option><option value="pca">pca</option><option value="copod">copod</option><option value="ecod">ecod</option><option value="gmm">gmm</option><option value="inne">inne</option><option value="kpca">kpca</option><option value="loda">loda</option><option value="mcd">mcd</option><option value="qmcd">qmcd</option><option value="rgraph">rgraph</option><option value="cblof">cblof</option></select></label>
      <div id="ml-models-dropzone" class="backup-dropzone"><strong>모델 파일을 여기에 끌어다 놓기</strong><span>또는</span><button type="button" id="ml-models-select">파일 선택하기</button><input type="file" id="ml-models-file" class="sr-only" accept=".skops,.joblib,application/octet-stream"><span id="ml-models-file-name" role="status">선택한 파일 없음</span></div>
      <button type="submit" id="ml-models-submit" disabled>올리기</button><p class="hint">올리기만 해서는 활성화되지 않아요. 파일 확장자는 검증 수단이 아니며 서버가 내용을 검사합니다.</p></form>
    <h3>보관된 모델</h3><div id="ml-models-list"></div>
    <div class="backup-actions"><button type="button" id="ml-models-prev" disabled>이전</button><button type="button" id="ml-models-next" disabled>다음</button><button type="button" id="ml-models-default" hidden>활성 모델 해제</button></div>`, {wide: true});
  const status = $('#ml-models-status');
  const confirmBox = $('#ml-models-confirm');
  let view = {models: [], active_model_id: null, active_revision: null, next_offset: null};
  let offset = 0;
  let busy = false;
  let pending = null;
  let selectedFile = null;
  const say = (text) => { status.textContent = text; };
  const cancel = () => { pending = null; confirmBox.hidden = true; };
  const load = async (at = offset) => {
    view = await api(`${OPS_ML_MODELS}?limit=${OPS_ML_PAGE}&offset=${at}`);
    offset = at;
    $('#ml-models-list').innerHTML = opsMlModelRows(view);
    const active = view.models.find((model) => model.id === view.active_model_id);
    $('#ml-models-current').textContent = view.active_model_id
      ? `현재 사용 중: ${active ? active.name : '다른 쪽 목록의 모델'} (ID ${view.active_model_id.slice(0, 8)})`
      : '현재 사용 중: 활성 모델 없음 (ML 보류)';
    $('#ml-models-prev').disabled = offset === 0;
    $('#ml-models-next').disabled = view.next_offset === null;
    $('#ml-models-default').hidden = view.active_model_id === null;
  };
  const guarded = async (work, after) => {
    if (busy) return;
    busy = true;
    const previousActive = view.active_model_id;
    document.querySelectorAll('#page button').forEach((button) => { button.dataset.wasDisabled = button.disabled ? '1' : ''; button.disabled = true; });
    try { await work(); }
    catch (error) {
      if (error.status === 409) { try { await load(); } catch (_) {} say(`${error.message} 목록을 새로 불러왔어요. 확인한 뒤 다시 시도하세요.`); }
      else say(error.message);
    } finally {
      document.querySelectorAll('#page button[data-was-disabled]').forEach((button) => {
        button.disabled = button.dataset.wasDisabled === '1';
        delete button.dataset.wasDisabled;
      });
      await load().catch(() => {});  // restores per-row disabled states from the server's truth
      if (previousActive !== view.active_model_id)
        opsHighlight($('#ml-models-list .ml-model-row.is-active') || $('#ml-models-current'));
      $('#ml-models-submit').disabled = !selectedFile;
      busy = false;
      if (after) after();
    }
  };
  const ask = (title, name, body, run) => {
    pending = run;
    $('#ml-models-confirm-title').textContent = title;
    $('#ml-models-confirm-name').textContent = name;
    $('#ml-models-confirm-body').textContent = body;
    confirmBox.hidden = false;
    say('');
    confirmBox.scrollIntoView({block: 'center'});
  };
  const selectFile = (file) => {
    selectedFile = file || null;
    $('#ml-models-file-name').textContent = selectedFile ? selectedFile.name : '선택한 파일 없음';
    $('#ml-models-submit').disabled = !selectedFile;
    if (selectedFile && !$('#ml-models-name').value) $('#ml-models-name').value = selectedFile.name.replace(/\.[^.]*$/, '').slice(0, 100);
    say(selectedFile && selectedFile.size > OPS_ML_MODEL_MAX_BYTES ? '6MB 이하의 모델 파일을 선택하세요' : '');
  };
  const readBase64 = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('모델 파일을 읽을 수 없어요'));
    reader.onload = () => { const text = String(reader.result); resolve(text.slice(text.indexOf(',') + 1)); };
    reader.readAsDataURL(file);
  });
  const dropzone = $('#ml-models-dropzone');
  $('#ml-models-select').addEventListener('click', () => $('#ml-models-file').click());
  $('#ml-models-file').addEventListener('change', (event) => selectFile(event.target.files[0]));
  for (const name of ['dragenter', 'dragover']) dropzone.addEventListener(name, (event) => { event.preventDefault(); dropzone.classList.add('is-dragging'); });
  dropzone.addEventListener('dragleave', (event) => { if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove('is-dragging'); });
  dropzone.addEventListener('drop', (event) => { event.preventDefault(); dropzone.classList.remove('is-dragging'); selectFile(event.dataTransfer?.files?.[0]); });
  $('#ml-models-upload').addEventListener('submit', (event) => {
    event.preventDefault();
    if (!selectedFile) return;
    const name = $('#ml-models-name').value;
    if (!name.trim()) { say('모델 이름을 입력하세요'); return; }
    if (selectedFile.size > OPS_ML_MODEL_MAX_BYTES) { say('6MB 이하의 모델 파일을 선택하세요'); return; }
    guarded(async () => {
      say('선택한 모델 파일을 읽는 중');
      const bundle = await readBase64(selectedFile);
      say('모델을 서버에 보내고 확인을 기다리는 중');
      const saved = await opsPost(OPS_ML_MODELS, {name, detector_name: $('#ml-models-detector').value, bundle_b64: bundle});
      await load(0);
      if (!view.models.some((model) => model.id === saved.model.id)) throw new Error('올린 모델을 목록에서 확인하지 못했어요. 새로고침해 확인하세요');
      say(`“${saved.model.name}” 모델을 보관했어요. 아직 활성화되지 않았어요.`);
      selectedFile = null;
      $('#ml-models-name').value = '';
      $('#ml-models-file').value = '';
      $('#ml-models-file-name').textContent = '선택한 파일 없음';
    });
  });
  $('#ml-models-list').addEventListener('click', (event) => {
    if (busy) return;
    const activate = event.target.closest('[data-ml-activate]');
    const remove = event.target.closest('[data-ml-delete]');
    const button = activate || remove;
    if (!button || button.disabled) return;
    const model = view.models.find((item) => item.id === (activate ? button.dataset.mlActivate : button.dataset.mlDelete));
    if (!model) return;
    if (activate) {
      ask('이 모델을 활성화할까요?', `${model.name} · ${model.detector_name} · ${opsMlModelScope(model)}`,
        '다음 평가부터 이 모델이 쓰여요. 이미 저장된 과거 결과와 규칙은 바뀌지 않아요.', async () => {
          const result = await opsPost(`${OPS_ML_MODELS}/${encodeURIComponent(model.id)}/activate`, {active_revision: view.active_revision});
          await load();
          if (view.active_model_id !== model.id || view.active_revision !== result.active_revision) throw new Error('활성화 결과를 목록에서 확인하지 못했어요');
          say(`“${model.name}” 모델을 활성화했어요. 다음 평가부터 적용됩니다.`);
        });
    } else {
      ask('이 모델을 삭제할까요?', `${model.name} · ID ${String(model.id).slice(0, 8)}`,
        '보관된 모델 파일이 삭제되며 되돌릴 수 없어요. 사용 중인 모델은 삭제할 수 없어요.', async () => {
          await opsRequest(`${OPS_ML_MODELS}/${encodeURIComponent(model.id)}`, 'DELETE');
          await load();
          if (view.models.some((item) => item.id === model.id)) throw new Error('삭제 결과를 목록에서 확인하지 못했어요');
          say(`“${model.name}” 모델을 삭제했어요.`);
        });
    }
  });
  $('#ml-models-default').addEventListener('click', () => {
    if (busy) return;
    ask('활성 모델을 해제할까요?', '업로드한 모델은 삭제되지 않아요', '다음 평가부터 ML 점수를 계산하지 않고 보류해요. 과거 결과는 바뀌지 않아요.', async () => {
      await opsPost(`${OPS_ML_MODELS}/default`, {active_revision: view.active_revision});
      await load();
      if (view.active_model_id !== null) throw new Error('모델 해제 결과를 확인하지 못했어요');
      say('활성 모델을 해제했어요. 다음 평가부터 적용됩니다.');
    });
  });
  $('#ml-models-confirm-cancel').addEventListener('click', cancel);
  $('#ml-models-confirm-ok').addEventListener('click', () => {
    const run = pending;
    const action = $('#ml-models-confirm-title').textContent;
    cancel();
    if (run) {
      say(action.includes('해제') ? '활성 모델을 해제하는 중' : action.includes('삭제') ? '모델을 삭제하는 중' : '선택한 모델을 활성화하는 중');
      guarded(run);
    }
  });
  $('#ml-models-prev').addEventListener('click', () => guarded(() => load(Math.max(0, offset - OPS_ML_PAGE))));
  $('#ml-models-next').addEventListener('click', () => { if (view.next_offset !== null) guarded(() => load(view.next_offset)); });
  await load(0);
}

function opsTakeBackupDraft(data) {
  const raw = sessionStorage.getItem('ops-rule-backup-draft');
  if (!raw) return {draft: null, notice: '', sourceName: '', activeRules: null};
  sessionStorage.removeItem('ops-rule-backup-draft');
  try {
    const imported = JSON.parse(raw);
    if (imported.rules_revision !== data.rules_revision)
      return {draft: null, notice: '규칙 버전이 바뀌어 백업을 불러오지 않았습니다. 백업 관리에서 다시 선택해야 합니다.'};
    if (!imported.config || !imported.config.rules)
      throw new Error('invalid draft');
    return {draft: imported.config, notice: '', sourceName: imported.source_name || '선택한 백업',
      activeRules: imported.active_config || data.rules};
  } catch { return {draft: null, notice: '백업을 읽지 못했습니다. 백업 관리에서 다시 선택해야 합니다.'}; }
}

// Investigation layout adapted from the Astryx table-filter/detail-panel pattern.
// Visual audit follows Unslop by Damir Sokolovsky, CC BY 4.0 (https://heydamir.design/unslop).
const opsResultFileLimit = 10 * 1024 * 1024;

function opsResultFileRedact(value, depth = 0) {
  if (depth > 40) throw new Error('결과의 중첩 깊이가 너무 큽니다');
  if (typeof value === 'string') return value
    .replace(/\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi, '$1 [가림]')
    .replace(/([?&](?:access_token|refresh_token|token|api_key|apikey|password|secret)=)[^&#\s]*/gi, '$1[가림]')
    .replace(/((?:authorization|cookie|set-cookie|x-api-key)\s*[:=]\s*)[^\r\n]+/gi, '$1[가림]');
  if (Array.isArray(value)) return value.map(item => opsResultFileRedact(item, depth + 1));
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => {
    if (['__proto__', 'constructor', 'prototype'].includes(key)) throw new Error('허용되지 않는 파일 항목입니다');
    const secret = /^(?:authorization|proxy-authorization|cookie|set-cookie|.*password|.*passwd|.*secret|.*token|api[_-]?key|x-api-key)$/i.test(key);
    // "authorization" also names a structured verdict basis, not an HTTP credential.
    const verdictBasis = key === 'authorization' && item && typeof item === 'object' && typeof item.state === 'string';
    return [key, secret && !verdictBasis ? '[가림]' : opsResultFileRedact(item, depth + 1)];
  }));
  return value;
}

function opsResultFileValidate(value) {
  const object = item => item !== null && typeof item === 'object' && !Array.isArray(item);
  const fail = message => { throw new Error(message); };
  if (!object(value) || value.format !== 'ap-eye-analysis-results') fail('AP-EYE 분석 결과 파일이 아닙니다');
  if (value.version !== 1) fail('지원하지 않는 결과 파일 버전입니다');
  if (typeof value.exported_at !== 'string' || !Number.isFinite(Date.parse(value.exported_at))) fail('저장 시각을 확인할 수 없습니다');
  if (!Array.isArray(value.analyses) || !value.analyses.length || value.analyses.length > 500) fail('요청은 1~500건이어야 합니다');
  if (!object(value.stage2) || !object(value.history)) fail('분석 결과와 이력 구조가 올바르지 않습니다');
  const ids = new Set();
  for (const row of value.analyses) {
    if (!object(row) || typeof row.id !== 'string' || !row.id || ids.has(row.id) || !object(row.payload)
        || ['__proto__','constructor','prototype'].includes(row.id)) fail('요청 ID 또는 요청 구조가 올바르지 않습니다');
    ids.add(row.id);
    if (typeof row.at !== 'string' || !Number.isFinite(Date.parse(row.at))) fail('요청 저장 시각이 올바르지 않습니다');
    if (!Object.hasOwn(value.stage2, row.id) || !Array.isArray(value.history[row.id])) fail('요청에 연결된 결과 또는 이력이 빠져 있습니다');
  }
  let attempts = 0;
  for (const [id, list] of Object.entries(value.history)) {
    if (!ids.has(id) || !Array.isArray(list) || (attempts += list.length) > 2000) fail('실행 이력의 연결 또는 건수를 확인하세요');
  }
  const jobValid = (job, id) => {
    if (job === null) return;
    if (!object(job) || typeof job.state !== 'string') fail('2차 분석 실행 상태가 올바르지 않습니다');
    if (job.analysis_id != null && job.analysis_id !== id) fail('실행 이력이 다른 요청에 연결되어 있습니다');
    if (job.session != null && (!object(job.session) || !Array.isArray(job.session.events) || job.session.events.some(e => !object(e)))) fail('세션 기록 형식이 올바르지 않습니다');
    if (job.result != null && !object(job.result)) fail('2차 결과 형식이 올바르지 않습니다');
    const analysis = job.result?.analysis;
    if (analysis != null && (!object(analysis) || (analysis.evidence != null && (!Array.isArray(analysis.evidence) || analysis.evidence.some(e => !object(e))))
        || (analysis.basis != null && (!object(analysis.basis) || Object.values(analysis.basis).some(b => !object(b)))))) fail('판정 근거 형식이 올바르지 않습니다');
  };
  for (const [id, job] of Object.entries(value.stage2)) { if (!ids.has(id)) fail('연결되지 않은 분석 결과입니다'); jobValid(job, id); }
  for (const [id, list] of Object.entries(value.history)) for (const job of list) { if (!job) fail('실행 이력이 비어 있습니다'); jobValid(job, id); }
  // Reject dangerous keys and limit nesting even when the file did not originate here.
  return opsResultFileRedact(value);
}

function opsResultFileBuild(rows, stage2, history, selected) {
  const file = opsResultFileRedact({format:'ap-eye-analysis-results', version:1, exported_at:new Date().toISOString(),
    selected_id:selected, source_note:'저장된 분석 결과 / 세션은 가명 처리 요약 / ES 원본은 별도 연결 필요',
    analyses:structuredClone(rows), stage2:Object.fromEntries(rows.map(row => [row.id, structuredClone(stage2[row.id] ?? null)])),
    history:Object.fromEntries(rows.map(row => [row.id, structuredClone(history[row.id] || [])]))});
  return opsResultFileValidate(file);
}

async function opsResultFileRead(file) {
  if (!file || file.size > opsResultFileLimit) throw new Error('10 MB 이하의 JSON 파일을 선택하세요');
  let value;
  try { value = JSON.parse(await file.text()); }
  catch (cause) { throw new Error('JSON 파일을 읽지 못했습니다. 파일 내용을 확인하세요', {cause}); }
  return opsResultFileValidate(value);
}

function opsResultFileHistory(jobs) {
  if (!jobs) return '';
  return `<section class="iv-file-history"><h3>저장된 실행 이력</h3>${jobs.length ? jobs.map(job => `<details><summary>${safe(kst(job.saved_at))} / ${safe(opsInvestigationStatus(job).label)} / ${safe(job.attempt ?? '미기록')}회차</summary><p>${safe(job.result?.analysis?.reason || job.reason || '설명 기록 없음')}</p>${opsJson({result:job.result, session:job.session, analyzer_version:job.analyzer_version, input_digest:job.input_digest})}</details>`).join('') : '<p>저장된 실행 이력이 없습니다.</p>'}</section>`;
}

function opsInvestigationStatus(job) {
  if (!job) return {key:'not_run', label:'2차 판정 없음', tone:'neutral'};
  if (job.state === 'pending') return {key:'pending', label:'분석 대기', tone:'info'};
  if (job.state === 'running') return {key:'busy', label:'분석 중', tone:'info'};
  if (job.state === 'completed' && job.result?.status === 'ok') {
    const decision = job.result.analysis?.decision;
    if (['정상', 'BOLA', '보류'].includes(decision))
      return {key:decision, label:decision, tone:decision === 'BOLA' ? 'danger' : decision === '정상' ? 'good' : 'hold'};
    if (Object.hasOwn(opsStage2Decisions, decision))
      return {key:'legacy', label:opsStage2Decisions[decision], tone:'neutral'};
  }
  if (['failed', 'interrupted', 'superseded'].includes(job.state) || ['error', 'unavailable'].includes(job.result?.status))
    return {key:'error', label:job.state === 'interrupted' ? '재시도 필요' : '분석 오류', tone:'danger'};
  if (job.state === 'skipped') return {key:'skipped', label:'2차 생략', tone:'neutral'};
  if (job.state === 'held' && job.reason === 'decision_disagreement')
    return {key:'disagreement', label:'판정 불일치', tone:'hold'};
  return {key:'not_run', label:job.state === 'held' ? '입력 부족' : '미실행', tone:'neutral'};
}

// #312: why the first stage passed a window without a stage-2 model call.
const opsSkipReasons = {
  prefilter_drop: '규칙 사전 필터가 읽기 BOLA가 될 수 없는 요청으로 걸렀습니다 (GET 아님, 2xx 아님, 공개·본인 경로, 객체 데이터 없음).',
  jev_normal: 'Jev가 정상으로 분류했습니다.',
  both_clear: '규칙과 ML 모두 신호가 없었습니다.',
};
function opsSkipReason(row) {
  const why = opsSkipReasons[row?.payload?.routing?.reason] || '1차 선별에서 의심 신호가 없었습니다.';
  return `${why} 1차에서 의심 신호가 없어 2차 분석을 생략했습니다. LLM이 정상으로 판정한 것은 아닙니다.`;
}

function opsInvestigationAnchor(job) {
  return (Array.isArray(job?.session?.events) ? job.session.events : []).find(e => e.anchor || (Number.isInteger(job.session.anchor_seq) && e.seq === job.session.anchor_seq));
}

function opsInvestigationTime(row, job) {
  return row.payload.start || row.payload.result?.start || job?.session?.start || row.at;
}

function opsInvestigationEndpoint(row, job) {
  const event = opsInvestigationAnchor(job);
  return event?.path ? `${event.method || '요청'} ${event.path}` : row.payload.result?.api_id || row.payload.api_id || 'API 미확인';
}

function opsInvestigationReplay(row) {
  return row.payload.origin === 'manual_replay' && (Boolean(row.payload.gold_truth)
    || row.payload.result?.analyzer === 'issue214-gold-replay');
}

function opsInvestigationCase(row) {
  const match = opsInvestigationReplay(row) && /^#(\d+)\s/.exec(row.payload.result?.api_id || '');
  return match ? `사례 #${match[1]}` : '';
}

function opsInvestigationFirst(row, route) {
  if (opsInvestigationReplay(row)) return '평가용 재생';
  if (row.payload.result?.status === 'disabled') return '관측 전용';
  const routing = row.payload.routing;
  if (route?.requestScreened) return '요청 선별';
  if (routing?.state === 'suspect') return routing.reason === 'ml_hit' ? 'ML 선별' : '규칙 선별';
  if (routing?.state === 'no_signal') return '신호 없음';
  if (routing?.state === 'insufficient') return '자료 부족';
  if (row.payload.result?.alert === true) return '규칙 신호';
  if (row.payload.result?.alert === false) return '신호 없음';
  return '기록 확인 필요';
}

function opsInvestigationBadge(status) {
  return `<span class="iv-badge iv-${safe(status.tone)}"><span aria-hidden="true"></span>${safe(status.label)}</span>`;
}

function opsInvestigationEvidenceLabel(ref) {
  const labels = {
    'ev:observation:1': '분석 대상으로 고른 이유',
    'ev:observation:2': 'ML 분석에서 전달한 신호',
    'ev:jev:1': 'Jev 선별 기록',
    'ev:session:flow': '세션 요청 흐름',
    'ev:session:relations': '세션 이벤트 간 연결',
    'ev:session:authorization': '조회 권한과 공유 정책',
    'ev:session:identity': '요청자 인증과 신원',
    'ev:session:object': '조회 대상 객체',
    'ev:session:access': '응답 반환과 차단',
  };
  if (Object.hasOwn(labels, ref)) return labels[ref];
  const kind = /^ev:(identity|object|authorization|access|observation):/.exec(String(ref || ''))?.[1];
  return {identity:'요청자 인증과 신원', object:'조회 대상과 소유자 정보', authorization:'조회 권한과 공유 정책',
    access:'응답 반환과 차단', observation:'추가 관측 정보'}[kind] || '기타 판정 근거';
}

function opsInvestigationSession(job) {
  const session = job?.session;
  const events = Array.isArray(session?.events) ? session.events : [];
  if (!events.length) return '<p class="iv-empty-note">연결된 세션 기록이 없습니다. 이벤트 흐름을 추정해 표시하지 않습니다.</p>';
  const phases = {recon:'탐색', auth:'인증', object:'객체 조회', other:'기타'};
  const sorted = [...events].sort((a, b) => (Number(a.t) || 0) - (Number(b.t) || 0) || (Number(a.seq) || 0) - (Number(b.seq) || 0));
  const anchorEvent = opsInvestigationAnchor(job);
  return `<p class="iv-section-note">ES 조회 후 가명 처리한 요약 / ${safe(events.length)}건 표시 / ${safe(session.counts?.total ?? events.length)}건 수집${session.omitted?.length ? ' / 일부 내용 축약됨' : ''}</p>
    <ol class="iv-events">${sorted.map(event => {
      const anchor = event === anchorEvent;
      const ms = Date.parse(session.start) + Number(event.t) * 1000;
      const time = Number.isFinite(ms) ? kst(new Date(ms).toISOString()).split(' ').slice(-1)[0] : `+${Number(event.t) || 0}초`;
      const status = Number(event.status);
      return `<li class="iv-event${anchor ? ' iv-event-anchor' : ''}" ${anchor ? 'id="iv-anchor-event" tabindex="-1"' : ''}>
        <div class="iv-event-axis"><time>${safe(time)}</time><span class="iv-event-node" aria-hidden="true"></span></div>
        <div class="iv-event-content"><div class="iv-event-top"><span>${safe(phases[event.phase] || '분류 미확인')}</span>${anchor ? '<strong>판정 대상 요청</strong>' : ''}<span class="iv-http${status >= 400 ? ' iv-http-block' : ''}">HTTP ${safe(event.status ?? '미기록')}</span></div>
        <code>${safe(event.method || '')} ${safe(event.path || '경로 미기록')}</code>
        <p>${safe(event.actor || (event.auth === 'none' ? '인증 정보 없음' : '요청자 미확인'))}${event.object ? ` → 객체 ${safe(event.object)}` : ''}${event.resp?.bytes !== undefined ? ` / 응답 ${safe(event.resp.bytes)} B` : ''}</p>
        <details><summary>이 이벤트의 수집 근거</summary>${opsJson(event)}</details></div></li>`;
    }).join('')}</ol>`;
}

const opsBasisLabels = {
  confirmed: '확인됨', anonymous: '인증 정보 없음', unknown: '미확인', conflicting: '근거 충돌',
  allowed: '조회 허용', denied: '조회 금지', returned: '내용 반환', blocked: '접근 차단',
};
const opsBasisNames = {identity: '요청자 신원', object: '조회 대상', authorization: '조회 권한', access: '실제 응답'};

// Lucide shield-check, shield-off, file-output, and circle-question-mark. See vendor/LUCIDE-LICENSE.
const opsComparisonIcons = {
  allowed: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
  denied: '<path d="m2 2 20 20"/><path d="M5 5a1 1 0 0 0-1 1v7c0 5 3.5 7.5 7.67 8.94a1 1 0 0 0 .67.01c2.35-.82 4.48-1.97 5.9-3.71"/><path d="M9.309 3.652A12.3 12.3 0 0 0 11.24 2.28a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1v7a10 10 0 0 1-.08 1.264"/>',
  returned: '<path d="M14 2v5a1 1 0 0 0 1 1h5"/><path d="M4 9.344V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.706.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2H6a2 2 0 0 1-1.821-1.172"/><path d="m7 12-3 3"/><path d="m7 18-3-3h8"/>',
  unknown: '<circle cx="12" cy="12" r="10"/><path d="M9 9.5a3 2.5 0 0 1 6 0c0 2-2 2-3 3.5"/><path d="M12 17h.01"/>',
};

function opsComparisonIcon(state) {
  const key = state === 'blocked' ? 'denied' : state;
  const paths = Object.hasOwn(opsComparisonIcons, key) ? opsComparisonIcons[key] : opsComparisonIcons.unknown;
  return `<span class="iv-comparison-icon" aria-hidden="true"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false">${paths}</svg></span>`;
}

function opsInvestigationComparison(basis, event, reason) {
  const basisLabel = (state) => opsBasisLabels[state] || state || '미확인';
  const object = basis.object?.state === 'confirmed' && event?.object ? event.object : basisLabel(basis.object?.state);
  const access = basis.access?.state;
  const authorization = basis.authorization?.state;
  const lanes = [
    ['authorization', '정책상 권한', authorization, ''],
    ['access', '실제 응답', access, event?.status != null ? `HTTP ${event.status}` : ''],
  ];
  return `<section class="iv-comparison" aria-labelledby="iv-comparison-title">
    <div class="iv-comparison-head">
      <h3 id="iv-comparison-title">판정 근거</h3>
      <dl class="iv-comparison-context">
        <div><dt>요청자 신원</dt><dd>${safe(basisLabel(basis.identity?.state))}</dd></div>
        <div><dt>조회 대상</dt><dd>${safe(object)}</dd></div>
      </dl>
    </div>
    <dl class="iv-comparison-grid">${lanes.map(([key, label, state, observed]) => `<div class="iv-comparison-lane" data-basis-key="${key}">
      <dt>${label}</dt>
      <dd>${opsComparisonIcon(state)}<strong>${safe(basisLabel(state))}</strong>${observed ? `<code>${safe(observed)}</code>` : ''}</dd>
    </div>`).join('')}</dl>
    <p class="iv-comparison-reason">${safe(reason)}</p>
  </section>`;
}

function opsInvestigationFactReason(item, basis, job, anchor) {
  // The legacy deterministic result stores the same marker for every citation.
  if (job?.state !== 'completed' || job.result?.model !== 'log-facts'
      || item.reason !== '로그에서 규칙으로 확인한 사실이다(log_facts). 모델을 부르지 않았다.')
    return item.reason;

  const kind = /^ev:session:(identity|object|authorization|access)$/.exec(item.ref)?.[1];
  const fact = kind && basis[kind];
  if (!fact?.refs?.includes(item.ref)) return item.reason;

  const alias = value => typeof value === 'string' && /^V[1-9]\d{0,5}$/.test(value) ? value : '';
  const actor = anchor?.actor && job.session?.actors?.[anchor.actor];
  const requester = actor?.source === 'config' ? alias(actor.user) : '';
  const resp = anchor?.resp;
  switch (kind) {
    case 'identity':
      if (fact.state === 'anonymous') return '요청에 인증 헤더와 세션 쿠키가 없었습니다.';
      if (fact.state === 'confirmed') {
        return requester
          ? `로그인 또는 본인 조회 기록과 인증 정보를 대조해 요청자 ${requester}를 확인했습니다.`
          : '로그인 또는 본인 조회 기록과 인증 정보를 대조해 요청자를 확인했습니다.';
      }
      break;
    case 'object':
      if (fact.state === 'confirmed') {
        const object = alias(anchor?.object);
        return object
          ? `판정 대상 객체는 ${object}입니다. 등록된 소유자 설정으로 소유자를 확인했습니다.`
          : '등록된 소유자 설정으로 판정 대상의 소유자를 확인했습니다.';
      }
      break;
    case 'authorization':
      if (fact.state === 'denied') return '소유자만 조회할 수 있습니다. 요청자와 대상의 소유자가 달라 조회가 금지됩니다.';
      if (fact.state === 'allowed') return '소유자만 조회할 수 있습니다. 요청자와 대상의 소유자가 같아 조회가 허용됩니다.';
      break;
    case 'access': {
      const status = anchor?.status;
      if (fact.state === 'returned') {
        const prefix = Number.isInteger(status) && status >= 200 && status < 300 ? `상태 코드 ${status}으로 응답했고 ` : '';
        const bytes = Number.isInteger(resp?.bytes) && resp.bytes > 0 ? ` 응답 크기는 ${resp.bytes}바이트입니다.` : '';
        return `${prefix}실제 내용을 반환했습니다.${bytes}`;
      }
      if (fact.state === 'blocked') {
        const prefix = [401, 403].includes(status) ? `상태 코드 ${status}으로 ` : '';
        return `${prefix}접근을 차단했습니다. 응답에 객체 내용이 없었습니다.`;
      }
      break;
    }
  }
  return item.reason;
}

function opsInvestigationCitations(analysis, job, anchor, held, heading = 'h3') {
  const basis = analysis?.basis || {};
  const missing = held ? Object.entries(opsBasisNames).filter(([key]) =>
    !basis[key]?.state || ['unknown', 'conflicting'].includes(basis[key].state)) : [];
  const evidence = analysis?.evidence || [];
  const limitations = analysis?.context?.limitations || [];
  const hasTimeline = Array.isArray(job?.session?.events) && job.session.events.length > 0;
  return `<section class="iv-citations"><${heading}>판정에 사용한 근거</${heading}>
    ${missing.length || evidence.length ? `<ul class="iv-evidence-list">
      ${missing.map(([key, name]) => `<li class="iv-evidence-row iv-evidence-missing"><strong>${safe(name)}</strong>
        <span>${basis[key]?.state === 'conflicting' ? '근거 충돌' : '미확인'}</span></li>`).join('')}
      ${evidence.map(item => {
        const label = opsInvestigationEvidenceLabel(item.ref);
        const target = item.ref === 'ev:session:flow' && hasTimeline ? 'iv-session-timeline'
          : ['ev:session:object', 'ev:session:access'].includes(item.ref) && anchor ? 'iv-anchor-event' : null;
        return `<li class="iv-evidence-row" data-evidence-ref="${safe(item.ref)}">
          <strong>${safe(label)}</strong><p>${safe(opsInvestigationFactReason(item, basis, job, anchor))}</p>
          ${target ? `<a href="#${target}" data-timeline-link aria-label="${safe(label)} 관련 로그 보기">관련 로그 보기</a>` : ''}
        </li>`;
      }).join('')}
    </ul>` : ''}
    ${evidence.length ? '' : '<p class="iv-section-note">저장된 근거 설명이 없습니다</p>'}
    ${limitations.length ? `<div class="iv-evidence-limitations"><h4>판정의 한계</h4>
      <ul>${limitations.map(limit => `<li>${safe(limit)}</li>`).join('')}</ul></div>` : ''}
  </section>`;
}

function opsInvestigationStageDetails(row, job, event, analysis, status, stages) {
  const data = row.payload;
  const passed = data.screen?.prefilter_passed;
  const retained = data.screen?.jev_kept;
  const jevAnswer = data.screen?.anchor_jev;
  const policy = typeof jevAnswer?.rule === 'string' && /^[^\\x00-\\x1f\\x7f]{1,300}$/.test(jevAnswer.rule) ? jevAnswer.rule : '';
  const {steps, decision, byFacts, byModel, ml, jev} = stages;
  const route = opsRoutingView(data.routing, data.first_stage_selector, data.result?.detail?.owner_rule_triggered === true);
  const ruleResult = data.rule_result || (data.first_stage_selector === 'semif' ? null : data.result);
  const measured = ml.key === 'anomalous' || ml.key === 'clear';
  const citations = analysis ? opsInvestigationCitations(analysis, job, event, status.key === '보류', byFacts || byModel ? 'h5' : 'h4') : '';
  const calls = Number.isInteger(job?.model_calls) && job.model_calls >= 0 ? `모델 호출 ${job.model_calls}회` : '';
  const jevNotes = {
    suspect:'기준 요청을 정책 위반 의심으로 선별했습니다.',
    normal:'기준 요청을 정책에 부합하는 신호로 분류했습니다.',
    insufficient:'이 요청이 정책에 부합하는지 판단할 자료가 부족했습니다.',
    error:'실행 오류가 기록되어 선별 답변을 얻지 못했습니다.',
  };
  const content = {
    prefilter: `<p>${Number.isInteger(passed) && passed >= 0 ? `분석 구간에서 요청 사전 필터를 통과한 요청은 ${passed}건입니다.` : '요청 사전 필터 집계가 저장되지 않았습니다.'}</p>
      ${passed === 0 ? '<p>이 집계는 ML과 Jev의 요청 단위 분기에 사용합니다. 1차 규칙에서 이미 의심 신호가 확인되면 2차 분석은 계속될 수 있습니다.</p>' : ''}`,
    filter: `<div class="iv-screening-rules"><p class="iv-rule-group-title">구간 규칙 평가</p>${opsAnalysisEvidence(ruleResult, data.rule_info || {}, true)}</div>
      ${!decision && route.note && !route.requestScreened ? `<p>${safe(route.note)}</p>` : ''}`,
    ml: `<p>${safe(ml.key === 'not_run' ? opsMlNotRunNote(data.ml_result) : ml.label)}</p>
      ${measured ? `<dl class="iv-stage-measurements"><div><dt>점수</dt><dd>${opsMlNumberHtml(data.ml_result.score)}</dd></div><div><dt>임계값</dt><dd>${opsMlNumberHtml(data.ml_result.threshold)}</dd></div></dl>` : ''}
      ${!['not_run', 'missing'].includes(ml.key) ? `<details><summary>ML 세부 기록</summary>${opsMlEvidence(data.ml_result, data.result?.api_id, data.ml_mode)}</details>` : ''}`,
    jev: `<p>${jev ? jevNotes[jevAnswer.choice] : '기준 요청에 저장된 Jev 선별 결과가 없습니다.'}</p>
      ${policy ? `<dl class="iv-stage-measurements"><div><dt>Jev에 사용한 조회 정책</dt><dd>${safe(policy)}</dd></div></dl>` : ''}
      ${route.requestScreened && data.routing?.reason !== 'prefilter_drop' && Number.isInteger(retained)
        ? `<p>구간 요청 선별에서 검토 대상으로 남은 요청은 ${retained}건입니다.</p>` : ''}
      ${jev && event ? '<a class="iv-stage-log-link" href="#iv-anchor-event" data-timeline-link>판정 대상 로그 보기</a>' : ''}`,
    rules: `<p>${byFacts ? '수집 로그의 권한과 응답 근거로 최종 판정했습니다.'
      : byModel ? '최종 판정은 다음 단계의 판정 LLM에 기록됐습니다.' : '로그 근거 규칙의 판정 기록이 없습니다.'}</p>
      ${byFacts ? citations : ''}`,
    llm: `<p>${byFacts ? '로그 근거 규칙에서 판정이 완료돼 판정 LLM을 생략했습니다.'
      : byModel ? '판정 LLM의 결과가 최종 판정으로 저장됐습니다.'
      : status.key === 'skipped' ? '1차 선별 결과에 따라 2차 분석을 생략했습니다.' : safe(status.label)}</p>
      ${calls ? `<p>${calls}</p>` : ''}${byModel ? citations : ''}`,
    verdict: `<p>${decision ? `2차 분석의 최종 판정은 ${safe(decision)}입니다.`
      : status.key === 'skipped' ? safe(opsSkipReason(row))
      : ['pending','busy'].includes(status.key) ? '2차 분석이 완료되면 최종 판정이 표시됩니다.'
      : status.key === 'error' ? '분석 오류로 최종 판정을 저장하지 못했습니다.'
      : status.key === 'disagreement' ? '반복 판정이 일치하지 않아 최종 판정을 확정하지 않았습니다.'
      : '저장된 최종 판정이 없습니다.'}</p>`,
  };
  return `<section class="iv-stage-detail" aria-labelledby="iv-stage-detail-title">
    <div class="iv-section-heading"><h3 id="iv-stage-detail-title">단계별 분석 근거</h3><span>${safe(opsInvestigationFirst(row, route))}</span></div>
    <ol class="iv-stage-list" role="list">${steps.map(({id, name, state, final}, index) => `<li class="iv-stage" id="iv-stage-${id}" tabindex="-1">
      <header class="iv-stage-head"><span aria-hidden="true">${index + 1}</span><h4>${safe(name)}</h4><span${final ? ' class="iv-stage-final"' : ''}>${safe(state)}</span></header>
      <div class="iv-stage-body">${content[id]}</div>
    </li>`).join('')}</ol>
    ${!byFacts && !byModel ? citations : ''}
  </section>`;
}

function opsInvestigationDetail(row, job, user, archive = false, attempts = null) {
  const status = opsInvestigationStatus(job), event = opsInvestigationAnchor(job);
  const inProgress = status.key === 'pending' || status.key === 'busy';
  const analysis = status.key === 'error' || inProgress ? null : job?.result?.status === 'ok' ? job.result.analysis : null;
  const verdictTitle = '2차 분석 ' + status.label.replace(/^(?:분석|2차) /, '');
  const basis = analysis?.basis || {};
  const reason = analysis?.reason || (inProgress ? '분석이 완료되면 판정과 근거가 이 위치에 표시됩니다.' : status.key === 'error' ? '분석 실행에 실패했습니다. 이는 정상 또는 보류 판정이 아닙니다.' : status.key === 'skipped' ? opsSkipReason(row) : '아직 2차 판정이 없습니다. 미실행은 정상 또는 보류 판정이 아닙니다.');
  const replay = opsInvestigationReplay(row);
  const stages = replay ? null : opsInvestigationStages(row.payload, job);
  const truth = {confirmed_exposure:'BOLA', blocked:'차단'}[row.payload.gold_truth?.outcome];
  const canAnalyze = !archive && user.role !== 'viewer' && !['pending', 'running', 'skipped'].includes(job?.state);
  const controls = archive || user.role === 'viewer' ? `<span>조치 상태: ${safe(opsState[row.payload.state || 'open'])}</span>`
    : `<label for="iv-action-state">조치 상태</label><select id="iv-action-state" data-result-state="${safe(row.id)}">${Object.entries(opsState).map(([key, name]) => `<option value="${key}"${(row.payload.state || 'open') === key ? ' selected' : ''}>${name}</option>`).join('')}</select><span class="save-status" role="status"></span>`;
  return `<header class="iv-detail-head"><div><p class="iv-eyebrow">${safe(opsInvestigationCase(row) || '선택한 요청')} / ${safe(kst(opsInvestigationTime(row, job)))}</p><h2 id="iv-detail-title">${safe(opsInvestigationEndpoint(row, job))}</h2></div><div class="iv-detail-actions-top">${opsInvestigationBadge(status)}${row.payload.anchor_request_id ? `<div class="iv-copy-group">
      <button type="button" class="iv-copy-button" data-copy-es><svg aria-hidden="true" focusable="false" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span class="iv-copy-label"><span>ES 검색식 복사</span><span>복사 완료</span></span></button>
      <div class="iv-copy-feedback"><span id="iv-copy-status" role="status"></span><input id="iv-es-query" type="text" readonly hidden aria-label="직접 복사할 ES 검색식"></div>
    </div>` : ''}</div></header>
    ${stages ? opsInvestigationPath(stages) : ''}
    ${Object.keys(basis).length ? opsInvestigationComparison(basis, event, reason)
      : `<section class="iv-verdict iv-${safe(status.tone)}"><h3>${safe(verdictTitle)}</h3><p>${safe(reason)}</p></section>`}
    ${stages ? opsInvestigationStageDetails(row, job, event, analysis, status, stages) : ''}
    <section class="iv-flow" id="iv-session-timeline" tabindex="-1" aria-labelledby="iv-session-title"><div class="iv-section-heading"><h3 id="iv-session-title">세션 타임라인</h3><span>관측된 이벤트만 표시</span></div>${opsInvestigationSession(job)}</section>
    <section class="iv-facts"><h3>로그에서 확인한 사실</h3><dl><div><dt>응답 상태</dt><dd>HTTP ${safe(event?.status ?? row.payload.gold_truth?.http_status ?? '미기록')}</dd></div><div><dt>인증 정보</dt><dd>${safe(event?.auth === 'none' ? '없음' : event?.auth === 'present' ? '있음' : '기록 없음')}</dd></div><div><dt>대상 객체</dt><dd>${safe(event?.object || '기록 없음')}</dd></div><div><dt>응답 본문 수집</dt><dd>${safe(event?.resp?.logged === 'full' ? '수집됨' : event?.resp?.logged || '기록 없음')}${event?.resp?.bytes !== undefined ? ` / ${safe(event.resp.bytes)} B` : ''}</dd></div></dl></section>
    ${replay ? opsInvestigationCitations(analysis, job, event, status.key === '보류') : ''}
    <section class="iv-source"><details><summary>실행 및 입력 정보</summary><p class="iv-section-note">위 타임라인은 원본 전체가 아닌 가명 처리 요약입니다. ${row.payload.anchor_request_id ? '상단의 ES 검색식으로 원본 로그를 대조할 수 있습니다.' : '기준 요청 ID 미기록'}</p><div class="iv-run-meta">${job?.result?.model ? `${safe(job.result.model)} / ${safe(job.model_calls ?? 0)}회 호출 / ${safe(Number(job.elapsed_seconds || 0).toFixed(1))}초` : 'LLM 실행 기록 없음'}${job?.saved_at ? ` / ${safe(kst(job.saved_at))}` : ''}</div><p class="iv-section-note">${safe(row.payload.source_name || '출처 미기록')} / ${safe(opsAnalysisOrigin[row.payload.origin] || '출처 미기록')}</p>${replay ? `<p>평가용 재생${truth ? ` / 평가 정답: ${safe(truth)}` : ''}. 2차 판정을 검증하기 위해 넣은 요청입니다. 실제 1차 선별 성능을 의미하지 않습니다.</p>` : ''}${opsJson({analysis_id:row.id, request_id:row.payload.anchor_request_id, first_stage_route:row.payload.routing?.reason, first_stage_rule:row.payload.routing?.rule_state, ml_skip_reason:row.payload.ml_result?.status === 'not_run' ? row.payload.ml_result.reason : undefined, analyzer_version:job?.analyzer_version, authorization_evidence_version:job?.authorization_evidence_version, ownership_revision:job?.ownership?.revision ?? row.payload.ownership?.revision, rules_revision:row.payload.rules_revision, input_digest:job?.input_digest, saved_at:job?.saved_at})}${opsMcpContext(job?.mcp)}</details></section>
    ${opsResultFileHistory(attempts)}
    <footer class="iv-detail-actions"><div class="iv-action-state">${controls}</div>${!archive && user.role !== 'viewer' && status.key !== 'skipped' ? `<button type="button" id="iv-rerun"${canAnalyze ? '' : ' disabled'}>${inProgress ? status.label : job ? '다시 분석' : '2차 분석 요청'}</button>` : ''}<span id="iv-action-status" role="status"></span></footer>`;
}

function opsInvestigationVisibleRows(data) {
  if (!data.findings?.selected_analysis_ids) return data.analyses;
  const ids = new Set(data.findings.selected_analysis_ids);
  // Evaluation history stays visible; only duplicate live/reanalysis rows are collapsed.
  return data.analyses.filter(row => ids.has(row.id) || opsInvestigationReplay(row));
}

function opsReplaceTrafficLocation(changes) {
  const params = new URLSearchParams(location.search);
  for (const [key, value] of Object.entries(changes)) {
    if (value) params.set(key, value);
    else params.delete(key);
  }
  const query = params.toString();
  history.replaceState(null, '', location.pathname + (query ? '?' + query : ''));
}

function opsMountInvestigation(user, initialData, initialReplay = null) {
  $('#page-title').textContent = '트래픽 분석';
  document.title = '트래픽 분석 | AP-EYE';
  let data = initialData;
  let archive = null, logReplay = initialReplay, fileBusy = false;
  let selected = new URLSearchParams(location.search).get('analysis');
  if (initialReplay && !data.analyses.some(row => row.id === selected)) {
    selected = opsLiveSavedSelection(data, null);
    if (selected) opsReplaceTrafficLocation({analysis:selected});
  }
  let requestGeneration = 0;
  const page = $('#page');
  const replayControl = initialData.log_replay && user.role !== 'viewer'
    ? '<label class="iv-file-label" for="iv-replay">로그 다시 분석<input id="iv-replay" type="file" accept=".log,.jsonl,.ndjson,.txt" aria-describedby="iv-file-status" aria-invalid="false"></label>'
    : '';
  page.innerHTML = `<section class="iv-workspace" id="iv-workspace"><header class="iv-page-head"><div><h2>트래픽 분석</h2><p>요청별 판정과 세션 기록</p></div></header>
    <div id="iv-file-notice" class="iv-file-notice" hidden><span id="iv-file-name"></span><button type="button" id="iv-file-close">현재 결과로 돌아가기</button></div><p id="iv-file-status" role="status"></p><div id="iv-counts" class="iv-counts" role="group" aria-label="최근 조회한 평가의 2차 상태"></div>
    <form class="iv-filters" id="iv-filter-form"><label for="analysis-search">요청 검색<input id="analysis-search" type="search" placeholder="API 경로 또는 요청 ID"></label><label for="analysis-api">API<select id="analysis-api"><option value="all">모든 API</option></select></label><details class="iv-more-filters"><summary>추가 필터</summary><div><label for="analysis-outcome">1차 선별<select id="analysis-outcome"><option value="all">전체</option><option value="replay">평가용 재생</option><option value="observed">관측 전용</option><option value="alert">선별됨</option><option value="clear">신호 없음</option><option value="hold">자료 부족</option></select></label><label for="analysis-ml">ML 신호<select id="analysis-ml">${[['all','전체'],['anomalous','이상 신호'],['clear','이상 신호 없음'],['not_run','미실행'],['insufficient_data','자료 부족'],['error','오류'],['unavailable','사용 불가'],['missing','기록 없음'],['unknown','상태 확인 필요']].map(([key,name]) => `<option value="${key}">${name}</option>`).join('')}</select></label></div></details><label for="analysis-order">시간 순서<select id="analysis-order"><option value="desc">최신순</option><option value="asc">과거순</option></select></label><button type="button" id="analysis-clear">초기화</button><div class="iv-file-actions"><button type="button" id="iv-export">결과 저장</button><label class="iv-file-label" for="iv-import">결과 불러오기<input id="iv-import" type="file" accept=".json,application/json"></label></div></form>
    <div class="iv-context"><span id="analysis-count" role="status"></span><span id="iv-verdict-update" class="sr-only" role="status"></span><span id="iv-refresh-status" role="status" hidden></span></div><div class="iv-layout"><section class="iv-list-pane" aria-labelledby="iv-list-title"><header><h3 id="iv-list-title">시간순 요청</h3><span>2차 판정</span></header><ol id="analysis-results" class="iv-request-list"></ol></section><article class="iv-detail-pane" id="iv-detail" aria-labelledby="iv-detail-title" tabindex="-1"></article></div></section>`;
  if (replayControl) {
    $('#iv-import').closest('.iv-file-actions').insertAdjacentHTML('beforeend', replayControl);
  }
  // A link to a skipped row opens its own tab; the default worklist hides skipped rows.
  let verdictFilter = opsInvestigationStatus(data.stage2?.[selected]).key === 'skipped' ? 'skipped' : 'all';
  const workspace = $('#iv-workspace');
  const current = () => location.pathname === '/traffic' && workspace.isConnected && page.contains(workspace);
  let liveRecords = [], liveTimer, liveVersion = 0, upload = null;
  const pendingRows = new Map();
  const jobOf = row => pendingRows.get(row.id)?.job || data.stage2?.[row.id];

  function paintSelected() {
    const detail = $('#iv-detail');
    const pending = pendingRows.get(selected);
    const job = pending?.job || data.stage2?.[selected];
    const progress = archive ? null : opsLiveProgress(liveRecords, selected, job);
    const steps = progress?.steps || {};
    const heading = detail.querySelector('.iv-path .iv-section-heading span');
    if (heading) {
      heading.dataset.saved ??= heading.textContent;
      const caption = steps.session === 'running' ? '세션 확인 중' : heading.dataset.saved;
      if (caption !== heading.textContent) heading.textContent = caption;
    }
    let pulse = 0;
    for (const node of detail.querySelectorAll('.iv-path-steps li')) {
      const id = node.dataset.stage;
      const result = node.querySelector('.iv-path-result');
      const value = steps[id];
      const currentRun = String(progress?.run || '');
      if (value === 'done' && node.dataset.pulsed !== currentRun) {
        node.dataset.pulsed = currentRun;
        const circle = node.querySelector('.iv-path-node');
        if (circle?.animate && !opsMotionQuery.matches) {
          circle.animate([{transform:'scale(1)'}, {transform:'scale(1.15)'}, {transform:'scale(1)'}],
            {duration:450, delay:pulse++ * 100, easing:'ease-out'});
        }
      }
      // Preserve recorded counts, final verdicts and links once the results have arrived.
      const liveDecision = ['rules','llm','verdict'].includes(id) && ['pending','running'].includes(job?.state);
      const show = value && (pending || value === 'running' || liveDecision);
      if (show) {
        node.dataset.originalState ??= node.dataset.pathState;
        node.dataset.originalLabel ??= result.textContent;
        if (node.dataset.pathState !== value) node.dataset.pathState = value;
        if (result.textContent !== opsLiveLabels[value]) result.textContent = opsLiveLabels[value];
      } else if ('originalState' in node.dataset) {
        node.dataset.pathState = node.dataset.originalState;
        result.textContent = node.dataset.originalLabel;
        delete node.dataset.originalState;
        delete node.dataset.originalLabel;
      }
    }
  }

  // Ingestion publishes progress before its transaction commits. Keep these
  // temporary rows out of saved data, exports and action controls.
  function showProgress(records) {
    liveRecords = records;
    const previous = selected;
    if (!records.length && !pendingRows.size) { paintSelected(); return; }
    const stored = new Set(data.analyses.map(row => row.id));
    const before = [...pendingRows.values()];
    const pinned = pendingRows.get(upload?.picked);
    pendingRows.clear();
    for (const item of records) {
      const id = item.analysis_id;
      if (!item.steps.filter || stored.has(id) || pendingRows.has(id)) continue;
      if (!upload && item.state !== 'running') continue;
      const job = {id:item.job_id, state:item.state};
      pendingRows.set(id, {id, job, payload:{api_id:'분석 구간 ' + id.slice(0,10)}});
    }
    // The server retains only recent events. Keep the chosen row until the
    // upload returns its saved results, even if newer rows push it out.
    if (pinned && !pendingRows.has(pinned.id)) pendingRows.set(pinned.id, pinned);
    let next = [...pendingRows.values()];
    if (upload) {
      const previousPick = upload.picked;
      const pinnedRows = opsPinnedLiveRows(next, previousPick);
      upload.picked = pinnedRows.picked;
      if (!previousPick && upload.picked) selected = upload.picked;
      next = pinnedRows.rows;
    }
    // A large log can publish a new window several times per second. Keep only
    // the chosen temporary row in the list so its detail path is never replaced
    // by whichever window happened to publish most recently.
    if (upload?.picked) {
      pendingRows.clear();
      for (const row of next) pendingRows.set(row.id, row);
    }
    if (previous !== selected || before.map(row => row.id).join() !== next.map(row => row.id).join()) {
      draw(previous === selected && rowsOf().some(row => row.id === selected));
    }
    paintSelected();
  }

  async function pollLive(version) {
    if (!current() || version !== liveVersion) return;
    let delay = 350;
    if (!document.hidden) {
      const replay = upload?.id || logReplay;
      const path = '/api/traffic/progress' + (replay ? '?replay=' + encodeURIComponent(replay) : '');
      let records;
      try {
        records = await api(path, {signal: AbortSignal.timeout(5000)});
      } catch {
        records = [];
        delay = 2000;
      }
      if (!current() || version !== liveVersion) return;
      showProgress(records);
    }
    if (current() && version === liveVersion) liveTimer = setTimeout(() => pollLive(version), delay);
  }

  function syncLive() {
    ++liveVersion;
    if (liveTimer) clearTimeout(liveTimer);
    showProgress([]);
    if (!archive && (!fileBusy || upload)) pollLive(liveVersion);
  }
  const scopedRows = () => {
    const rows = archive || logReplay ? data.analyses : opsInvestigationVisibleRows(data);
    return pendingRows.size ? [...pendingRows.values(), ...rows] : rows;
  };
  const rowsOf = () => {
    const search = $('#analysis-search').value.trim().toLowerCase();
    const apiFilter = $('#analysis-api').value, first = $('#analysis-outcome').value, ml = $('#analysis-ml').value;
    return scopedRows().filter(row => {
      const endpoint = opsInvestigationEndpoint(row, jobOf(row));
      const isReplay = opsInvestigationReplay(row);
      const firstKey = isReplay ? 'replay' : row.payload.result?.status === 'disabled' ? 'observed' : row.payload.routing?.state === 'suspect' || row.payload.result?.alert === true ? 'alert' : row.payload.result?.alert === false ? 'clear' : 'hold';
      return (!search || `${endpoint} ${row.id} ${row.payload.anchor_request_id || ''} ${row.payload.result?.api_id || ''}`.toLowerCase().includes(search))
        && (apiFilter === 'all' || endpoint === apiFilter) && (first === 'all' || first === firstKey)
        && (ml === 'all' || opsMlState(row.payload.ml_result).key === ml)
        // 'all' is the stage-2 worklist: rows the first stage skipped open only from their own tab.
        && (verdictFilter === 'all' ? Boolean(logReplay) || opsInvestigationStatus(jobOf(row)).key !== 'skipped' : verdictFilter === 'evaluation' ? isReplay :
            opsInvestigationStatus(jobOf(row)).key === verdictFilter);
    }).sort((a,b) => {
      if (pendingRows.has(a.id) || pendingRows.has(b.id)) return Number(pendingRows.has(b.id)) - Number(pendingRows.has(a.id));
      const time = row => Date.parse(opsInvestigationTime(row, jobOf(row))) || 0;
      return ($('#analysis-order').value === 'asc' ? 1 : -1) * (time(a) - time(b)) || a.id.localeCompare(b.id);
    });
  };
  function drawCounts() {
    const filters = [['all',logReplay ? '전체' : '2차 대상'],['BOLA','BOLA'],['보류','보류'],['정상','정상'],['skipped','2차 생략'],['not_run','2차 판정 없음'],['pending','대기'],['busy','실행 중'],['error','오류']];
    if (!archive && scopedRows().some(opsInvestigationReplay)) filters.push(['evaluation','평가 이력']);
    if (scopedRows().some(row => opsInvestigationStatus(jobOf(row)).key === 'legacy')) filters.push(['legacy','이전 형식']);
    $('#iv-counts').innerHTML = filters.map(([key,label]) => {
      const counted = scopedRows().filter(row => $('#analysis-outcome').value !== 'replay' || opsInvestigationReplay(row));
      const count = key === 'all' ? scopedRows().filter(row => logReplay || opsInvestigationStatus(jobOf(row)).key !== 'skipped').length : key === 'evaluation' ? scopedRows().filter(opsInvestigationReplay).length : counted.filter(row => opsInvestigationStatus(jobOf(row)).key === key).length;
      if (!['all','BOLA','보류','정상'].includes(key) && count === 0 && verdictFilter !== key) return '';
      return `<button type="button" data-verdict-filter="${key}" aria-pressed="${verdictFilter === key}"><span>${label}</span><strong>${count}</strong></button>`;
    }).join('');
    $('#iv-counts').querySelectorAll('button').forEach(button => button.addEventListener('click', () => { verdictFilter = button.dataset.verdictFilter; draw(); }));
  }
  function drawDetail(row) {
    const detail = $('#iv-detail');
    if (!row) { detail.innerHTML = '<h2 id="iv-detail-title">표시할 요청이 없습니다</h2><p>검색 조건을 바꾸거나 필터를 초기화하세요.</p>'; return; }
    if (pendingRows.has(row.id)) {
      const steps = opsInvestigationStages({}, null).steps.map(step => ({...step, state:'대기', muted:true}));
      detail.innerHTML = `<header class="iv-detail-head"><div><p class="iv-eyebrow">선택한 요청</p><h2 id="iv-detail-title">${safe(row.payload.api_id)}</h2></div></header>${opsInvestigationPath({steps}, true)}`;
      paintSelected();
      return;
    }
    detail.innerHTML = opsInvestigationDetail(row, jobOf(row), user, Boolean(archive || logReplay), archive?.history[row.id] ?? null);
    if (!archive) paintSelected();
    if (!archive && !logReplay) opsBindStates(detail);
    detail.querySelector('[data-result-state]')?.addEventListener('change', event => {
      // The existing state handler owns persistence; polling reloads the saved value.
      event.target.addEventListener('blur', () => refresh().catch(() => {}), {once:true});
    });
    let copyTimer;
    detail.querySelector('[data-copy-es]')?.addEventListener('click', async event => {
      const button = event.currentTarget;
      const group = button.closest('.iv-copy-group');
      const status = group.querySelector('#iv-copy-status');
      const field = group.querySelector('#iv-es-query');
      const query = `http.request.id: ${JSON.stringify(row.payload.anchor_request_id)}`;
      clearTimeout(copyTimer);
      try {
        await navigator.clipboard.writeText(query);
        field.hidden = true;
        status.textContent = '복사 완료';
        if (event.detail > 0) button.dataset.copyMotion = 'true';
        else delete button.dataset.copyMotion;
        button.dataset.copied = 'true';
        copyTimer = setTimeout(() => {
          status.textContent = '';
          delete button.dataset.copied;
        }, 2000);
      } catch {
        if (!group.isConnected) return;
        delete button.dataset.copied;
        status.textContent = '검색식을 선택했습니다. 직접 복사하세요.';
        field.value = query;
        field.hidden = false;
        field.focus({preventScroll:true});
        field.select();
      }
    });
    detail.querySelector('#iv-rerun')?.addEventListener('click', async event => {
      event.target.disabled = true;
      try { await opsPost(`/api/results/${encodeURIComponent(row.id)}/stage2`, {}); await refresh(); }
      catch(error) { $('#iv-action-status').textContent = error.message; event.target.disabled = false; }
    });
  }
  function draw(preserveDetail = false) {
    const focusedFilter = document.activeElement?.dataset?.verdictFilter;
    const focusedRequest = document.activeElement?.dataset?.investigationSelect;
    drawCounts();
    const rows = rowsOf();
    if (!rows.some(row => row.id === selected)) selected = rows[0]?.id;
    const evaluationCount = archive || logReplay ? 0 : rows.filter(opsInvestigationReplay).length;
    $('#analysis-count').textContent = `${rows.length}건 표시${evaluationCount ? ` · 평가 이력 ${evaluationCount}건 포함` : ''}`;
    $('#analysis-results').innerHTML = rows.length ? rows.map(row => {
      const job = jobOf(row), status = opsInvestigationStatus(job);
      return `<li><button type="button" class="iv-request${row.id === selected ? ' is-selected' : ''}" data-investigation-select="${safe(row.id)}" aria-pressed="${row.id === selected}" aria-controls="iv-detail"><span class="iv-request-time">${opsInvestigationCase(row) ? `<span class="iv-case">${safe(opsInvestigationCase(row))}</span>` : ''}${pendingRows.has(row.id) ? '결과 저장 전' : safe(kst(opsInvestigationTime(row, job)))}</span><span class="iv-request-endpoint">${safe(opsInvestigationEndpoint(row, job))}</span><span class="iv-request-states">${opsInvestigationBadge(status)}</span></button></li>`;
    }).join('') : `<li class="iv-no-results">${data.analyses.length ? '선택한 조건의 분석 결과가 없습니다' : '아직 분석한 트래픽이 없습니다'}</li>`;
    if (preserveDetail !== true) drawDetail(rows.find(row => row.id === selected));
    if (focusedFilter) [...$('#iv-counts').querySelectorAll('button')].find(e => e.dataset.verdictFilter === focusedFilter)?.focus({preventScroll:true});
    if (focusedRequest) [...$('#analysis-results').querySelectorAll('button')].find(e => e.dataset.investigationSelect === focusedRequest)?.focus({preventScroll:true});
  }
  $('#analysis-results').addEventListener('click', event => {
    const button = event.target.closest('[data-investigation-select]');
    if (!button) return;
    const previous = $('#analysis-results .iv-request.is-selected');
    previous?.classList.remove('is-selected');
    previous?.setAttribute('aria-pressed', 'false');
    selected = button.dataset.investigationSelect;
    if (upload) upload.picked = selected;
    button.classList.add('is-selected');
    button.setAttribute('aria-pressed', 'true');
    if (!archive && !upload && !pendingRows.has(selected)) opsReplaceTrafficLocation({analysis:selected});
    drawDetail(rowsOf().find(row => row.id === selected));
    const detail = $('#iv-detail');
    detail.scrollTop = 0;
    if (matchMedia('(max-width: 1000px)').matches) { detail.focus({preventScroll:true}); detail.scrollIntoView({block:'start',behavior:'instant'}); }
    else button.focus({preventScroll:true});
  });
  function updateApis() {
    const select = $('#analysis-api'), value = select.value;
    const apis = [...new Set(data.analyses.map(row => opsInvestigationEndpoint(row, jobOf(row))))];
    select.innerHTML = '<option value="all">모든 API</option>' + apis.map(name => `<option value="${safe(name)}">${safe(name)}</option>`).join('');
    select.value = apis.includes(value) ? value : 'all';
  }
  async function refresh() {
    if (!current() || document.hidden || archive || fileBusy) return;
    const generation = ++requestGeneration;
    const fresh = await api(logReplay ? `/api/traffic/log-replays/${encodeURIComponent(logReplay)}` : '/api/operations');
    if (!current() || archive || fileBusy || generation !== requestGeneration) return;
    if (JSON.stringify([fresh.analyses,fresh.stage2]) !== JSON.stringify([data.analyses,data.stage2])) {
      const detail = $('#iv-detail'), scroll = detail.scrollTop, currentId = selected;
      const list = $('#analysis-results');
      const listTop = list.getBoundingClientRect().top;
      const anchor = [...list.querySelectorAll('[data-investigation-select]')]
        .find(item => item.getBoundingClientRect().bottom > listTop);
      const anchorId = anchor?.dataset.investigationSelect;
      const anchorTop = anchor?.getBoundingClientRect().top;
      const opened = [...detail.querySelectorAll('details')].map(e => e.open);
      const focusedId = detail.contains(document.activeElement) ? document.activeElement.id : null;
      const previous = data.stage2 || {};
      const changed = new Set(Object.entries(fresh.stage2 || {}).filter(([id, job]) => {
        const next = opsInvestigationStatus(job).key;
        return ['BOLA', '보류', '정상'].includes(next) && opsInvestigationStatus(previous[id]).key !== next;
      }).map(([id]) => id));
      const unchangedDetail = JSON.stringify([previous[currentId], data.analyses.find(row => row.id === currentId)])
        === JSON.stringify([fresh.stage2?.[currentId], fresh.analyses.find(row => row.id === currentId)]);
      for (const row of fresh.analyses) pendingRows.delete(row.id);
      data = fresh; updateApis(); draw(unchangedDetail && rowsOf().some(row => row.id === currentId));
      const next = $('#iv-detail');
      if (selected === currentId && !unchangedDetail) {
        next.scrollTop = scroll;
        next.querySelectorAll('details').forEach((e,i) => {e.open = Boolean(opened[i]);});
        if (focusedId) document.getElementById(focusedId)?.focus({preventScroll:true});
      }
      for (const item of list.querySelectorAll('[data-investigation-select]')) {
        const id = item.dataset.investigationSelect;
        if (id === anchorId) list.scrollTop += item.getBoundingClientRect().top - anchorTop;
        if (!changed.has(id)) continue;
        const kind = opsInvestigationStatus(fresh.stage2[id]).key === 'BOLA' ? 'alert' : 'change';
        opsHighlight(item.querySelector('.iv-badge'), kind);
        if (id === selected) opsHighlight(next.querySelector('.iv-detail-head .iv-badge'), kind);
      }
      if (changed.has(selected)) {
        $('#iv-verdict-update').textContent = `선택한 요청의 새 판정은 ${opsInvestigationStatus(fresh.stage2[selected]).label}입니다.`;
      }
    }
    $('#iv-refresh-status').textContent = '';
    $('#iv-refresh-status').hidden = true;
  }
  async function poll() {
    if (!current()) return;
    try { await refresh(); } catch { if(current()) { $('#iv-refresh-status').textContent = '상태를 갱신하지 못했습니다. 기존 결과를 표시합니다.'; $('#iv-refresh-status').hidden = false; } }
    if(current()) setTimeout(poll,2000);
  }
  $('#iv-detail').addEventListener('click', event => {
    const link = event.target.closest('[data-timeline-link], [data-stage-link]');
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const target = document.getElementById(link.hash.slice(1));
    if (!target) return;

    event.preventDefault();
    const detail = event.currentTarget;
    detail.style.setProperty('--iv-jump-offset', `${detail.querySelector('.iv-detail-head').offsetHeight}px`);
    target.focus({preventScroll:true});
    target.scrollIntoView({block:'start', behavior:'instant'});
  });
  $('#iv-filter-form').addEventListener('submit', event => event.preventDefault());
  ['analysis-api','analysis-outcome','analysis-ml','analysis-order'].forEach(id => document.getElementById(id).addEventListener('change',draw));
  $('#analysis-search').addEventListener('input',draw);
  $('#analysis-clear').addEventListener('click', () => { $('#analysis-search').value=''; ['analysis-api','analysis-outcome','analysis-ml'].forEach(id => {document.getElementById(id).value='all';}); verdictFilter='all'; draw(); });
  const fileStatus = $('#iv-file-status');
  const replayInput = replayControl ? $('#iv-replay') : null;
  const setFileBusy = busy => {
    fileBusy = busy;
    if (!busy) upload = null;
    syncLive();
    $('#iv-export').disabled = busy;
    $('#iv-import').disabled = busy;
    $('#iv-file-close').disabled = busy;
    if (replayInput) replayInput.disabled = busy;
  };
  replayInput?.addEventListener('change', async event => {
    const file = event.target.files?.[0];
    if (!file || fileBusy) return;
    setFileBusy(true); ++requestGeneration;
    replayInput.setAttribute('aria-invalid', 'false');
    try {
      if (!file.size || file.size > 2_000_000) throw new Error('2 MB 이하의 게이트웨이 로그를 선택하세요');
      fileStatus.textContent = '';
      const body = {text: await file.text()};
      if (!archive) {
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        body.upload = 'upload-' + [...bytes].map(n => n.toString(16).padStart(2, '0')).join('');
        upload = {id:body.upload, picked:null, previous:selected};
        syncLive();
      }
      const run = await opsPost('/api/traffic/log-replays', body);
      const fresh = await api(`/api/traffic/log-replays/${encodeURIComponent(run.id)}`);
      if (!current()) return;
      archive = null; logReplay = run.id; data = fresh; selected = opsLiveSavedSelection(fresh, upload?.picked);
      opsReplaceTrafficLocation({replay:run.id, analysis:selected});
      pendingRows.clear();
      liveRecords = [];
      verdictFilter = 'all'; $('#analysis-search').value = '';
      ['analysis-api','analysis-outcome','analysis-ml'].forEach(id => {document.getElementById(id).value='all';});
      updateApis(); draw();
      $('#iv-file-notice').hidden = true;
      $('#iv-file-name').textContent = '';
      fileStatus.textContent = '';
    } catch (error) {
      if (current()) {
        if (upload) {
          selected = upload.previous;
          pendingRows.clear();
          liveRecords = [];
          draw();
        }
        replayInput.setAttribute('aria-invalid', 'true');
        fileStatus.textContent = error.message;
      }
    } finally {
      event.target.value = '';
      if (current()) setFileBusy(false);
    }
  });
  $('#iv-export').addEventListener('click', async () => {
    if (fileBusy) return;
    setFileBusy(true); ++requestGeneration;
    fileStatus.textContent = '분석 결과와 실행 이력을 저장하고 있습니다';
    try {
      const rows = structuredClone(rowsOf()), stage2 = structuredClone(data.stage2 || {}), picked = selected;
      if (!rows.length) throw new Error('저장할 요청이 없습니다');
      const attempts = Object.create(null);
      const replayHistory = logReplay
        ? (await api(`/api/traffic/log-replays/${encodeURIComponent(logReplay)}?history=true`)).history : null;
      // Capture displayed current results before fetching history. Later attempts remain historical,
      // never replace the verdict the operator chose to export.
      for (const row of rows) {
        if (archive || replayHistory) attempts[row.id] = (archive?.history ?? replayHistory)[row.id];
        else {
          const result = await api(`/api/results/${encodeURIComponent(row.id)}/stage2`);
          if (!Array.isArray(result.history)) throw new Error('실행 이력을 확인하지 못해 저장을 중단했습니다');
          attempts[row.id] = result.history;
        }
        const captured = stage2[row.id];
        if (captured && !attempts[row.id].some(job => job.id === captured.id)) attempts[row.id] = [captured, ...attempts[row.id]];
      }
      if (!current()) return;
      const snapshot = opsResultFileBuild(rows, stage2, attempts, picked);
      const blob = new Blob([JSON.stringify(snapshot, null, 2)], {type:'application/json;charset=utf-8'});
      if (blob.size > opsResultFileLimit) throw new Error('결과가 10 MB를 초과합니다. 필터로 요청 수를 줄여주세요');
      const url = URL.createObjectURL(blob), link = document.createElement('a');
      link.href = url; link.download = `ap-eye-results-${snapshot.exported_at.replace(/[:.]/g,'-')}.json`;
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      fileStatus.textContent = `${rows.length}건의 결과와 실행 이력을 저장했습니다`;
    } catch (error) { if (current()) fileStatus.textContent = error.message; }
    finally { if (current()) setFileBusy(false); }
  });
  $('#iv-import').addEventListener('change', async event => {
    const file = event.target.files?.[0];
    if (!file || fileBusy) return;
    setFileBusy(true); ++requestGeneration;
    try {
      const snapshot = await opsResultFileRead(file);
      // Render offscreen strings first. Malformed nested legacy records must not replace the view.
      for (const row of snapshot.analyses) opsInvestigationDetail(row, snapshot.stage2[row.id], {role:'viewer'}, true, snapshot.history[row.id]);
      if (!current()) return;
      archive = snapshot; logReplay = null; data = snapshot; selected = snapshot.selected_id;
      verdictFilter = 'all'; $('#analysis-search').value = '';
      ['analysis-api','analysis-outcome','analysis-ml'].forEach(id => {document.getElementById(id).value='all';});
      updateApis(); draw();
      $('#iv-file-name').textContent = `저장된 결과 / ${file.name} / ${kst(snapshot.exported_at)} / 읽기 전용`;
      $('#iv-file-notice').hidden = false;
      $('#iv-refresh-status').hidden = true;
      fileStatus.textContent = `${snapshot.analyses.length}건을 불러왔습니다. 모델을 다시 실행하지 않았습니다. ES 원본 조회는 별도 연결이 필요합니다.`;
    } catch (error) { if (current()) fileStatus.textContent = `불러오지 못했습니다. ${error.message}`; }
    finally { if (current()) { event.target.value = ''; setFileBusy(false); } }
  });
  $('#iv-file-close').addEventListener('click', async () => {
    if (fileBusy) return;
    setFileBusy(true); ++requestGeneration;
    try {
      const fresh = await api('/api/operations');
      if (!current()) return;
      archive = null; logReplay = null; data = fresh; selected = new URLSearchParams(location.search).get('analysis');
      opsReplaceTrafficLocation({replay:null, analysis:selected});
      verdictFilter = opsInvestigationStatus(fresh.stage2?.[selected]).key === 'skipped' ? 'skipped' : 'all'; $('#analysis-search').value = '';
      ['analysis-api','analysis-outcome','analysis-ml'].forEach(id => {document.getElementById(id).value='all';});
      updateApis(); draw(); $('#iv-file-notice').hidden = true;
      fileStatus.textContent = '현재 서버의 결과를 표시합니다';
    } catch (error) { if (current()) fileStatus.textContent = `현재 결과를 가져오지 못했습니다. ${error.message}`; }
    finally { if (current()) setFileBusy(false); }
  });
  updateApis(); draw(); setTimeout(poll,2000);
  syncLive();
}

// #286: owner field suggestions (#235) on the dashboard. A person picks; saving stores a version and does not
// apply it to the first stage (#288). Only field pointers and scores come from the server, never values.
const OPS_OWNERSHIP = '/api/analyzers/ownership';
const OPS_OWNERSHIP_MAX_BYTES = 2_000_000;
const opsOwnerStatus = {ok: '추천 가능', low_confidence: '확신 낮음', insufficient_traffic: '트래픽 부족', no_candidates: '후보 없음'};
const opsOwnerReason = {close_to_next: '1·2순위 점수가 비슷함', no_login_link: '로그인 근거 없음', low_confidence: '확신 낮음',
  insufficient_traffic: '트래픽 부족', no_candidates: '후보 없음',
  mixed_paths: '같은 자리에 응답 구조가 다른 경로가 있음', covers_other_api: '규칙이 다른 API 경로에도 적용됨',
  missing_on_paths: '1순위 필드가 없는 경로가 있음', inferred_path: '명세 없이 경로 조각을 {id}로 묶음',
  fails_on_paths: '이 로그에 적용하면 소유자를 읽지 못하는 경로가 있음',
  echoes_requester: '후보가 모두 요청자 자신의 ID라 소유자가 아님',
  against_echo: '다른 필드를 요청자 ID로 보고 고른 1순위라 확인 필요',
  reads_others: '남의 것을 보는 게 정상인 API(공개 글)일 수 있음'};
// Why a rule would also read paths it was not ranked on (#292 review): the reason alone does not say which.
const opsOwnerReach = (api, review) => [
  api.hidden_paths ? `응답 구조가 달라 이 API에서 뺀 경로 ${api.hidden_paths}개가 있어요. 이 규칙을 넣으면 그 경로에도 적용돼요.` : '',
  review?.covers?.length ? `이 규칙은 ${review.covers.join(', ')}에도 적용돼요. 그 API의 규칙을 먼저 정하세요.` : '',
  review?.covered_paths ? `이 규칙은 이 로그에서 다른 API의 경로 ${review.covered_paths}개에도 적용돼요(보이지 않는 경로 포함).` : '',
  review?.failed_paths ? `1순위 규칙을 이 로그에 적용하면 경로 ${review.failed_paths}개에서 소유자를 읽지 못해요(다른 API 경로 포함).` : '',
  review?.reason === 'inferred_path' ? '서로 다른 경로를 같은 API로 본 것은 추정이에요. OpenAPI 명세를 등록하면 확실해져요.' : '',
  // #326 review: an echo next to the owner and an owner next to other users' IDs (editors) look the same in a log.
  review?.reason === 'against_echo' ? `몇몇 응답에서 1순위 필드와 요청자 ID로 본 필드(${(review.echoes || []).map(opsOwnerPointer).join(', ')})의 값이 달랐어요. 남의 것을 조회해서 갈렸다면 1순위가 소유자예요. 1순위가 편집자·참여자처럼 다른 사용자 ID를 담는 필드라면 요청자 ID로 본 필드가 소유자예요. 응답을 보고 직접 고르세요.` : '',
  // #309: user IDs that are mostly not the requester's. A rule here makes every normal read "someone else's".
  api.others_owned?.length ? `${api.others_owned.map(opsOwnerPointer).join(', ')}의 값은 사용자 ID인데 대부분 요청자 본인이 아니에요. 게시판·공개 프로필처럼 남의 것을 보는 게 정상인 API라면 규칙을 넣지 않거나 공개 예외(visibility·public)를 함께 넣으세요. 이 로그에 남의 것 조회(공격)가 많아도 이렇게 보여요.` : '',
].filter(Boolean).map((text) => `<li>${safe(text)}</li>`).join('');
const opsOwnerNote = {no_login_link: '로그인 근거 없음', close_to_next: '다음 후보와 비슷', same_for_all_requesters: '모든 요청자에게 같음',
  equals_path_id: '경로 ID와 같음', echoes_requester: '요청자 자신의 ID(소유자 아님)', user_id_of_others: '다른 사용자의 ID',
  against_echo: '요청자 ID로 본 필드와 값이 갈림'};
// #292 4th review: a candidate missing on some paths of its API reads no owner there.
// #309: fields with the same value on every object are one candidate; the others are listed as alternatives.
const opsOwnerNotes = (candidate) => [...candidate.notes.map((note) => (note === 'missing_on_paths'
  ? `이 필드가 없는 경로 ${candidate.missing_paths}개` : opsOwnerNote[note] || note)),
  ...(candidate.same_value?.length ? [`값이 늘 같은 위치: ${candidate.same_value.map(opsOwnerPointer).join(', ')}`] : [])];
// Notes that argue against picking the candidate stand out from the neutral ones.
const OPS_OWNER_WARN = new Set(['no_login_link', 'echoes_requester', 'user_id_of_others', 'missing_on_paths']);
const opsOwnerTags = (candidate) => {
  const texts = opsOwnerNotes(candidate);
  const warn = [...candidate.notes.map((note) => OPS_OWNER_WARN.has(note)), ...(candidate.same_value?.length ? [false] : [])];
  return texts.length ? `<span class="owner-tags">${texts.map((text, at) => `<span class="owner-tag${warn[at] ? ' owner-tag-warn' : ''}">${safe(text)}</span>`).join('')}</span>` : '';
};
// Paths with no spec template are counted, never named, when they may hold a user's name (#292 4th review):
// too little traffic (more traffic shows them) or a segment equal to a user's name in the log (only a spec does).
const opsOwnerHidden = (hidden) => {
  if (!hidden?.paths) return '';
  const named = hidden.named_paths || 0;
  const few = hidden.paths - named;
  return `<p class="hint" data-owner-hidden>명세가 없는 경로 ${safe(hidden.paths)}개(조회 ${safe(hidden.reads)}건)는 경로에 사용자 이름이 들어 있을 수 있어 보여 주지 않아요.`
    + (few ? ` 읽은 사람이 적은 경로 ${safe(few)}개는 후보를 낼 만큼 트래픽이 쌓이면 보여요.` : '')
    + (named ? ` 로그의 사용자 이름과 같은 조각이 있는 경로 ${safe(named)}개는 트래픽과 상관없이 가려요.` : '')
    + ' OpenAPI 명세를 등록하면 모두 보여요.</p>';
};
// #309: with no logins in the configuration the server looks for them in the log. What it found and used is
// shown with a button, because the ranking above already counted on it while the configuration does not have it yet.
const opsOwnerLoginRule = (rule) => `${rule.token ? `토큰 ${rule.token}` : `쿠키 ${rule.cookie}`}${rule.user ? `, 사용자 ID ${rule.user}` : ''}`;
const opsOwnerLogins = (logins, added) => {
  const found = logins?.suggested || [];
  // A login whose user ID place could not be picked: none came back often enough, or several did equally (#309).
  const partial = found.filter((item) => !item.rule.user);
  const place = (item) => `${safe(item.route)}(${safe(opsOwnerLoginRule(item.rule))}${item.user_ambiguous
    ? `, 사용자 ID 후보 ${item.user_candidates.map((candidate) => safe(candidate.user)).join(' · ')}` : ''})`;
  const partialNote = partial.length
    ? `<p class="hint">사용자 ID 위치를 정하지 못한 로그인 경로도 있어요: ${partial.map(place).join(', ')}. 맞는 위치를 logins에 직접 적어 주세요.</p>` : '';
  if (logins?.source === 'inferred' && added) {
    return `<div data-owner-logins><p class="hint">로그에서 찾은 로그인 위치가 설정 JSON의 logins에 들어 있어요. 저장 전에 확인하세요.</p>${partialNote}</div>`;
  }
  if (logins?.source === 'inferred') {
    return '<div class="owner-logins" data-owner-logins><p class="hint">설정에 logins(로그인 응답 위치)가 없어서 로그에서 찾은 로그인 위치로 계산했어요. 맞는지 확인하고 설정에 넣으세요.</p><ul>'
      + found.filter((item) => item.rule.user).map((item) => `<li><code>${safe(item.route)}</code> ${safe(opsOwnerLoginRule(item.rule))} · 로그인 ${safe(item.logins)}번</li>`).join('')
      + `</ul>${partialNote}<div class="backup-actions"><button type="button" id="owner-use-logins">찾은 로그인 위치를 설정에 넣기</button></div></div>`;
  }
  return logins?.source === 'none' && partial.length
    ? `<div data-owner-logins>${partialNote}</div>` : '';
};
const opsOwnerPointer = (rule) => (rule.query ? `?${rule.query}` : rule.items ? `${rule.items}[]${rule.owner}` : rule.owner);
// owners·logins always, selves (#282) only when the configuration has it, so a save or download keeps it.
const opsOwnerConfig = (source) => ({owners: {...(source.owners || {})}, logins: {...(source.logins || {})},
  ...(source.selves ? {selves: {...source.selves}} : {})});
// #326 review: the login rules (logins·selves) a suggestion was computed with, in one text whatever the key order.
// Once the JSON's differ, the scores and the confident picks belong to the old rules.
const opsOwnerSorted = (value) => (value && typeof value === 'object' && !Array.isArray(value)
  ? Object.fromEntries(Object.keys(value).sort().map((key) => [key, opsOwnerSorted(value[key])])) : value);
const opsOwnerRuleOrder = (rules) => Object.fromEntries(Object.entries(rules || {})
  .map(([route, rule]) => [route, opsOwnerSorted(rule)]));
const opsOwnerBasis = (source) => JSON.stringify({
  logins: opsOwnerRuleOrder(source?.logins), selves: opsOwnerRuleOrder(source?.selves),
});
// Rules found in the log fill only the routes the person has not written; their own rule is kept (#326 review).
const opsOwnerAddLogins = (mine, found) => ({...(found || {}), ...(mine || {})});
// Picking a candidate replaces only the field (#292 review): the same field keeps the person's rule as it is, and a
// new field keeps the reviewed read policy and, while the list (`items`) is the same, the public exception.
// `dropped` names the exception the change removed, so the page can say so before a save.
function opsOwnerPick(current, rule) {
  if (opsOwnerSame(current, rule)) return {rule: {...current}, dropped: false};
  const next = {...rule};
  if (current?.read_access === 'owner_only' || current?.read_access === 'authenticated') {
    delete next.owner_only;
    next.read_access = current.read_access;
  } else if (current && typeof current.owner_only === 'boolean') {
    delete next.read_access;
    next.owner_only = current.owner_only;
  }
  const exception = !!current && (current.visibility !== undefined || current.public !== undefined);
  const sameList = !!current && (current.items || '') === (rule.items || '');
  if (exception && sameList) Object.assign(next, {visibility: current.visibility, public: current.public});
  return {rule: next, dropped: exception && !sameList};
}
const opsOwnerDroppedNote = (apis) => (apis.length
  ? `공개 글 예외(visibility·public)가 빠졌어요: ${apis.join(', ')}. 목록 위치가 바뀌어서예요. 저장 전에 설정 JSON을 확인하세요.` : '');
const opsOwnerSame = (left, right) => !!left && !!right && left.owner === right.owner && (left.items || '') === (right.items || '')
  && (left.query || '') === (right.query || '');
const opsOwnerReadAccess = (rule) => rule?.read_access === 'owner_only' || rule?.read_access === 'authenticated'
  ? rule.read_access : rule?.owner_only === true ? 'owner_only' : '';
// #313: a request query name as the target identity (#282 `query` rule), for APIs whose response holds no owner.
const OPS_QUERY_KEY = /^[^\s=&?#]+$/;  // same as ownership_settings.QUERY_KEY
function opsOwnerQuery(current, name) {
  const next = {query: name};
  if (current?.read_access === 'owner_only' || current?.read_access === 'authenticated') {
    next.read_access = current.read_access;
  } else if (current && typeof current.owner_only === 'boolean') {
    next.owner_only = current.owner_only;
  }
  return {rule: next, dropped: !!current && (current.visibility !== undefined || current.public !== undefined)};
}

// The reason is one short line under the API; the longer advice gets its own full-width row below (#309).
function opsOwnerRow(api, index, current, review) {
  const reason = review ? `<p class="owner-review"><span class="owner-badge">검토 필요</span> ${safe(opsOwnerReason[review.reason] || review.reason)}</p>` : '';
  const advice = opsOwnerReach(api, review);
  const options = api.candidates.map((candidate, at) => `<label class="owner-option"><input type="radio" name="owner-${index}" value="${at}"${opsOwnerSame(candidate.rule, current) ? ' checked' : ''}>`
    + `<code>${safe(opsOwnerPointer(candidate.rule))}</code> <span class="owner-score">점수 ${safe(candidate.score.toFixed(3))}</span>${opsOwnerTags(candidate)}</label>`);
  const kept = current && !current.query && !api.candidates.some((candidate) => opsOwnerSame(candidate.rule, current))
    ? `<label class="owner-option"><input type="radio" name="owner-${index}" value="current" checked><code>${safe(opsOwnerPointer(current))}</code> <span class="hint-inline">지금 설정(후보에 없음)</span></label>` : '';
  const query = `<label class="owner-option"><input type="radio" name="owner-${index}" value="query"${current?.query ? ' checked' : ''}>요청 쿼리 값과 비교 `
    + `<input type="text" class="owner-query" data-owner-query="${index}" value="${safe(current?.query || '')}" placeholder="username" spellcheck="false" aria-label="${safe(api.api_id)} 대상 신원 쿼리 이름">`
    + ` <span class="hint-inline">응답에 소유자가 없고 요청 쿼리가 대상 사용자를 가리킬 때(예: ?username=)</span></label>`;
  const none = `<p class="hint owner-none" data-owner-none="${index}"${current ? ' hidden' : ''}>소유자 신호 없음: 이 API는 요청자와 소유자를 비교하지 않아요.</p>`;
  return `<tr${advice ? ' class="owner-has-advice"' : ''}><th scope="row"><code>${safe(api.api_id)}</code><p class="hint">${safe(opsOwnerStatus[api.status] || api.status)} · 요청자 ${safe(api.actors)}명 · 조회 ${safe(api.reads)}건</p>${reason}</th>`
    + `<td><fieldset class="owner-choices"><legend class="sr-only">${safe(api.api_id)} 소유자 필드</legend>`
    + `<label class="owner-option"><input type="radio" name="owner-${index}" value="none"${current ? '' : ' checked'}>넣지 않음</label>${kept}${options.join('')}${query}</fieldset>${none}`
    + `<label class="owner-policy">읽기 정책 <select data-read-access="${index}"${current ? '' : ' disabled'}>`
    + `<option value=""${opsOwnerReadAccess(current) === '' ? ' selected' : ''}>미검토</option>`
    + `<option value="owner_only"${opsOwnerReadAccess(current) === 'owner_only' ? ' selected' : ''}>소유자만 조회</option>`
    + `<option value="authenticated"${opsOwnerReadAccess(current) === 'authenticated' ? ' selected' : ''}>인증 사용자의 타인 조회 허용</option></select>`
    + `<span class="hint-inline">실제 API 정책을 확인한 뒤 고르세요. 미검토는 허용이나 금지로 추정하지 않아요.</span></label></td></tr>`
    + (advice ? `<tr class="owner-advice-row"><td colspan="2"><div class="owner-advice"><p class="owner-advice-title">확인할 점</p><ul>${advice}</ul></div></td></tr>` : '');
}

// #288: what the first stage uses now, in words. Colour only marks a warning; the dot of "적용 중" uses the accent.
function opsOwnerApplied(view) {
  if (view.active.source === 'saved') return {tone: 'on', label: '적용 중'};
  if (view.active.source === 'env') return {tone: 'off', label: '서버 파일 설정'};
  return {tone: 'off', label: '꺼짐'};
}
const opsOwnerPill = (state) => `<span class="owner-pill owner-pill-${safe(state.tone)}"><span aria-hidden="true"></span>${safe(state.label)}</span>`;
const opsOwnerApis = (config) => Object.keys(config?.owners || {}).length;
// A saved version by its order and time, not its random id (#288).
const opsOwnerName = (saved) => `${saved.number}번째 저장본(${kst(saved.at).slice(5, 16)})`;
const OPS_OWNER_GUIDE = `<aside class="owner-guide" aria-label="사용 방법"><details id="owner-guide-box"><summary>사용 방법</summary><ol>
  <li><strong>소유자 필드 추천 받기</strong><span>로그로 후보를 받아요</span></li>
  <li><strong>후보 고르기</strong><span>API마다 필드를 골라요</span></li>
  <li><strong>서버에 저장</strong><span>저장만으론 바뀌지 않아요</span></li>
  <li><strong>소유자 판정 켜기</strong><span>다음 수집부터 적용돼요</span></li>
  <li><strong>적용 후 확인</strong><span>'확인 필요'면 다시 골라요</span></li></ol></details></aside>`;
// #288: after a configuration is applied, how its stored reads came out and why a field may be wrong.
const opsOwnerWarning = {
  mostly_other: (limits) => `남의 것이 ${Math.round(limits.other * 100)}% 이상이에요. 객체 ID처럼 매번 다른 값을 골랐을 수 있어요(오탐 위험).`,
  same_owner: () => '요청자가 여럿인데 소유자 값이 모두 같아요. workspaceId처럼 모두에게 같은 값을 골랐을 수 있어요(미탐 위험).',
  no_owner: (limits) => `소유자 값이 없는 응답이 ${Math.round(limits.no_owner * 100)}% 이상이에요. 위치가 틀렸을 수 있어요.`,
};
const opsPercent = (part, whole) => whole ? `${Math.round(part / whole * 100)}%` : '-';
function opsOwnerCheck(view) {
  const rows = view.check || [];
  if (view.active?.source === 'none') return '<p class="hint">지금 쓰는 소유자 설정이 없어 확인할 것이 없어요.</p>';
  if (!rows.length) return '<p class="hint">지금 설정으로 판정한 조회가 아직 없어요. 다음 수집 뒤에 다시 보세요.</p>';
  const limits = view.limits;
  return `<details class="owner-more"><summary>어떻게 세나요?</summary><p class="hint">최근 수집 묶음에서 지금 설정으로 계산해 저장된 조회만 셉니다. 그 전 설정의 조회는 섞지 않아요. 성공(2xx) 조회를 남의 것, 내 것, 확인 불가(로그인 연결 전, 공개, 본문 없음, 소유자 값 없음)로 나누고, 소유자 값은 보여 주지 않아요. 성공 조회가 ${limits.reads}건 이상이고 로그인으로 확인한 요청자가 ${limits.requesters}명 이상일 때 경고를 판단해요.</p></details>`
    + `<div class="table-wrap" tabindex="0" role="region" aria-label="API별 소유자 판정 결과"><table class="owner-check"><thead><tr><th scope="col">API</th><th scope="col">상태</th><th scope="col">성공 조회</th><th scope="col">남의 것</th><th scope="col">내 것</th><th scope="col">확인 불가</th></tr></thead><tbody>`
    + rows.map((row) => {
      const status = row.warnings.length ? {tone: 'warn', label: '확인 필요'} : row.enough ? {tone: 'ok', label: '정상'} : {tone: 'off', label: '판단 보류'};
      const note = row.warnings.length ? `<ul class="owner-warnings">${row.warnings.map((code) => `<li>${safe(opsOwnerWarning[code](limits))}</li>`).join('')}</ul>`
        : row.enough ? '' : `<p class="hint">성공 조회 ${safe(limits.reads)}건 미만</p>`;
      return `<tr><th scope="row"><code>${safe(row.api_id)}</code><p class="hint">요청자 ${safe(row.requesters)}명 확인</p></th>`
        + `<td>${opsOwnerPill(status)}${note}</td><td>${safe(row.success)}</td>`
        + `<td>${safe(row.other)} <span class="hint-inline">${opsPercent(row.other, row.success)}</span></td>`
        + `<td>${safe(row.mine)} <span class="hint-inline">${opsPercent(row.mine, row.success)}</span></td>`
        + `<td>${safe(row.unknown)} <span class="hint-inline">${opsPercent(row.unknown, row.success)}</span></td></tr>`;
    }).join('') + '</tbody></table></div>';
}

async function renderOwnership(user) {
  if (user.role !== 'admin') { $('#page').textContent = '관리자만 소유자 필드를 관리할 수 있어요.'; return; }
  $('#page-title').textContent = '소유자 필드';
  let view = await api(OPS_OWNERSHIP);
  let result = null;
  let originals = {};  // each API's rule when the table was drawn (the "지금 설정" choice)
  let lastRun = null;  // the log of the last suggestion, to compute it again after the login rules change
  let busy = false;
  const start = view.saved?.config || view.running || {owners: {}, logins: {}};
  let config = opsOwnerConfig(start);
  $('#page').innerHTML = `<div class="owner-layout"><div class="grid owner-page">${card('지금 상태', `<div class="owner-status-head"><span id="owner-badge"></span><p id="owner-summary"></p><button type="button" id="owner-switch" class="owner-btn"></button></div>`
      + `<div id="owner-switch-confirm" class="owner-confirm" role="alert" hidden><span id="owner-switch-question"></span><button type="button" id="owner-switch-yes" class="owner-btn">켜기</button><button type="button" id="owner-switch-no" class="owner-btn secondary">취소</button></div>`
      + `<p id="owner-gateway-error" class="form-error" role="alert"></p><p id="owner-switch-status" class="hint" role="status"></p>`
      + `<details class="owner-more"><summary>기록 보기</summary><ul id="owner-state" class="owner-state"></ul></details>`, {wide: true})}
    ${card('적용 후 확인', '<div id="owner-check"></div>', {wide: true})}
    ${card('소유자 필드 추천 받기', `<div class="backup-actions"><button type="button" id="owner-server"${view.server_log ? '' : ' disabled title="서버에 AP_EYE_GATEWAY_LOG가 없어요"'}>서버 로그로 추천</button>
      <button type="button" id="owner-select">로그 파일 올려 추천</button><input type="file" id="owner-file" class="sr-only" accept=".log,.jsonl,.json,text/plain"></div>
      <p id="owner-source" role="status"></p>`, {wide: true})}
    ${card('API별 후보', '<div id="owner-table"><p class="hint">추천을 받으면 API마다 후보 최대 3개와 점수가 보여요. 점수와 표시는 참고용이고, 고르는 것은 사람이에요.</p></div>', {wide: true})}
    ${card('소유자 설정', `<p class="hint">후보를 고르면 owners가 바뀌어요. logins(로그인 응답 위치)는 직접 고칠 수 있고, 다시 추천받을 때 로그인 근거로 쓰여요. 신원 확인 API는 아래 카드에서 고쳐요.</p>
      <label for="owner-config" class="owner-config-label">설정 JSON</label><textarea id="owner-config" class="ops-json" rows="14" spellcheck="false"></textarea>
      <p id="owner-config-error" class="form-error" role="alert"></p>
      <p id="owner-save-note" class="hint"></p>
      <div class="backup-actions"><button type="button" id="owner-save">서버에 저장</button><button type="button" id="owner-download">설정 파일 내려받기</button></div>
      <p id="owner-status" role="status"></p>`, {wide: true})}
    ${card('요청자 신원 확인 API (selves)', `<p class="hint">요청 쿼리 값과 비교하는 API는 요청자가 누구인지 알아야 해요. 요청자가 자기 정보를 조회하는 API와 응답에서 사용자 이름이 있는 위치를 적어요(예: <code>GET /api/profile</code> · <code>/user/username</code>). 바꾸면 위 설정 JSON에 들어가고, 저장은 위에서 해요.</p>
      <div id="owner-selves" class="owner-selves"></div><div class="backup-actions"><button type="button" id="owner-selves-add" class="owner-btn secondary">신원 확인 API 추가</button></div>`, {wide: true})}</div>${OPS_OWNER_GUIDE}</div>`;
  $('#owner-guide-box').open = window.matchMedia('(min-width: 1101px)').matches;  // beside the page; folded above it on narrow screens
  const textarea = $('#owner-config');
  const say = (text) => { $('#owner-status').textContent = text; };
  const showConfig = () => { textarea.value = JSON.stringify(config, null, 2); $('#owner-config-error').textContent = ''; };
  // #313: selves rows mirror config.selves; the server checks the pointer on save, as for the JSON.
  const selfRow = (key = '', user = '') => `<div class="owner-self" data-owner-self>`
    + `<input type="text" data-self-key value="${safe(key)}" placeholder="GET /api/profile" spellcheck="false" aria-label="신원 확인 API">`
    + `<input type="text" data-self-user value="${safe(user)}" placeholder="/user/username" spellcheck="false" aria-label="응답의 사용자 이름 위치">`
    + `<button type="button" class="secondary" data-self-remove>삭제</button></div>`;
  const readSelves = () => Object.fromEntries([...$('#owner-selves').querySelectorAll('[data-owner-self]')]
    .map((row) => [row.querySelector('[data-self-key]').value.trim(), row.querySelector('[data-self-user]').value.trim()])
    .filter(([key]) => key).map(([key, user]) => [key, {...(config.selves?.[key] || {}), user}]));
  const drawSelves = () => {
    // Redraw only when the JSON changed them, so a row being edited is not replaced (see syncChoices).
    if (JSON.stringify(readSelves()) === JSON.stringify(config.selves || {})) return;
    $('#owner-selves').innerHTML = Object.entries(config.selves || {}).map(([key, rule]) => selfRow(key, rule?.user || '')).join('');
  };
  const applySelves = () => {
    if (!readConfig()) return;
    const selves = readSelves();
    if (Object.keys(selves).length) config.selves = selves; else delete config.selves;
    showConfig();
  };
  $('#owner-selves').addEventListener('change', applySelves);
  $('#owner-selves').addEventListener('click', (event) => {
    if (!event.target.matches('[data-self-remove]')) return;
    event.target.closest('[data-owner-self]').remove();
    applySelves();
  });
  $('#owner-selves-add').addEventListener('click', () => {
    $('#owner-selves').insertAdjacentHTML('beforeend', selfRow());
    $('#owner-selves').lastElementChild.querySelector('[data-self-key]').focus();
  });
  const showState = () => {
    const saved = view.saved;
    const apis = opsOwnerApis(saved?.config);
    const fileApis = opsOwnerApis(view.running);
    const using = view.active.source === 'saved' ? `${opsOwnerName(saved)} · API ${apis}개`
      : view.active.source === 'env' ? `서버 파일(AP_EYE_OWNERSHIP) 설정 · API ${fileApis}개` : '없음(소유자 판정 안 함)';
    $('#owner-badge').innerHTML = opsOwnerPill(opsOwnerApplied(view));
    let summary;
    if (view.active.source === 'saved') summary = `${using}로 판정하고 있어요.`;
    else if (saved && !apis) summary = `${opsOwnerName(saved)}에 고른 API가 없어요. 후보를 고르고 다시 저장하세요.`;
    else if (saved) summary = `${opsOwnerName(saved)} · API ${apis}개가 저장돼 있어요. 켜면 다음 수집부터 적용돼요.`;
    else if (view.active.source === 'env') summary = `${using}로 판정하고 있어요. 대시보드에 저장한 설정은 없어요.`;
    else summary = '저장된 설정이 없어요. 사용 방법을 따라 소유자 필드를 골라 저장하세요.';
    $('#owner-summary').textContent = summary;
    $('#owner-gateway-error').textContent = view.gateway.error
      ? `${view.gateway.error}. 통합 서비스 게이트웨이는 이전 설정으로 소유자를 계산하고 있을 수 있어요. 서버 로그와 공유 볼륨을 확인하세요.` : '';
    const changed = view.switch.at ? ` (마지막 변경 ${kst(view.switch.at)} · ${view.switch.username})` : '';
    const lines = [saved ? `저장본: ${opsOwnerName(saved)} · ${saved.username} · API ${apis}개 · ${view.applied ? '적용 중' : '적용 안 됨'}` : '저장된 설정 없음',
      `소유자 판정 사용: ${view.switch.enabled ? '켜짐' : '꺼짐'}${changed}`, `지금 1차 선별기가 쓰는 설정: ${using}`];
    if (view.switch.enabled && !saved) lines.push('스위치가 켜져 있지만 저장된 설정이 없어 서버 파일 설정을 써요.');
    $('#owner-state').innerHTML = lines.map((line) => `<li>${safe(line)}</li>`).join('');
    const button = $('#owner-switch');
    button.textContent = view.switch.enabled ? '소유자 판정 끄기' : '소유자 판정 켜기';
    button.classList.toggle('secondary', view.switch.enabled);
    button.disabled = !view.switch.enabled && !apis;
    button.title = button.disabled ? (saved ? '저장본에 고른 API가 없어요' : '먼저 설정을 서버에 저장하세요') : '';
    $('#owner-check').innerHTML = opsOwnerCheck(view);
    $('#owner-save-note').textContent = view.switch.enabled ? '소유자 판정이 켜져 있어요. 저장하면 다음 수집부터 바로 이 설정으로 판정해요.' : '';
  };
  const setSwitch = async (enabled) => {
    if (busy) return;
    busy = true;
    $('#owner-switch-confirm').hidden = true;
    $('#owner-switch-status').textContent = enabled ? '켜는 중…' : '끄는 중…';
    try {
      view = await opsPost(`${OPS_OWNERSHIP}/switch`, {enabled});
      showState();
      $('#owner-switch-status').textContent = enabled ? `켰어요. 다음 수집부터 ${opsOwnerName(view.saved)}으로 판정해요.`
        : `껐어요. 다음 수집부터 ${view.active.source === 'env' ? '서버 파일 설정으로' : '소유자 판정 없이'} 돌아가요.`;
    } catch (error) { $('#owner-switch-status').textContent = error.message; } finally { busy = false; }
  };
  $('#owner-switch').addEventListener('click', () => {
    if (view.switch.enabled) { setSwitch(false); return; }
    $('#owner-switch-question').textContent = `${kst(view.saved.at).slice(5, 16)}에 저장한 소유자 필드 설정을 1차 선별에 적용할까요? 다음에 수집하는 요청부터 적용돼요.`;
    $('#owner-switch-confirm').hidden = false;
    $('#owner-switch-yes').focus();
  });
  $('#owner-switch-yes').addEventListener('click', () => setSwitch(true));
  $('#owner-switch-no').addEventListener('click', () => { $('#owner-switch-confirm').hidden = true; $('#owner-switch').focus(); });
  const readConfig = () => {
    try {
      const parsed = JSON.parse(textarea.value);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error();
      // An array or other non-object section is refused here, not turned into {} (#292 review: owners: [] saved as empty).
      const bad = ['owners', 'logins', 'selves'].filter((name) => parsed[name] !== undefined && parsed[name] !== null
        && (typeof parsed[name] !== 'object' || Array.isArray(parsed[name])));
      if (bad.length) {
        $('#owner-config-error').textContent = `${bad.join(', ')}는 { }로 감싼 객체여야 해요.`;
        return null;
      }
      config = {...parsed, owners: {...(parsed.owners || {})}, logins: {...(parsed.logins || {})}};
      $('#owner-config-error').textContent = '';
      return config;
    } catch {
      $('#owner-config-error').textContent = '설정 JSON을 읽을 수 없어요. 괄호와 쉼표를 확인하세요.';
      return null;
    }
  };
  const opsOwnerStale = () => !!result?.bases && !result.bases.includes(opsOwnerBasis(config));
  // The reviewed read policy follows the chosen owner field and is disabled for "넣지 않음".
  const syncReadAccess = () => {
    if (!result || result.status !== 'ok') return;
    result.apis.forEach((row, index) => {
      const select = $('#owner-table').querySelector(`select[data-read-access="${index}"]`);
      if (!select) return;
      const rule = config.owners[row.api_id];
      select.disabled = !rule;
      select.value = opsOwnerReadAccess(rule);
      $('#owner-table').querySelector(`[data-owner-none="${index}"]`).hidden = !!rule;
    });
  };
  // #313: the query option takes the typed name; an empty or malformed name is refused, not saved as a rule.
  const pickQuery = (index) => {
    const row = result.apis[index];
    const name = $('#owner-table').querySelector(`input[data-owner-query="${index}"]`).value.trim();
    if (!OPS_QUERY_KEY.test(name)) {
      say(`${row.api_id}: 쿼리 이름을 적어 주세요(공백·=·&·?·# 없이, 예: username).`);
      return false;
    }
    const picked = opsOwnerQuery(config.owners[row.api_id], name);
    config.owners[row.api_id] = picked.rule;
    say(opsOwnerDroppedNote(picked.dropped ? [row.api_id] : []));
    return true;
  };
  const drawTable = () => {
    if (!result) return;
    if (result.status === 'no_body') {
      $('#owner-table').innerHTML = '<p class="hint">이 로그에는 응답 본문이 남은 줄이 없어 추천할 수 없어요. 통합 서비스(evidence.js) 로그라면 log.js 형식 로그를 올려 주세요.</p>';
      return;
    }
    const loginRules = Object.entries(result.draft?.logins || {});
    const stale = opsOwnerStale();
    const logins = stale
      ? '<div class="owner-stale" role="status" data-owner-logins><p>설정 JSON의 로그인 위치(logins·selves)가 추천받을 때와 달라요. 아래 점수와 확신은 이전 로그인 위치로 계산한 거예요.</p>'
        + '<div class="backup-actions"><button type="button" id="owner-rerun">바뀐 로그인 위치로 다시 추천</button></div></div>'
      : opsOwnerLogins(result.logins, loginRules.length > 0
        && loginRules.every(([route, rule]) => JSON.stringify(config.logins[route]) === JSON.stringify(rule)));
    const useLogins = () => {
      $('#owner-rerun')?.addEventListener('click', () => run(lastRun.body, lastRun.label));
      $('#owner-use-logins')?.addEventListener('click', () => {
        if (!readConfig()) return;
        if (opsOwnerStale()) { drawTable(); return; }
        config.logins = opsOwnerAddLogins(config.logins, result.draft.logins);
        say('찾은 로그인 위치를 설정 JSON의 logins에 넣었어요. 저장 전에 확인하세요.');
        showConfig();
        drawTable();
      });
    };
    if (!result.apis.length) {
      $('#owner-table').innerHTML = logins + (result.hidden?.paths ? '' : '<p class="hint">본문이 남은 성공 GET 조회가 없어 후보를 낼 API가 없어요.</p>')
        + opsOwnerHidden(result.hidden);
      useLogins();
      return;
    }
    const review = Object.fromEntries(result.review.map((row) => [row.api_id, row]));
    originals = Object.fromEntries(result.apis.map((row) => [row.api_id, config.owners[row.api_id]]));
    const confident = stale ? 0 : Object.keys(result.draft.owners).length;
    $('#owner-table').innerHTML = logins + (confident ? `<div class="backup-actions"><button type="button" id="owner-pick-confident">확신 있는 후보 ${confident}개 모두 고르기</button></div>` : '')
      + `<div class="table-wrap" tabindex="0"><table class="owner-table"><thead><tr><th scope="col">API</th><th scope="col">소유자 필드 후보</th></tr></thead><tbody>`
      + result.apis.map((row, index) => opsOwnerRow(row, index, config.owners[row.api_id], review[row.api_id])).join('') + '</tbody></table></div>'
      + opsOwnerHidden(result.hidden);
    $('#owner-table').querySelectorAll('input[type="radio"]').forEach((input) => input.addEventListener('change', () => {
      if (!readConfig()) { input.checked = false; return; }
      const row = result.apis[Number(input.name.slice('owner-'.length))];
      if (input.value === 'none') delete config.owners[row.api_id];
      else if (input.value === 'current') config.owners[row.api_id] = {...originals[row.api_id]};
      else if (input.value === 'query') { if (!pickQuery(Number(input.name.slice('owner-'.length)))) { syncChoices(); return; } }
      else {
        const picked = opsOwnerPick(config.owners[row.api_id], row.candidates[Number(input.value)].rule);
        config.owners[row.api_id] = picked.rule;
        say(opsOwnerDroppedNote(picked.dropped ? [row.api_id] : []));
      }
      showConfig();
      syncReadAccess();
    }));
    $('#owner-table').querySelectorAll('input[data-owner-query]').forEach((box) => box.addEventListener('change', () => {
      if (!readConfig()) return;
      const index = Number(box.dataset.ownerQuery);
      if (!pickQuery(index)) return;
      $('#owner-table').querySelector(`input[name="owner-${index}"][value="query"]`).checked = true;
      showConfig();
      syncReadAccess();
    }));
    $('#owner-table').querySelectorAll('select[data-read-access]').forEach((select) => select.addEventListener('change', () => {
      if (!readConfig()) { syncReadAccess(); return; }
      const rule = config.owners[result.apis[Number(select.dataset.readAccess)].api_id];
      if (!rule) { syncReadAccess(); return; }
      delete rule.owner_only;
      if (select.value) rule.read_access = select.value; else delete rule.read_access;
      showConfig();
    }));
    useLogins();
    $('#owner-pick-confident')?.addEventListener('click', () => {
      if (!readConfig()) return;
      if (opsOwnerStale()) { say('로그인 위치가 바뀌어 이전 추천의 확신을 쓸 수 없어요. 다시 추천받으세요.'); drawTable(); return; }
      const dropped = [];
      Object.entries(result.draft.owners).forEach(([apiId, rule]) => {
        const picked = opsOwnerPick(config.owners[apiId], rule);
        config.owners[apiId] = picked.rule;
        if (picked.dropped) dropped.push(apiId);
      });
      // The confidence came from the login locations found in the log (#309); the rules need them too.
      const inferred = result.logins?.source === 'inferred';
      if (inferred) config.logins = opsOwnerAddLogins(config.logins, result.draft.logins);
      say([inferred ? '확신의 근거가 된 로그인 위치도 logins에 넣었어요.' : '', opsOwnerDroppedNote(dropped)].filter(Boolean).join(' '));
      showConfig();
      drawTable();
    });
  };
  const run = async (body, label) => {
    if (busy) return;
    const current = readConfig();
    if (!current) return;
    busy = true;
    $('#owner-source').textContent = `${label}: 추천 계산 중…`;
    try {
      const load = () => opsPost(`${OPS_OWNERSHIP}/suggest`, {...body, config: current});
      result = result ? await load() : await opsLoadRows($('#owner-table'), load, 'API별 후보를 불러오는 중', 2);
      lastRun = {body, label};
      // What the server ranked with: the rules sent, or, when it found them in the log, those too (#326 review).
      result.bases = [opsOwnerBasis(current)];
      if (result.logins?.source === 'inferred') {
        result.bases.push(opsOwnerBasis({...current, logins: opsOwnerAddLogins(current.logins, result.draft?.logins)}));
      }
      const source = result.source;
      $('#owner-source').textContent = `${label}: 읽은 줄 ${source.parsed}개(해석 실패 ${source.failed}개${source.truncated ? ', 최근 부분만' : ''}) · 본문이 남은 줄 ${result.log.with_body}개 · API ${result.apis.length}개`
        + (result.status === 'ok' ? ` · 확신 있는 API ${Object.keys(result.draft.owners).length}개, 검토 필요 ${result.review.length}개` : '');
      drawTable();
    } catch (error) {
      $('#owner-source').textContent = `${label}: ${error.message}`;
    } finally { busy = false; }
  };
  $('#owner-server').addEventListener('click', () => run({}, '서버 로그'));
  $('#owner-select').addEventListener('click', () => $('#owner-file').click());
  $('#owner-file').addEventListener('change', async () => {
    const file = $('#owner-file').files[0];
    $('#owner-file').value = '';
    if (!file) return;
    if (file.size > OPS_OWNERSHIP_MAX_BYTES) { $('#owner-source').textContent = '올린 로그는 2MB 이하여야 해요. 최근 부분만 잘라 올려 주세요.'; return; }
    await run({text: await file.text()}, `올린 로그(${file.name})`);
  });
  // Editing the JSON (e.g. logins) only moves the radio marks. Redrawing the table here would replace a button
  // the person is about to click, because the textarea's change event fires as focus leaves it.
  const syncChoices = () => {
    if (!result || result.status !== 'ok') return true;
    return result.apis.every((row, index) => {
      const rule = config.owners[row.api_id];
      const at = row.candidates.findIndex((candidate) => opsOwnerSame(candidate.rule, rule));
      const value = !rule ? 'none' : rule.query ? 'query' : at >= 0 ? String(at) : opsOwnerSame(rule, originals[row.api_id]) ? 'current' : '';
      if (rule?.query) $('#owner-table').querySelector(`input[data-owner-query="${index}"]`).value = rule.query;
      const input = $('#owner-table').querySelector(`input[name="owner-${index}"][value="${value}"]`);
      if (input) input.checked = true;
      return !!input;
    });
  };
  // Except when the login rules change: the confident button must go, or come back (#326 review).
  textarea.addEventListener('change', () => {
    if (!readConfig()) return;
    drawSelves();
    const stale = opsOwnerStale();
    if (result && stale !== !!$('#owner-rerun')) { drawTable(); return; }
    if (syncChoices()) syncReadAccess(); else drawTable();
  });
  $('#owner-save').addEventListener('click', async () => {
    const current = readConfig();
    if (!current || busy) return;
    busy = true;
    say('저장 중…');
    try {
      view = await opsPost(OPS_OWNERSHIP, {config: current, revision: view.saved?.id ?? null});
      config = opsOwnerConfig(view.saved.config);
      showConfig();
      drawSelves();
      showState();
      say(view.applied ? `${opsOwnerName(view.saved)}으로 저장했어요. 소유자 판정이 켜져 있어 다음 수집부터 이 설정을 써요.`
        : `${opsOwnerName(view.saved)}으로 저장했어요. 적용하려면 위에서 소유자 판정을 켜세요.`);
      opsHighlight($('#owner-state'));
    } catch (error) { say(error.message); } finally { busy = false; }
  });
  // The file can go to AP_EYE_OWNERSHIP, so it passes the same server checks as a save first.
  $('#owner-download').addEventListener('click', async () => {
    const current = readConfig();
    if (!current || busy) return;
    busy = true;
    try {
      const checked = await opsPost(`${OPS_OWNERSHIP}/check`, {config: current});
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([JSON.stringify(checked.config, null, 2) + '\n'], {type: 'application/json'}));
      // The time of the download (the page may hold unsaved edits), so several files are told apart.
      link.download = `ownership-${kst(new Date().toISOString()).slice(0, 16).replace(' ', '-').replace(':', '')}.json`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      say('설정 파일을 내려받았어요.');
    } catch (error) { say(error.message); } finally { busy = false; }
  });
  showConfig();
  drawSelves();
  showState();
}

async function renderOps(user, path) {
  if (path === '/traffic') {
    const params = new URLSearchParams(location.search);
    const replay = params.get('replay');
    const data = await api('/api/operations');
    if (!replay) return opsMountInvestigation(user, data);
    const replayData = await api(`/api/traffic/log-replays/${encodeURIComponent(replay)}`);
    return opsMountInvestigation(user, {...replayData, log_replay:data.log_replay,
      log_replay_hosted:data.log_replay_hosted}, replay);
  } else if (path === '/analyzers') {
    const data = await api('/api/operations');
    $('#page-title').textContent = '트래픽 규칙';
    const {draft, notice, sourceName, activeRules} = user.role === 'admin' ? opsTakeBackupDraft(data) : {draft: null, notice: ''};
    const changeSummary = draft ? opsRuleChanges(activeRules || data.rules, draft) : '';
    const sameRules = draft && opsSameConfig(activeRules || data.rules, draft);
    const otherChanges = changeSummary === '추가: 없음, 수정: 없음, 삭제: 없음, 기준값, 변수, 구간 설정: 동일';
    $('#page').innerHTML = (draft ? `<div id="ops-loaded-backup" class="backup-loaded" role="status"><strong>백업 불러옴, ${safe(sourceName)}</strong><p>현재 적용본과 비교한 ${sameRules ? '변경 없음' : `변경 사항: ${otherChanges ? '기타 설정이 다릅니다' : safe(changeSummary)}`}</p><span>아직 적용되지 않았습니다. 내용을 확인한 뒤 ‘규칙 적용’을 누르고 경고를 확인해야 적용됩니다.</span></div>` : '')
      + (user.role === 'admin' ? `<nav class="page-links" aria-label="규칙 관련 화면"><span class="backup-shortcut"><a href="/analyzers/backups">규칙 백업</a></span><span class="backup-shortcut"><a href="/analyzers/ml-models">ML 모델</a></span><span class="backup-shortcut"><a href="/analyzers/ownership">소유자 필드</a></span></nav>` : '')
      + (notice ? `<p class="form-error" role="status">${safe(notice)}</p>` : '')
      + (user.role === 'viewer' ? card('현재 규칙', opsRuleList(data.rules, false)) : opsReplayForm(user, draft ? {...data, rules: draft} : data, user.role === 'admin'))
      + `<div id="ops-rule-history">${opsRuleHistory(data.rule_history)}</div>`
      + '<details class="analyzer-connections"><summary>추가 분석기 연결 상태</summary>' + data.analyzers.filter((item) => item.name !== 'baseline-rules').map((item) => `<p>${safe(item.name)}, ${safe(item.meaning)}</p>`).join('') + '</details>';
    opsBindReplay(data, user.role === 'admin', draft, activeRules);
  } else {
    const data = await api('/api/operations');
    $('#page-title').textContent = '능동 검사';
    $('#page').innerHTML = card('읽기 검사', opsCandidateForm(user), { info: '등록된 계정 두 개로 후보를 찾고, 마지막 승인 후에만 실제 읽기 요청을 보냅니다.' }) + `<details class="candidate-manual"><summary>고급: JSON으로 직접 검사 설정</summary>${card('수동 설정 검사', opsScanForm(user))}</details>` + card('검사 결과', '<div id="ops-scan-results"></div>', { period: '최근 50회' }).replace('</header>', '<span id="ops-scan-list-status" class="header-status" role="status">자동 갱신 중</span></header>');
    opsMountScanList(user, data.scans);
    opsBindScan(); opsBindCandidates();
  }
  if (path !== '/traffic') opsBindStates();
}


function opsCandidateForm(user) {
  if (user.role !== 'admin') return '<p>관리자만 후보를 검토하고 승인할 수 있습니다.</p>';
  return `<form id="candidate-form" class="ops-form candidate-workflow">
    <div class="candidate-layout">
      <section class="candidate-section"><h3><span>1</span> 검사 범위</h3>
        <label>등록된 대상<select name="target" required disabled><option value="">불러오는 중</option></select></label>
        <label>서버 주소<input name="origin" readonly></label>
        <div class="candidate-pair">
          <label>객체 소유 계정<select name="ownerAccount" required disabled></select></label>
          <label>비교 계정<select name="readerAccount" required disabled></select></label>
        </div>
        <p id="candidate-account-help" class="hint" role="status"></p>
        <label>검사할 경로<textarea name="allow" rows="2" required placeholder="한 줄에 하나, 예: /api/memo/{id}"></textarea></label>
        <details class="candidate-advanced"><summary>요청 한도, 제외 경로 <small>기본 20회, 60초, 500ms</small></summary>
          <div class="candidate-pair"><label>최대 요청 수<input name="budget" type="number" min="2" max="200" value="20"></label>
          <label>최대 시간 (초)<input name="duration" type="number" min="1" max="60" value="60"></label></div>
          <label>요청 간격 (ms)<input name="interval" type="number" min="0" max="60000" value="500"><small>500ms는 초당 최대 2회입니다.</small></label>
          <label>제외 경로<textarea name="exclude" rows="2" placeholder="예: /api/memo/reset"></textarea></label>
        </details>
        <button id="candidate-discover" disabled>후보 찾기</button>
        <p id="candidate-status" class="save-status" role="status"></p>
      </section>
      <section class="candidate-section"><h3><span>2</span> 후보 선택, 정책 확인</h3>
        <div id="candidate-rows"><div class="candidate-empty"><strong>아직 후보를 찾지 않았습니다</strong><p>대상과 계정을 선택하면 검사할 API를 제안합니다.</p><button type="button" data-empty-discover>후보 찾기</button></div></div>
        <div id="candidate-preview-error" class="candidate-validation" role="alert" tabindex="-1" hidden></div>
        <button id="candidate-preview" type="button" hidden>선택한 후보 미리보기</button>
        <div id="candidate-review" hidden><h3><span>3</span> 최종 확인, 실행</h3>
          <div id="candidate-plan"></div>
          <label class="candidate-check"><input id="candidate-approve" type="checkbox">표시된 대상, 계정, 객체, 정책, 한도를 확인하고 이번 실행을 승인합니다</label>
          <div class="candidate-actions"><button id="candidate-run" type="button" disabled>승인한 후보 검사</button><button id="candidate-cancel" type="button" disabled>실행 중단</button></div>
        </div>
      </section>
    </div></form>`;
}

function opsCandidateSummary(preview) {
  return `<div class="candidate-summary"><strong>예상 GET ${safe(preview.requests)}회</strong>
    <p>${safe(preview.target)}</p><p>최대 ${safe(preview.max_requests)}회, ${safe(preview.seconds)}초, 간격 ${safe(preview.request_interval_ms)}ms</p>
    ${preview.apis.map(a => `<p><code>${safe(a.path)}</code><br>${safe(a.owner)} → ${safe(a.readers.join(', '))}, ${a.policy ? safe({private:'비공개',public:'공개',shared:'공유'}[a.policy.visibility]) : '정책 미확인: 보류'}</p>`).join('')}
    <details><summary>전체 설정, 출처 보기</summary>${opsJson(preview)}</details></div>`;
}

function opsCandidateResult(response) {
  const result = response.result;
  return `<div class="candidate-summary"><strong>${response.status === 'cancelled' ? '중단' : '검사 완료'}, 실제 GET ${safe(result.requests_sent)}회</strong>
    ${(result.findings || []).map(f => `<p><strong>${safe(f.verdict)}</strong>, <code>${safe(f.path)}</code><br>${safe(f.reason)}</p><p>${f.evidence.map(e => `${safe(e.account)}: HTTP ${safe(e.status ?? '응답 없음')}`).join(', ')}</p>`).join('')}
    <details><summary>실행 근거, 출처 보기</summary>${opsJson(response)}</details></div>`;
}

async function opsBindCandidates() {
  const form = $('#candidate-form'); if (!form) return;
  let scope, candidates = [], plan = null, running = null, revision = 0, targets = [];
  const status = $('#candidate-status');
  const fields = form.elements;
  const lines = name => fields[name].value.split('\n').map(x => x.trim()).filter(Boolean);
  const target = () => targets.find(t => t.id === fields.target.value);
  const invalidate = () => {
    plan = null; $('#candidate-approve').checked = false; $('#candidate-run').disabled = true;
    if (!running) { $('#candidate-review').hidden = true; $('#candidate-plan').innerHTML = ''; }
  };
  function showTarget() {
    const registered = target(); if (!registered) return;
    fields.origin.value = registered.base_url;
    fields.allow.value = registered.allow_paths.join('\n');
    const options = registered.accounts.map(a => `<option value="${safe(a.name)}" ${a.configured ? '' : 'disabled'}>${safe(a.name)}${a.configured ? '' : ' (인증 미설정)'}</option>`).join('');
    fields.ownerAccount.innerHTML = fields.readerAccount.innerHTML = options;
    const usable = registered.accounts.filter(a => a.configured);
    fields.ownerAccount.disabled = fields.readerAccount.disabled = usable.length < 2;
    if (usable.length >= 2) { fields.ownerAccount.value = usable[0].name; fields.readerAccount.value = usable[1].name; }
    $('#candidate-discover').disabled = usable.length < 2;
    $('#candidate-account-help').textContent = usable.length >= 2 ? '서버에 등록된 테스트 계정을 불러왔습니다. 비밀번호, 쿠키 입력은 필요하지 않습니다.' : '인증이 설정된 서로 다른 계정 2개를 서버에 등록해야 합니다.';
    scope = null; candidates = []; $('#candidate-rows').innerHTML = `<div class="candidate-empty"><strong>${usable.length >= 2 ? '아직 후보를 찾지 않았습니다' : '선택할 테스트 계정이 부족합니다'}</strong><p>${usable.length >= 2 ? '대상과 계정을 확인하면 검사할 API를 제안합니다.' : '서버에 인증이 설정된 계정 2개를 등록하세요.'}</p>${usable.length >= 2 ? '<button type="button" data-empty-discover>후보 찾기</button>' : '<a href="/inventory">API 목록 보기</a>'}</div>`;
    $('#candidate-preview').hidden = true;
  }
  form.addEventListener('input', e => {
    if (e.target.id === 'candidate-approve') return;
    if (e.target.closest('#candidate-rows')) { e.target.removeAttribute('aria-invalid'); const note = e.target.parentElement.querySelector('.candidate-field-error'); if (note) note.remove(); $('#candidate-preview-error').hidden = true; }
    revision++; invalidate();
    if (!e.target.closest('#candidate-rows')) { scope = null; $('#candidate-preview').hidden = true; }
  });
  fields.target.addEventListener('change', showTarget);
  $('#candidate-rows').addEventListener('click', event => {
    if (event.target.closest('[data-empty-discover]')) $('#candidate-discover').click();
    if (event.target.closest('[data-empty-manual]')) { const manual = $('.candidate-manual'); manual.open = true; manual.scrollIntoView({block:'start'}); manual.querySelector('summary').focus(); }
  });
  $('#candidate-approve').addEventListener('change', () => { $('#candidate-run').disabled = !plan || !$('#candidate-approve').checked; });
  try {
    targets = (await api('/api/scans/targets')).targets;
    fields.target.innerHTML = targets.length ? targets.map(t => `<option value="${safe(t.id)}">${safe(t.name)}</option>`).join('') : '<option value="">등록된 대상 없음</option>';
    fields.target.disabled = !targets.length;
    if (targets.length) showTarget();
    else { status.textContent = '등록된 대상이 없습니다. 서버에 대상 설정 파일을 연결하세요.'; $('#candidate-rows').innerHTML = '<div class="candidate-empty"><strong>등록된 검사 대상이 없습니다</strong><p>대상이 등록되면 계정을 선택하고 후보를 찾을 수 있습니다.</p><button type="button" data-empty-manual>수동 검사 설정 열기</button></div>'; }
  } catch (error) { status.textContent = error.message; }
  form.addEventListener('submit', async e => {
    e.preventDefault(); invalidate(); const current = ++revision;
    try {
      const registered = target();
      if (!registered) throw new Error('등록된 대상을 선택하세요');
      if (fields.ownerAccount.value === fields.readerAccount.value) throw new Error('서로 다른 계정 두 개를 선택하세요');
      scope = {version:1, name:'candidate-scan', base_url:fields.origin.value,
        max_requests:Number(fields.budget.value), max_duration_seconds:Number(fields.duration.value), request_interval_ms:Number(fields.interval.value),
        accounts:[fields.ownerAccount.value, fields.readerAccount.value].map(name => {
          const account = registered.accounts.find(a => a.name === name && a.configured);
          if (!account) throw new Error('인증이 설정된 계정을 선택하세요');
          return {name:account.name, principal:account.principal, auth:account.auth};
        }), allow_paths:lines('allow'), exclude_paths:lines('exclude')};
      const result = await opsPost('/api/scans/candidates', {scope}); if (revision !== current) return;
      candidates = result.candidates;
      const owner = scope.accounts[0];
      const response = registered.response;
      $('#candidate-rows').innerHTML = candidates.map((c,i) => `<fieldset data-candidate="${i}" class="candidate-object"><legend><label class="candidate-check"><input type="checkbox" name="selected">${safe(c.api_id)}</label></legend>
        <p class="hint">출처: ${safe(c.sources.join(', '))}, ${c.observed_ids.length ? '관측한 객체 ID가 있습니다' : '관측된 객체 ID가 없습니다'}</p>
        <div class="candidate-object-fields" hidden>
        <div class="candidate-pair"><label>검사할 객체 ID<input name="object" value="${safe(c.observed_ids[0] || '')}" placeholder="예: 6"><small>메모, 게시글 등 실제 데이터의 ID입니다. 관측값이 맞는지 확인하세요.</small></label>
        <label>읽기 정책<select name="visibility"><option value="unknown">아직 모름 (보류)</option><option value="private">소유자만 허용</option><option value="public">모든 계정 허용</option></select><small>HTTP 200 여부로 판단하지 마세요.</small></label></div>
        <p class="hint">소유 계정 ${safe(owner.name)}, 비교 계정 ${safe(scope.accounts[1].name)}</p>
        <label>정책 확인 근거<input name="source" placeholder="예: 메모 설정에서 비공개 확인 / 권한 문서 주소"><small>앱 설정이나 문서에서 확인한 근거를 적으세요. 모르면 비워두고 보류할 수 있습니다.</small></label>
        <label class="candidate-check"><input type="checkbox" name="confirmed">이 서버의 실제 객체, 소유 계정, 접근 정책을 확인했습니다</label>
        <details class="candidate-advanced"><summary>응답 필드 매핑 (등록 설정 사용 중)</summary><p class="hint">앱의 JSON 응답에서 데이터를 찾는 위치입니다. 기본값이 맞으면 수정할 필요가 없습니다.</p>
          <label>데이터 위치<input name="items" value="${safe(response.items)}"></label><div class="candidate-pair"><label>ID 필드<input name="id" value="${safe(response.id)}"></label><label>소유자 필드<input name="ownerField" value="${safe(response.owner)}"></label></div></details>
        </div></fieldset>`).join('') || '<div class="candidate-empty"><strong>이 범위에서 후보를 찾지 못했습니다</strong><p>허용 경로 또는 반영된 명세, 트래픽을 확인하세요.</p><a href="/inventory">명세, 로그 확인하기</a></div>';
      if (result.excluded.length) $('#candidate-rows').innerHTML += `<details><summary>안전 검토로 제외한 경로 ${result.excluded.length}개</summary>${opsJson(result.excluded)}</details>`;
      $('#candidate-preview').hidden = !candidates.length;
      form.querySelectorAll('[data-candidate] [name=selected]').forEach(checkbox => checkbox.addEventListener('change', () => {
        checkbox.closest('[data-candidate]').querySelector('.candidate-object-fields').hidden = !checkbox.checked;
      }));
      status.textContent = `후보 ${candidates.length}개, 대상 요청 0회. 오른쪽에서 검사할 후보를 선택하세요.`;
    } catch (error) { status.textContent = error.message; }
  });
  $('#candidate-preview').addEventListener('click', async () => {
    invalidate(); const current = ++revision;
    const alert = $('#candidate-preview-error'); alert.hidden = true;
    form.querySelectorAll('.candidate-field-error').forEach(note => note.remove());
    form.querySelectorAll('[aria-invalid=true]').forEach(field => field.removeAttribute('aria-invalid'));
    try {
      if (!scope) throw new Error('범위가 바뀌었습니다. 후보를 다시 찾으세요');
      const selected = [...form.querySelectorAll('[data-candidate]')].filter(f => f.querySelector('[name=selected]').checked);
      if (!selected.length) throw new Error('검사할 후보를 하나 이상 선택하세요');
      let firstInvalid = null;
      const mark = (field, message) => {
        field.setAttribute('aria-invalid', 'true');
        const note = document.createElement('small'); note.className = 'candidate-field-error'; note.textContent = message;
        field.parentElement.append(note); if (!firstInvalid) firstInvalid = field;
      };
      for (const row of selected) {
        const object = row.querySelector('[name=object]');
        if (!/^[A-Za-z0-9_-]{1,128}$/.test(object.value)) mark(object, '객체 ID를 입력하세요. 영문, 숫자, 밑줄, 하이픈만 사용할 수 있습니다.');
        const source = row.querySelector('[name=source]');
        if (row.querySelector('[name=visibility]').value !== 'unknown' && row.querySelector('[name=confirmed]').checked && !source.value.trim()) mark(source, '정책을 확인한 문서나 앱 설정을 입력하세요.');
        for (const name of ['items', 'id', 'ownerField']) {
          const field = row.querySelector(`[name=${name}]`);
          if (field.value.length > 256 || (field.value && !field.value.startsWith('/')) || /~(?![01])/.test(field.value)) mark(field, '비워두거나 /로 시작하는 올바른 JSON Pointer를 입력하세요.');
        }
      }
      if (firstInvalid) {
        const details = firstInvalid.closest('details'); if (details) details.open = true;
        alert.textContent = '선택한 후보에서 빨간색으로 표시된 항목을 확인하세요.'; alert.hidden = false;
        firstInvalid.focus(); firstInvalid.scrollIntoView({block:'center'}); return;
      }
      const selections = selected.map(f => {
        const val = n => f.querySelector(`[name=${n}]`).value;
        const owner = scope.accounts[0];
        const known = val('visibility') !== 'unknown';
        return {api_id:candidates[Number(f.dataset.candidate)].api_id,
          object:{id:val('object'), owner_account:owner.name, reader_accounts:[scope.accounts[1].name],
            ...(known ? {policy:{owner:owner.principal, visibility:val('visibility'), allowed_readers:[owner.principal]}} : {})},
          response:{items:val('items'), id:val('id'), owner:val('ownerField')}, policy_source:val('source'),
          policy_confirmed:known && f.querySelector('[name=confirmed]').checked};
      });
      const preview = await opsPost('/api/scans/candidates/preview', {scope,selections}); if (revision !== current) return;
      $('#candidate-review').hidden = false;
      $('#candidate-plan').innerHTML = opsCandidateSummary(preview);
      opsHighlight($('#candidate-plan'));
      if (preview.accounts.every(a => a.configured)) plan = preview.plan_id;
      status.textContent = plan ? '오른쪽 최종 확인에서 요청, 정책, 한도를 검토하고 승인하세요' : '계정 인증 설정을 확인하세요';
    } catch (error) { alert.textContent = error.message; alert.hidden = false; alert.focus(); alert.scrollIntoView({block:'center'}); }
  });
  $('#candidate-run').addEventListener('click', async event => {
    const pointer = event.detail > 0;
    if (!plan || !$('#candidate-approve').checked) return;
    running = plan; invalidate(); $('#candidate-cancel').disabled = false;
    const list = opsScanList; const runPlan = running; list?.begin(runPlan);
    for (const control of form.querySelectorAll('input,select,textarea,button')) if (!['candidate-cancel'].includes(control.id)) control.disabled = true;
    status.textContent = '서버에 승인한 검사를 요청하는 중';
    try {
      const accepted = await opsPost('/api/scans/run', {plan_id:running, approved:true, background:true});
      status.textContent = '서버가 검사를 접수했어요. 아래 검사 결과에서 진행 상태를 확인할 수 있어요.';
      const result = await list.follow(runPlan, accepted);
      if (!result.result) throw new Error(result.error || '검사를 완료하지 못했습니다');
      const output = $('#candidate-plan');
      output.innerHTML = opsCandidateResult(result);
      opsHighlight(output);
      if (pointer) [...output.querySelectorAll('.candidate-summary > p')].slice(0, 3)
        .forEach((item, index) => opsMotionEntry(item, 'translateY(4px)', index * 30));
      status.textContent = `${result.status === 'cancelled' ? '중단' : '완료'}, 대상 GET ${result.result.requests_sent}회. 아래 검사 결과에서 근거를 확인할 수 있어요.`;
    } catch (error) { status.textContent = error.message; }
    finally {
      await list?.finish(runPlan);
      running = null; $('#candidate-cancel').disabled = true;
      for (const control of form.querySelectorAll('input,select,textarea,button')) control.disabled = false;
      for (const select of [fields.ownerAccount, fields.readerAccount]) select.disabled = (target()?.accounts.filter(a => a.configured).length || 0) < 2;
      $('#candidate-run').disabled = true; $('#candidate-cancel').disabled = true;
      $('#candidate-approve').checked = false;
    }
  });
  $('#candidate-cancel').addEventListener('click', async () => {
    if (!running) return;
    try { const result = await opsPost('/api/scans/cancel', {plan_id:running}); status.textContent = `중단 확인, 대상 요청 ${result.requests_sent}회. 추가 요청이 차단됩니다.`; }
    catch (error) { status.textContent = error.message; }
  });
}
