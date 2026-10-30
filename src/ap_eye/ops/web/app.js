const $ = (selector) => document.querySelector(selector);
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
const roleLabel = { admin: '관리자', analyst: '분석가', viewer: '조회자' };
const path = location.pathname;

// 서버는 UTC(...Z)로 주고, 화면은 한국 시간으로 보여준다. hourCycle h23: 자정을 24시가 아니라 00시로
const kstFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
const kst = (iso) => (iso ? kstFormat.format(new Date(iso)) : '');

async function api(url) {
  const response = await fetch(url);
  if (response.status === 401) { location.href = '/login'; throw new Error('로그인이 필요합니다'); }
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

function card(title, body, { period = '', wide = false, href = '' } = {}) {
  const detail = href ? `<a class="period card-detail" href="${safe(href)}" aria-label="${safe(title)} 자세히 보기">${safe(period || '자세히 보기')}</a>` : period ? `<span class="period">${safe(period)}</span>` : '';
  return `<section class="card${wide ? ' wide' : ''}"><header><h2>${safe(title)}</h2>${detail}</header>${body}</section>`;
}

async function renderHome(user) {
  const summary = await api('/api/summary');
  const operations = await api('/api/operations');
  const evaluated = operations.analyses.map((row) => row.payload.result);
  const findings = operations.scans.flatMap((row) => row.payload.result?.findings || []);
  const inventory = `<div class="kpi-main"><span>전체 API</span><strong>${safe(summary.apis)}</strong></div>
    <div class="kpi-row"><div><strong class="red">${safe(summary.traffic_only)}</strong><span>트래픽에만 있음</span></div>
    <div><strong class="gray">${safe(summary.spec_only)}</strong><span>명세에만 있음</span></div>
    <div><strong class="teal">${safe(summary.both)}</strong><span>명세 + 트래픽</span></div></div>`;
  const seen = `<div class="kpi-main"><span>마지막 관측</span><strong class="time" id="traffic-last-seen">${safe(kst(operations.input.traffic?.payload.last_seen) || '실제 트래픽 미연결')}</strong></div><p class="hint">실제 API 로그에서 확인한 마지막 요청 시각</p>`;
  const cards = [
    card('API 인벤토리 현황', inventory, { period: '누적', href: '/inventory' }),
    card('트래픽 수집', seen, { period: '누적', href: '/traffic' }),
    card('이상 징후 알림', `<p>자동 분석 미연결</p><p class="hint">수동 규칙 검증 ${evaluated.length}회 · 알림 조건 충족 ${evaluated.filter((row) => row.alert === true).length}회. 실시간 알림과 구분합니다.</p>`, { period: '검증 결과', href: '/traffic' }),
    card('읽기 검사 결과', `<p>${['BOLA', '정상', '보류'].map((label) => `${label} <strong>${findings.filter((row) => row.verdict === label).length}</strong>`).join(' · ')}</p><p class="hint">${operations.scans.length ? `저장된 실행 ${operations.scans.length}회 · 실패 ${operations.scans.filter((row) => row.payload.status === 'failed').length}회` : '아직 검사하지 않았습니다'}. 이상 알림이 검사를 자동 실행하지 않습니다.</p>`, { period: '최근 50회 검사', href: '/scan' }),
    card('트래픽 규칙', `<p>JSON 규칙 설정·검증·변경 이력</p><p class="hint">규칙은 저장 후 수동 검증에 사용합니다. 수집 중인 요청의 주기적 자동 평가는 아직 연결되지 않았습니다.</p>`, { href: '/analyzers' }),
  ];
  if (user.role === 'admin') {
    const rows = (await api('/api/audit')).slice(0, 6);
    cards.push(card('최근 감사 이력', auditTable(rows), { period: '최근 6건', wide: true, href: '/audit' }));
  }
  $('#page').innerHTML = `<div class="grid">${card('API 트래픽', trafficChartPanel(), { wide: true })}${cards.join('')}</div>`;
  bindTrafficChart();
}

const resultLabel = { ok: '성공', failed: '실패', denied: '거부', locked: '잠김' };
const inventoryStatus = { spec_only: '명세에만 있음', traffic_only: '트래픽에만 있음', both: '명세 + 트래픽' };
const criticalityLabel = { high: '높음', medium: '보통', low: '낮음' };
const changeLabel = { added: '명세에 추가', changed: '명세 변경', removed: '명세에서 빠짐', observed: '트래픽에서 처음 관측', gone: '사라짐' };

async function renderInventory(user) {
  const data = await api('/api/inventory');
  const operations = await api('/api/operations');
  const editable = user.role === 'admin' || user.role === 'analyst';
  $('#page-title').textContent = 'API 인벤토리';
  const filters = `<div class="inventory-tools"><label>대조 결과 <select id="inventory-status"><option value="all">전체</option>${Object.entries(inventoryStatus).map(([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select></label><label>출처 <select id="inventory-source"><option value="all">전체</option><option value="openapi">OpenAPI</option><option value="traffic">트래픽</option></select></label><span id="inventory-count" role="status"></span></div>`;
  $('#page').innerHTML = card('API 목록과 운영자 입력', filters + '<div id="inventory-list"></div>', { wide: true })
    + card('최근 인벤토리 변경 이력', `<div class="table-wrap"><table><thead><tr><th>시각</th><th>API</th><th>변경</th><th>출처</th></tr></thead><tbody>${data.changes.map((row) => `<tr><td>${safe(kst(row.at))}</td><td><code>${safe(row.api_id)}</code></td><td>${safe(changeLabel[row.change] || row.change)}</td><td>${safe(row.source)}</td></tr>`).join('')}</tbody></table></div>${data.changes.length ? '' : '<p class="hint">아직 변경 이력이 없습니다.</p>'}`, { wide: true, period: '최근 50건' });
  function draw() {
    const shown = data.apis.filter((row) => ($('#inventory-status').value === 'all' || row.status === $('#inventory-status').value)
      && ($('#inventory-source').value === 'all' || row.sources.includes($('#inventory-source').value)));
    $('#inventory-count').textContent = `${shown.length} / ${data.apis.length}개`;
    $('#inventory-list').innerHTML = shown.map((row) => `<article class="inventory-row"><div class="inventory-heading"><code>${safe(row.api_id)}</code><span class="result">${safe(inventoryStatus[row.status] || '미분류')}</span></div><p class="hint">출처 ${safe(row.sources.join(', '))} · 처음 관측 ${safe(kst(row.first_seen) || '없음')} · 마지막 관측 ${safe(kst(row.last_seen) || '없음')}</p>`
      + (editable ? `<form class="inventory-form" data-api-id="${safe(row.api_id)}"><label>소유자 <input name="owner" maxlength="200" value="${safe(row.owner || '')}"></label><label>중요도 <select name="criticality">${['', 'high', 'medium', 'low'].map((key) => `<option value="${key}"${(row.criticality || '') === key ? ' selected' : ''}>${criticalityLabel[key] || '미정'}</option>`).join('')}</select></label><label>민감 데이터 <input name="sensitive_data" value="${safe((row.sensitive_data || []).join(', '))}" placeholder="쉼표로 구분"></label><button type="submit">저장</button><span class="save-status" role="status"></span></form>`
        : `<p>소유자 ${safe(row.owner || '미정')} · 중요도 ${safe(criticalityLabel[row.criticality] || '미정')} · 민감 데이터 ${safe((row.sensitive_data || []).join(', ') || '미정')}</p>`) + '</article>').join('') || '<p class="hint">표시할 API가 없습니다.</p>';
  }
  $('#inventory-status').addEventListener('change', draw);
  $('#inventory-source').addEventListener('change', draw);
  $('#inventory-list').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = event.target;
    const button = form.querySelector('button');
    const status = form.querySelector('.save-status');
    const fields = form.elements;
    button.disabled = true;
    status.textContent = '저장 중';
    try {
      const response = await fetch('/api/inventory/annotate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ api_id: form.dataset.apiId, owner: fields.owner.value, criticality: fields.criticality.value, sensitive_data: fields.sensitive_data.value.split(',').map((value) => value.trim()).filter(Boolean) }) });
      if (response.status === 401) { location.href = '/login'; return; }
      const row = await response.json();
      if (!response.ok) throw new Error(row.error);
      data.apis = data.apis.map((item) => item.api_id === row.api_id ? row : item);
      status.textContent = '저장됨';
    } catch (error) { status.textContent = `저장 실패: ${error.message}`; }
    finally { button.disabled = false; }
  });
  $('#page').insertAdjacentHTML('beforeend', opsInputs(user, operations));
  opsBindInputs();
  draw();
}
function auditTable(rows) {
  if (!rows.length) return '<div class="empty"><strong>표시할 정보가 없습니다</strong></div>';
  return `<div class="table-wrap"><table><thead><tr><th>시각</th><th>사용자</th><th>작업</th><th>대상</th><th>결과</th></tr></thead><tbody>${rows.map((row) =>
    `<tr><td>${safe(kst(row.at))}</td><td>${safe(row.username || '-')}</td><td>${safe(row.action)}</td><td>${safe(row.target || '-')}</td>`
    + `<td><span class="result result-${safe(row.result)}">${safe(resultLabel[row.result] || row.result)}</span></td></tr>`).join('')}</tbody></table></div>`;
}

