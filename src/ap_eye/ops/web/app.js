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
  const detail = href ? `<a class="period card-detail" href="${safe(href)}" aria-label="${safe(period || '자세히 보기')} · ${safe(title)}">${safe(period || '자세히 보기')}</a>` : period ? `<span class="period">${safe(period)}</span>` : '';
  return `<section class="card${wide ? ' wide' : ''}"><header><h2>${safe(title)}</h2>${detail}</header>${body}</section>`;
}

function summaryMetric(label, value, unit = '') {
  return `<div class="kpi-main"><span>${safe(label)}</span><strong>${safe(value)}</strong>${unit ? `<span>${safe(unit)}</span>` : ''}</div>`;
}

async function renderHome(user) {
  const summary = await api('/api/summary');
  const operations = await api('/api/operations');
  const automatic = operations.analyses.filter((row) => row.payload.origin === 'auto_window');
  const preparingCount = automatic.filter((row) => row.payload.result?.status === 'insufficient_baseline').length;
  const ingestLabel = operations.ingest?.state === 'running' ? '자동 수집 중' : operations.ingest?.state === 'waiting' ? '요청 대기 중' : '자동 수집 상태 확인 필요';
  const findings = operations.scans.flatMap((row) => row.payload.result?.findings || []);
  const inventory = `${summaryMetric('전체 API', summary.apis)}
    <div class="kpi-row"><div><strong class="red">${safe(summary.traffic_only)}</strong><span>트래픽에만 있음</span></div>
    <div><strong class="gray">${safe(summary.spec_only)}</strong><span>명세에만 있음</span></div>
    <div><strong class="teal">${safe(summary.both)}</strong><span>명세 + 트래픽</span></div></div>`;
  const seen = `<div class="kpi-main"><span>마지막 관측</span><strong class="time" id="traffic-last-seen">${safe(kst(operations.input.traffic?.payload.last_seen) || (window.opsTestMode ? '시험 트래픽 미연결' : '실제 트래픽 미연결'))}</strong></div><p class="hint">${window.opsTestMode ? 'Memos 시험 로그의 마지막 요청 시각' : '실제 API 로그에서 확인한 마지막 요청 시각'}</p>`;
  const cards = [
    card('API 인벤토리 현황', inventory, { period: '누적', href: '/inventory' }),
    card('트래픽 수집', seen, { period: '누적', href: '/traffic' }),
    card('트래픽 분석', `${summaryMetric('이상 징후', automatic.filter((row) => row.payload.result?.alert === true).length, '건')}<p class="hint">${ingestLabel} · 최근 자동 평가 ${automatic.length}건${preparingCount ? ` · 기준 부족 ${preparingCount}건` : ''}</p>`, { period: '최근 결과', href: '/traffic' }),
    card('읽기 검사 결과', `<p>${['BOLA', '정상', '보류'].map((label) => `${label} <strong>${findings.filter((row) => row.verdict === label).length}</strong>`).join(' · ')}</p><p class="hint">${operations.scans.length ? `저장된 실행 ${operations.scans.length}회 · 실패 ${operations.scans.filter((row) => row.payload.status === 'failed').length}회` : '아직 검사하지 않았습니다'}. 이상 알림이 검사를 자동 실행하지 않습니다.</p>`, { period: '최근 50회 검사', href: '/scan' }),
    card('트래픽 규칙', `<p>규칙 설정과 변경 이력을 확인하세요.</p><p class="hint">자동 평가에 사용되는 분석 방식은 실행 설정에 따라 달라집니다.</p>`, { href: '/analyzers' }),
  ];
  if (user.role === 'admin') {
    const rows = (await api('/api/audit')).slice(0, 6);
    cards.push(card('최근 감사 이력', auditTable(rows), { period: '최근 6건', wide: true, href: '/audit' }));
  }
  $('#page').innerHTML = `<div class="grid home-grid">${card('API 트래픽', trafficChartPanel(), { wide: true })}${cards.join('')}</div>`;
  bindTrafficChart();
}

