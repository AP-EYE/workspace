const $ = (selector) => document.querySelector(selector);
let state;
let filter = '전체';
const safe = (value) => String(value ?? '미확인').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));

const page = location.pathname.slice(1) || 'overview';
document.querySelectorAll('[data-page]').forEach((section) => { section.hidden = section.dataset.page !== page; });
document.querySelectorAll('[data-nav]').forEach((link) => {
  if (link.dataset.nav === page) { link.classList.add('active'); link.setAttribute('aria-current', 'page'); }
});
$('.nav-toggle').addEventListener('click', () => {
  const header = $('.rail');
  const open = header.dataset.open !== 'true';
  header.dataset.open = String(open);
  $('.nav-toggle').setAttribute('aria-expanded', String(open));
});

const analyzerStatus = { ok: '정상 연결', unavailable: '연결 안 됨', error: '실패' };
function renderAnalyzers(items) {
  return items.map((item) => {
    const isMock = item.analyzer.startsWith('mock-') || Boolean(item.detail && item.detail.mock);
    const value = item.status === 'ok'
      ? `점수 ${safe(item.score)} / 기준 ${safe(item.threshold)} · ${item.anomalous ? '이상 징후' : '정상 범위'}`
      : safe(item.error);
    const model = item.detail && item.detail.model ? ` · ${safe(item.detail.model)} (${safe(item.detail.library)})` : '';
    return `<div class="api-row analyzer-row" data-status="${safe(item.status)}"><div><code>${safe(item.analyzer)} ${safe(item.version)}</code>`
      + `<p>${value}${model}</p>${isMock ? '<p class="mock-note">모의 분석기, 정확도 평가 아님</p>' : ''}</div>`
      + `<span class="status-pill">${analyzerStatus[item.status] || safe(item.status)}</span></div>`;
  }).join('');
}

function render(result) {
  state = result;
  const anomaly = result.anomaly;
  const findings = result.active_scan.findings;
  $('#flow').innerHTML = result.flow.map((step, index) => `<div class="flow-step" data-step="${step.stage}" data-state="idle"><b>${String(step.stage).padStart(2, '0')}</b><span>${safe(step.name)}</span>${index < 4 ? '<em>→</em>' : ''}</div>`).join('');
  $('#api-count').textContent = result.inventory.length;
  $('#anomaly-state').textContent = anomaly?.status === 'ok' ? (anomaly.anomalous ? '이상 징후' : '정상 범위') : '미측정';
  $('#anomaly-state').className = anomaly?.anomalous ? 'warn-text' : '';
  $('#anomaly-score').textContent = anomaly?.status === 'ok' ? `규칙 ${anomaly.score} / 기준 ${anomaly.threshold}` : (anomaly?.error || '트래픽 입력 없음');
  $('#finding-count').textContent = `${findings.length}건`;
  $('#evidence .panel-tag').textContent = `${findings.length}건`;
  renderInventory();
  const values = anomaly?.status === 'ok' ? anomaly.normal_request_counts.concat([anomaly.observed.requests]) : [];
  const max = Math.max(...values, 1);
  $('#traffic-chart').innerHTML = values.map((value, index) => `<div class="bar-col"><span class="bar-value">${value}</span><div class="bar-track"><div class="bar ${index === values.length - 1 ? 'current' : ''}" style="height:${Math.max(8, value / max * 100)}%"></div></div><small>${index === values.length - 1 ? '현재' : index + 1}</small></div>`).join('');
  $('#analyzer-list').innerHTML = renderAnalyzers(result.analyzers || []);
  $('#behavior-detail').innerHTML = anomaly?.status === 'ok' ? `<span class="alert-mark">!</span><div><strong>${anomaly.anomalous ? '규칙에 일치하는 이상 징후' : '규칙에 일치하는 이상 징후 없음'}</strong><p>현재 ${safe(anomaly.observed.requests)}회 호출 · 서로 다른 객체 ${safe(anomaly.observed.distinct_ids)}개. 이 신호만으로 인가 취약점을 확정하지 않습니다.</p></div>` : `<p>${safe(anomaly?.error || '이번 실행에는 트래픽 입력이 없습니다.')}</p>`;
  $('#scope-list').innerHTML = result.active_scan.scope_lines.map((line) => `<div><span>✓</span>${safe(line)}</div>`).join('');
  $('#scan .guard-box p').textContent = result.active_scan.scope_lines.at(-1);
  $('#run-button').disabled = result.run_enabled === false;
  if (result.run_enabled === false) {
    document.title = 'AP-EYE | 로컬 API 검사 결과';
    $('#run-status').textContent = '완료된 검사 결과입니다. 재검사는 설정을 확인한 뒤 CLI에서 승인해 실행하세요.';
    $('.hero h1').innerHTML = '로컬 API 검사 결과';
    $('.hero .intro').textContent = '승인된 테스트 계정의 실제 응답과 설정된 접근 정책을 비교한 결과입니다.';
    $('.metrics .metric:first-child small').textContent = '검사 설정에 등록된 API';
    $('#inventory .intro').textContent = '이번 검사에 허용된 API 목록입니다. 트래픽 관측 결과는 포함하지 않습니다.';
    $('#inventory h2').textContent = '등록된 API';
    $('#inventory .panel-tag').textContent = '검사 설정';
    $('#behavior .intro').textContent = '이번 실행에는 트래픽 수집과 이상 징후 분석이 포함되지 않았습니다.';
    $('#behavior .subtle').textContent = '이번 실행에는 트래픽 입력이 없습니다.';
    $('#scan .subtle').textContent = '설정된 범위를 CLI에서 승인해 완료한 검사입니다. 화면에서는 검사를 다시 실행하지 않습니다.';
    $('footer').innerHTML = '로컬 테스트 앱의 실제 HTTP 응답을 사용했습니다. 운영 트래픽 분석과 AI 모델 호출은 포함하지 않습니다. <a href="/api/state" target="_blank" rel="noopener">현재 결과 JSON ↗</a>';
  }
  renderFindings();
}