async function main() {
  const user = await api('/api/me');
  $('#user-name').textContent = user.username;
  $('#user-role').textContent = roleLabel[user.role] || user.role;
  document.querySelectorAll('[data-role="admin"]').forEach((link) => { link.hidden = user.role !== 'admin'; });
  document.querySelectorAll('[data-nav]').forEach((link) => link.classList.toggle('active', link.dataset.nav === path));
  const tick = () => { $('#now').textContent = kst(new Date().toISOString()); };
  tick();
  setInterval(tick, 1000);  // 시계는 1초마다 갱신
  if (path === '/') return renderHome(user);
  if (path === '/inventory') return renderInventory(user);
  if (['/traffic', '/scan', '/analyzers'].includes(path)) return renderOps(user, path);
  if (path === '/audit') {
    $('#page-title').textContent = '감사 이력';
    $('#page').innerHTML = card('로그인·권한 거부·변경 작업', auditTable(await api('/api/audit')), { period: '최근 100건', wide: true });
    return;
  }
}

$('#logout').addEventListener('click', async () => {
  await fetch('/api/logout', { method: 'POST' });
  location.href = '/login';
});

main().catch((error) => { $('#page').innerHTML = `<p class="form-error">불러오지 못했습니다: ${safe(error.message)}</p>`; });