const resultLabel = { ok: '성공', completed: '완료', pending: '대기 중', running: '진행 중', failed: '실패', denied: '거부', locked: '잠김', skipped: '생략' };
const auditActionLabel = { login: '로그인', logout: '로그아웃', 'analysis.stage2.enqueue': '2차 분석 등록', 'analysis.stage2.complete': '2차 분석 완료', 'spec.import': 'API 명세 반영', 'inventory.annotate': 'API 정보 수정', access: '접근 확인' };
const inventoryStatus = { spec_only: '명세에만 있음', traffic_only: '트래픽에만 있음', both: '명세 + 트래픽' };
const criticalityLabel = { high: '높음', medium: '보통', low: '낮음' };
const changeLabel = { added: '명세에 추가', changed: '명세 변경', removed: '명세에서 빠짐', observed: '트래픽에서 처음 관측', gone: '사라짐' };

async function renderInventory(user) {
  const data = await api('/api/inventory');
  const operations = await api('/api/operations');
  const editable = user.role === 'admin' || user.role === 'analyst';
  const reviewNames = { shadow: '명세 미확인', stale: '오래 관측되지 않음', unobserved: '관측 기록 없음' };
  const days = data.review_policy?.stale_after_days;
  $('#page-title').textContent = 'API 인벤토리';
  const filters = `<div class="inventory-tools"><label class="inventory-search">검색<input type="search" id="inventory-search" placeholder="경로·설명·담당자" maxlength="200"></label><label>대조 결과<select id="inventory-status"><option value="all">전체</option>${Object.entries(inventoryStatus).map(([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select></label><label>출처<select id="inventory-source"><option value="all">전체</option><option value="openapi">OpenAPI</option><option value="traffic">트래픽</option></select></label><label>검토 대상<select id="inventory-review"><option value="all">전체</option>${Object.entries(reviewNames).map(([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select></label><span id="inventory-count" role="status"></span></div>`;
  const review = `<div class="inventory-review" aria-label="검토 후보">${Object.entries(reviewNames).map(([key, label]) => `<button type="button" data-inventory-review="${key}" aria-pressed="false">${label}<strong>${data.apis.filter((row) => row.review_flags?.includes(key)).length}</strong></button>`).join('')}</div><p class="inventory-note">명세와 관측 기록을 비교한 확인 대상입니다. 오래 관측되지 않음은 ${safe(days ?? '설정된')}일 기준이며, 수집 누락이나 폐기 여부를 확인해야 합니다. 경로를 식별하지 못한 요청도 명세 미확인에 포함됩니다.</p>`;
  const history = `<details class="inventory-history"><summary>최근 변경 이력 ${data.changes.length}건</summary><div class="table-wrap"><table><thead><tr><th>시각</th><th>API</th><th>변경</th><th>출처</th></tr></thead><tbody>${data.changes.map((row) => `<tr><td>${safe(kst(row.at))}</td><td><code>${safe(row.api_id)}</code></td><td>${safe(changeLabel[row.change] || row.change)}</td><td>${safe(row.source)}</td></tr>`).join('')}</tbody></table></div>${data.changes.length ? '' : '<p class="hint">아직 변경 이력이 없습니다.</p>'}</details>`;
  $('#page').innerHTML = card('API 인벤토리', review + filters + '<div id="inventory-list" class="table-wrap" role="region" aria-label="API 목록" tabindex="0"></div>' + history, { wide: true })
    + '<dialog id="inventory-dialog" class="inventory-dialog" aria-labelledby="inventory-dialog-title"></dialog>';
  const dialog = $('#inventory-dialog');
  let openedId = null;

  function draw() {
    const query = $('#inventory-search').value.trim().toLocaleLowerCase();
    const shown = data.apis.filter((row) => ($('#inventory-status').value === 'all' || row.status === $('#inventory-status').value)
      && ($('#inventory-source').value === 'all' || row.sources.includes($('#inventory-source').value))
      && ($('#inventory-review').value === 'all' || row.review_flags?.includes($('#inventory-review').value))
      && (!query || [row.api_id, row.owner, row.schema?.summary, row.schema?.description].some((value) => String(value || '').toLocaleLowerCase().includes(query))));
    $('#inventory-count').textContent = shown.length === data.apis.length ? `API ${shown.length}개` : `${shown.length}개 표시 · 전체 ${data.apis.length}개`;
    document.querySelectorAll('[data-inventory-review]').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.inventoryReview === $('#inventory-review').value)));
    const rows = shown.map((row) => {
      const summary = row.schema?.summary || '';
      const description = row.schema?.description || '';
      const seen = kst(row.last_seen);
      return `<tr data-inventory-id="${safe(row.api_id)}"><td><div class="inventory-endpoint"><span class="method-badge">${safe(row.method)}</span><code>${safe(row.path)}</code></div>${row.host ? `<span class="inventory-secondary">${safe(row.host)}</span>` : ''}</td>`
        + `<td class="inventory-description">${summary ? `<strong>${safe(summary)}</strong>` : ''}${description && description !== summary ? `<span>${safe(description)}</span>` : ''}${!summary && !description ? '<span class="inventory-secondary">명세 설명 없음</span>' : ''}</td>`
        + `<td><span class="inventory-source-badge">${safe(inventoryStatus[row.status] || '미분류')}</span></td><td><div class="inventory-flags">${row.review_flags?.length ? row.review_flags.map((flag) => `<span class="inventory-flag inventory-flag-${safe(flag)}">${safe(reviewNames[flag] || flag)}</span>`).join('') : '<span class="inventory-secondary">없음</span>'}</div></td>`
        + `<td>${seen ? `<span class="inventory-date">${safe(seen.slice(0, 10))}</span><span class="inventory-secondary">${safe(seen.slice(11))}</span>` : '<span class="inventory-secondary">관측 기록 없음</span>'}</td><td><span>${safe(row.owner || '담당자 미정')}</span><span class="inventory-secondary">중요도 ${safe(criticalityLabel[row.criticality] || '미정')}</span></td>`
        + `<td><div class="inventory-actions"><button type="button" data-inventory-open="${safe(row.api_id)}" data-mode="detail">상세</button>${editable ? `<button type="button" data-inventory-open="${safe(row.api_id)}" data-mode="edit">수정</button>` : ''}</div></td></tr>`;
    }).join('');
    if (!shown.length) {
      $('#inventory-list').innerHTML = data.apis.length
        ? '<div class="empty"><strong>조건에 맞는 API가 없습니다</strong><p>검색어나 필터를 바꾸면 다른 API를 볼 수 있습니다.</p><button type="button" id="inventory-clear">검색·필터 초기화</button></div>'
        : '<div class="empty"><strong>아직 등록된 API가 없습니다</strong><p>명세나 게이트웨이 로그를 반영하면 API가 표시됩니다.</p><button type="button" id="inventory-input-open">명세·로그 확인하기</button></div>';
      $('#inventory-clear')?.addEventListener('click', () => { $('#inventory-search').value = ''; for (const id of ['inventory-status', 'inventory-source', 'inventory-review']) $('#' + id).value = 'all'; draw(); });
      $('#inventory-input-open')?.addEventListener('click', () => { const inputs = $('.inventory-inputs'); inputs.open = true; inputs.scrollIntoView({block:'start'}); inputs.querySelector('summary').focus(); });
      return;
    }
    $('#inventory-list').innerHTML = `<table class="inventory-table"><caption class="sr-only">API 목록, 명세 설명, 출처, 검토 후보와 담당자</caption><thead><tr><th scope="col">API</th><th scope="col">명세 설명</th><th scope="col">출처 대조</th><th scope="col">검토 후보</th><th scope="col">마지막 관측</th><th scope="col">담당자·중요도</th><th scope="col">작업</th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  function openRow(id, editing) {
    const row = data.apis.find((item) => item.api_id === id);
    if (!row) return;
    openedId = id;
    const fields = editing && editable ? `<form class="inventory-form" data-api-id="${safe(row.api_id)}"><label>API 담당자<input name="owner" maxlength="200" value="${safe(row.owner || '')}"></label><label>중요도<select name="criticality">${['', 'high', 'medium', 'low'].map((key) => `<option value="${key}"${(row.criticality || '') === key ? ' selected' : ''}>${criticalityLabel[key] || '미정'}</option>`).join('')}</select></label><label>민감 데이터<input name="sensitive_data" value="${safe((row.sensitive_data || []).join(', '))}" placeholder="쉼표로 구분"></label><button type="submit">저장</button><span class="save-status" role="status"></span></form>`
      : `<dl class="inventory-detail"><dt>API 담당자</dt><dd>${safe(row.owner || '미정')}</dd><dt>중요도</dt><dd>${safe(criticalityLabel[row.criticality] || '미정')}</dd><dt>민감 데이터</dt><dd>${safe((row.sensitive_data || []).join(', ') || '미정')}</dd><dt>처음 관측</dt><dd>${safe(kst(row.first_seen) || '없음')}</dd><dt>마지막 관측</dt><dd>${safe(kst(row.last_seen) || '없음')}</dd></dl>`;
    dialog.innerHTML = `<header class="inventory-dialog-header"><h2 id="inventory-dialog-title">${editing && editable ? '운영자 정보 수정' : 'API 상세'}</h2><button type="button" data-inventory-close aria-label="상세 창 닫기">×</button></header><p class="inventory-dialog-api"><code>${safe(row.api_id)}</code></p><div class="inventory-detail-description">${row.schema?.summary ? `<strong>${safe(row.schema.summary)}</strong>` : ''}<p>${safe(row.schema?.description || (row.schema?.summary ? '' : '명세 설명이 없습니다. 설명이 포함된 명세를 다시 반영하면 표시됩니다.'))}</p></div>${fields}`;
    dialog.showModal();
  }
  $('#inventory-search').addEventListener('input', draw);
  $('#inventory-status').addEventListener('change', draw);
  $('#inventory-source').addEventListener('change', draw);
  $('#inventory-review').addEventListener('change', draw);
  document.querySelectorAll('[data-inventory-review]').forEach((button) => button.addEventListener('click', () => {
    $('#inventory-review').value = $('#inventory-review').value === button.dataset.inventoryReview ? 'all' : button.dataset.inventoryReview;
    draw();
  }));
  $('#inventory-list').addEventListener('click', (event) => {
    const button = event.target.closest('[data-inventory-open]');
    if (button) openRow(button.dataset.inventoryOpen, button.dataset.mode === 'edit');
  });
  dialog.addEventListener('click', (event) => { if (event.target.closest('[data-inventory-close]')) dialog.close(); });
  dialog.addEventListener('close', () => {
    [...document.querySelectorAll('[data-inventory-open]')].find((button) => button.dataset.inventoryOpen === openedId)?.focus();
  });
  dialog.addEventListener('submit', async (event) => {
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
      data.apis = data.apis.map((item) => item.api_id === row.api_id ? { ...item, ...row } : item);
      fields.owner.value = row.owner || '';
      fields.criticality.value = row.criticality || '';
      fields.sensitive_data.value = (row.sensitive_data || []).join(', ');
      draw();
      status.textContent = '저장됨';
    } catch (error) { status.textContent = `저장 실패: ${error.message}`; }
    finally { button.disabled = false; }
  });
  $('#page').insertAdjacentHTML('beforeend', '<details id="inputs" class="inventory-inputs"><summary>명세·로그 반영 및 연결 상태</summary>' + opsInputs(user, operations) + '</details>');
  opsBindInputs();
  draw();
  if (location.hash === '#inputs') { const inputs = $('#inputs'); inputs.open = true; inputs.scrollIntoView({block:'start'}); }
}
function auditTable(rows) {
  if (!rows.length) return '<div class="empty"><strong>표시할 정보가 없습니다</strong></div>';
  return `<div class="table-wrap" role="region" aria-label="감사 이력 표" tabindex="0"><table><thead><tr><th>시각</th><th>사용자</th><th>작업</th><th>대상</th><th>결과</th></tr></thead><tbody>${rows.map((row) =>
    `<tr><td>${safe(kst(row.at))}</td><td>${safe(row.username || '-')}</td><td>${safe(auditActionLabel[row.action] || row.action)}</td><td class="audit-target" title="${safe(row.target || '-')}">${safe(row.target || '-')}</td>`
    + `<td><span class="result result-${safe(row.result)}">${safe(resultLabel[row.result] || row.result)}</span></td></tr>`).join('')}</tbody></table></div>`;
}

async function main() {
  await window.opsEnvironmentReady;
  const user = await api('/api/me');
  $('#user-name').textContent = user.username;
  $('#user-role').textContent = roleLabel[user.role] || user.role;
  document.querySelectorAll('[data-role="admin"]').forEach((link) => { link.hidden = user.role !== 'admin'; });
  document.querySelectorAll('[data-nav]').forEach((link) => link.classList.toggle('active', link.dataset.nav === path || (['/analyzers/backups', '/analyzers/ml-models'].includes(path) && link.dataset.nav === '/analyzers')));
  const tick = () => { $('#now').textContent = kst(new Date().toISOString()); };
  tick();
  setInterval(tick, 1000);  // 시계는 1초마다 갱신
  if (path === '/') return renderHome(user);
  if (path === '/inventory') return renderInventory(user);
  if (path === '/analyzers/backups') return renderRuleBackups(user);
  if (path === '/analyzers/ml-models') return renderMlModels(user);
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