function markStage(completed) {
  document.querySelectorAll('.flow-step').forEach((step) => {
    const number = Number(step.dataset.step);
    step.dataset.state = number <= completed ? 'complete' : number === completed + 1 ? 'active' : 'idle';
  });
  const current = state?.flow.find((step) => step.stage === Math.min(completed + 1, 5));
  $('#run-status').textContent = completed < 5 ? `${String(completed + 1).padStart(2, '0')} ${current?.name || ''} 처리 중` : '5단계 검사가 완료됐습니다.';
}

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function readRunStream(response) {
  if (!response.ok || !response.body) throw new Error('검사를 시작하지 못했습니다.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = '';
  let latest;
  while (true) {
    const { value, done } = await reader.read();
    pending += decoder.decode(value || new Uint8Array(), { stream: !done });
    let newline;
    while ((newline = pending.indexOf('\n')) !== -1) {
      const line = pending.slice(0, newline);
      pending = pending.slice(newline + 1);
      if (!line) continue;
      const message = JSON.parse(line);
      if (message.type === 'error') throw new Error(message.error);
      if (message.type === 'stage') {
        markStage(message.stage);
        if (!globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches) await pause(180);
      }
      if (message.type === 'result') latest = message.result;
    }
    if (done) break;
  }
  if (!latest) throw new Error('검사 결과를 받지 못했습니다.');
  return latest;
}

function renderFindings() {
  if (!state) return;
  const selected = state.active_scan.findings.filter((caseItem) => filter === '전체' || caseItem.verdict === filter);
  $('#findings').innerHTML = selected.map((caseItem) => {
    const policy = caseItem.access_policy;
    const policyLabel = policy ? `${policy.visibility} · 소유자 ${policy.owner} · 허용 계정 ${policy.allowed_readers.join(', ')}` : '미확인';
    return `<article class="finding"><div class="finding-top"><div><span class="record-id">OBJECT ${safe(caseItem.record_id)}</span><h3>GET ${safe(caseItem.path)}</h3></div><span class="verdict ${caseItem.verdict === 'BOLA' ? 'danger' : caseItem.verdict === '정상' ? 'ok' : 'hold'}">${safe(caseItem.verdict)}</span></div><p class="reason">${safe(caseItem.reason)}<br>접근 정책: ${safe(policyLabel)}</p><div class="responses">${caseItem.evidence.map((item) => `<div><span>${safe(item.account)} 계정</span><strong>HTTP ${safe(item.status)}</strong><small>객체 ${safe(item.record_id)} · 소유자 ${safe(item.owner)}${item.error ? ` · ${safe(item.error)}` : ''}</small></div>`).join('')}</div></article>`;
  }).join('');
}

document.querySelectorAll('[data-filter]').forEach((button) => button.addEventListener('click', () => {
  filter = button.dataset.filter;
  document.querySelectorAll('[data-filter]').forEach((tab) => { tab.classList.toggle('selected', tab === button); tab.setAttribute('aria-selected', String(tab === button)); });
  renderFindings();
}));

// #73 인벤토리: 저장소의 API 목록, 대조 결과 필터, 운영자 입력, 변경 이력
let inventory = null;
let statusFilter = 'all';
let sourceFilter = 'all';
const statusLabel = { spec_only: '명세에만 있음', traffic_only: '트래픽에만 있음', both: '명세 + 트래픽' };
const criticalityLabel = { high: '높음', medium: '보통', low: '낮음' };
const changeLabel = { added: '명세에 추가', changed: '명세 변경', removed: '명세에서 빠짐', observed: '트래픽에서 처음 관측', gone: '사라짐' };

function apiRow(api) {
  const options = ['', 'high', 'medium', 'low'].map((value) => `<option value="${value}"${(api.criticality || '') === value ? ' selected' : ''}>${criticalityLabel[value] || '미정'}</option>`).join('');
  return `<div class="api-row inventory-row" data-api-status="${safe(api.status)}"><div class="api-main"><code>${safe(api.api_id)}</code>`
    + `<p>출처 ${safe(api.sources.join(', '))} · 처음 관측 ${safe(api.first_seen || '없음')} · 마지막 관측 ${safe(api.last_seen || '없음')}</p>`
    + `<form class="annotate" data-api-id="${safe(api.api_id)}"><label>소유자 <input name="owner" value="${safe(api.owner || '')}" placeholder="담당 팀이나 사람"></label>`
    + `<label>중요도 <select name="criticality">${options}</select></label>`
    + `<label>민감 데이터 <input name="sensitive_data" value="${safe((api.sensitive_data || []).join(', '))}" placeholder="개인정보, 인증정보"></label>`
    + `<button type="submit">저장</button><span class="save-status" role="status"></span></form></div>`
    + `<span class="status-pill status-${safe(api.status)}">${statusLabel[api.status] || '미분류'}</span></div>`;
}

function renderInventory() {
  if (state?.mode === 'configured_scan') {
    $('#inventory-notice').hidden = true;
    $('#inventory-count').textContent = `${state.inventory.length}개`;
    $('#inventory-list').innerHTML = state.inventory.map((item) => `<div class="api-row"><div><code>${safe(item.api_id)}</code><p>검사 설정에 등록된 API · 운영 트래픽 수집 안 함</p></div><span class="status-pill">미관측</span></div>`).join('');
    $('#change-list').innerHTML = '';
    return;
  }
  if (!inventory || !inventory.available) {
    // 저장소가 없으면 빈 목록과 헷갈리지 않게 알리고, 데모 실행의 API 목록을 대신 보여준다
    $('#inventory-notice').hidden = !inventory;
    $('#inventory-notice').textContent = inventory ? `${inventory.error}. 데모 실행의 API 목록을 보여줍니다.` : '';
    $('#inventory-list').innerHTML = (state ? state.inventory : []).map((item) => `<div class="api-row"><div><code>${safe(item.api_id)}</code><p>OpenAPI 명세와 관측 요청이 같은 API로 연결됨</p></div><span class="status-pill">${item.observed ? '트래픽 관측' : '미관측'}</span></div>`).join('');
    $('#change-list').innerHTML = '';
    return;
  }
  $('#inventory-notice').hidden = true;
  const shown = inventory.apis.filter((api) => (statusFilter === 'all' || api.status === statusFilter)
    && (sourceFilter === 'all' || api.sources.includes(sourceFilter)));
  $('#inventory-count').textContent = `${shown.length} / ${inventory.apis.length}개`;
  $('#inventory-list').innerHTML = shown.map(apiRow).join('') || '<p class="subtle">해당하는 API가 없습니다.</p>';
  $('#change-list').innerHTML = inventory.changes.map((change) => `<div class="api-row"><div><code>${safe(change.api_id)}</code><p>${safe(change.at)} · ${changeLabel[change.change] || safe(change.change)}</p></div><span class="status-pill">${safe(change.source)}</span></div>`).join('')
    || '<p class="subtle">아직 이력이 없습니다.</p>';
}

async function saveAnnotation(apiId, fields, statusNode) {
  statusNode.textContent = '저장 중';
  try {
    const response = await fetch('/api/inventory/annotate', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ api_id: apiId, ...fields }) });
    const body = await response.json();
    if (!response.ok) throw new Error(body.error);
    inventory.apis = inventory.apis.map((api) => (api.api_id === apiId ? body : api));
    statusNode.textContent = '저장됨';
  } catch (error) {
    statusNode.textContent = `저장 실패: ${error.message}`;
  }
}

