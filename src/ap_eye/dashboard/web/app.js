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
  $('#anomaly-state').textContent = anomaly ? (anomaly.anomalous ? '이상 징후' : '정상 범위') : '미측정';
  $('#anomaly-state').className = anomaly?.anomalous ? 'warn-text' : '';
  $('#anomaly-score').textContent = anomaly ? `거리 ${anomaly.score} / 기준 ${anomaly.threshold}` : '트래픽 입력 없음';
  $('#finding-count').textContent = `${findings.length}건`;
  $('#evidence .panel-tag').textContent = `${findings.length}건`;
  $('#inventory-list').innerHTML = result.inventory.map((item) => `<div class="api-row"><div><code>${safe(item.api_id)}</code><p>${anomaly ? 'OpenAPI 명세와 관측 요청이 같은 API로 연결됨' : '검사 설정에 등록된 API · 운영 트래픽 수집 안 함'}</p></div><span class="status-pill">${item.observed ? '트래픽 관측' : '미관측'}</span></div>`).join('');
  const values = anomaly ? anomaly.baseline_windows.map((row) => row[0]).concat([anomaly.observed_window[0]]) : [];
  const max = Math.max(...values, 1);
  $('#traffic-chart').innerHTML = values.map((value, index) => `<div class="bar-col"><span class="bar-value">${value}</span><div class="bar-track"><div class="bar ${index === values.length - 1 ? 'current' : ''}" style="height:${Math.max(8, value / max * 100)}%"></div></div><small>${index === values.length - 1 ? '현재' : index + 1}</small></div>`).join('');
  $('#analyzer-list').innerHTML = renderAnalyzers(result.analyzers || []);
  $('#behavior-detail').innerHTML = anomaly ? `<span class="alert-mark">!</span><div><strong>${anomaly.anomalous ? '기준선에서 벗어난 호출' : '기준선 범위의 호출'}</strong><p>현재 ${anomaly.observed_window[0]}회 호출 · 서로 다른 객체 ${anomaly.observed_window[1]}개. 이 신호만으로 인가 취약점을 확정하지 않습니다.</p></div>` : '<p>이번 실행에는 트래픽 수집과 이상 징후 분석이 포함되지 않았습니다.</p>';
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

document.querySelectorAll('.tabs button').forEach((button) => button.addEventListener('click', () => {
  filter = button.dataset.filter;
  document.querySelectorAll('.tabs button').forEach((tab) => { tab.classList.toggle('selected', tab === button); tab.setAttribute('aria-selected', String(tab === button)); });
  renderFindings();
}));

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