document.querySelectorAll('[data-status]').forEach((button) => button.addEventListener('click', () => {
  statusFilter = button.dataset.status;
  document.querySelectorAll('[data-status]').forEach((tab) => { tab.classList.toggle('selected', tab === button); tab.setAttribute('aria-selected', String(tab === button)); });
  renderInventory();
}));
$('#source-filter').addEventListener('change', (event) => { sourceFilter = event.target.value; renderInventory(); });
$('#inventory-list').addEventListener('submit', (event) => {
  event.preventDefault();
  const form = event.target;
  const kinds = form.sensitive_data.value.split(',').map((kind) => kind.trim()).filter(Boolean);
  saveAnnotation(form.dataset.apiId, { owner: form.owner.value, criticality: form.criticality.value, sensitive_data: kinds },
    form.querySelector('.save-status'));
});

$('#run-button').addEventListener('click', async () => {
  if (state?.run_enabled === false) return;
  const button = $('#run-button');
  button.disabled = true;
  markStage(0);
  try {
    const response = await fetch('/api/run-stream', { method: 'POST' });
    const result = await readRunStream(response);
    render(result);
    markStage(5);
  } catch (error) {
    $('#run-status').textContent = `실행 오류: ${error.message}`;
  } finally {
    button.disabled = false;
  }
});

fetch('/api/state').then((response) => response.json()).then(render).catch((error) => { $('#run-status').textContent = `결과를 불러오지 못했습니다: ${error.message}`; });
fetch('/api/inventory').then((response) => response.json()).then((value) => { inventory = value; renderInventory(); })
  .catch((error) => { inventory = { available: false, error: `인벤토리를 불러오지 못했습니다: ${error.message}` }; renderInventory(); });
