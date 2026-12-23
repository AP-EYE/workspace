const $ = (selector) => document.querySelector(selector);
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
const roleLabel = { admin: '관리자', analyst: '분석가', viewer: '조회자' };
const path = location.pathname;

// 서버는 UTC(...Z)로 주고, 화면은 한국 시간으로 보여준다. hourCycle h23: 자정을 24시가 아니라 00시로
const kstFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
const kst = (iso) => (iso ? kstFormat.format(new Date(iso)) : '');

async function api(url, options) {
  const response = await fetch(url, options);
  if (response.status === 401) { location.href = '/login'; throw new Error('로그인이 필요합니다'); }
  const body = await response.json();
  if (!response.ok) throw new Error(body.error);
  return body;
}

const opsMotionQuery = matchMedia('(prefers-reduced-motion: reduce)');
const opsMotionEase = 'cubic-bezier(0.23, 1, 0.32, 1)';

function opsMotionEntry(element, transform = 'translateY(4px)', delay = 0) {
  if (!element?.animate || opsMotionQuery.matches) return;
  element.animate([{opacity:.72, transform}, {opacity:1, transform:'none'}],
    {duration:150, delay, easing:opsMotionEase, fill:'backwards'});
}

const opsHighlightTimers = new WeakMap();
function opsHighlight(element, kind = 'change') {
  if (!element) return;
  clearTimeout(opsHighlightTimers.get(element));
  element.dataset.opsHighlight = kind;
  opsHighlightTimers.set(element, setTimeout(() => { delete element.dataset.opsHighlight; }, 1800));
}

async function opsLoadRows(container, load, label, columns = 3) {
  container.setAttribute('aria-busy', 'true');
  let placeholder;
  const delay = setTimeout(() => {
    if (!container.isConnected) return;
    placeholder = document.createElement('div');
    placeholder.className = 'ops-loading-wrap';
    placeholder.style.setProperty('--ops-loading-columns', columns);
    placeholder.innerHTML = `<p class="hint" role="status">${safe(label)}</p><div class="ops-row-placeholder" aria-hidden="true">${'<span></span>'.repeat(columns * 4)}</div>`;
    container.append(placeholder);
  }, 300);
  try { return await load(); }
  finally {
    clearTimeout(delay);
    placeholder?.remove();
    container.removeAttribute('aria-busy');
  }
}

let nextCardHelpId = 0;
function cardHelp(title, info) {
  if (!info) return '';
  const label = safe(`${title} 설명`);
  const id = `card-help-${++nextCardHelpId}`;
  const paragraphs = [].concat(info).map(text => `<p>${safe(text)}</p>`).join('');
  return `<div class="card-help-anchor"><button type="button" class="info" interestfor="${id}" aria-describedby="${id}" aria-label="${label}" style="anchor-name: --${id}">?</button><div id="${id}" class="card-help" popover="hint" role="tooltip" style="position-anchor: --${id}">${paragraphs}</div></div>`;
}

function bindCardHelpFallback() {
  if ('interestForElement' in HTMLButtonElement.prototype) return;
  const page = $('#page');
  let open = null;
  let closeTimer;
  const close = () => {
    clearTimeout(closeTimer);
    open?.hidePopover?.();
    open?.removeAttribute('data-open');
    open = null;
  };
  const show = (group) => {
    clearTimeout(closeTimer);
    const tip = group.querySelector('.card-help');
    if (open === tip && (tip.showPopover ? tip.matches(':popover-open') : tip.hasAttribute('data-open'))) return;
    close();
    open = tip;
    if (tip.showPopover) {
      if (tip.popover !== 'hint') tip.popover = 'auto';
      tip.showPopover();
    } else {
      tip.setAttribute('data-open', '');
    }
  };
  page.addEventListener('pointerover', (event) => {
    const group = event.target.closest('.card-help-anchor');
    if (group && event.pointerType !== 'touch') show(group);
  });
  page.addEventListener('pointerout', (event) => {
    const group = event.target.closest('.card-help-anchor');
    if (group && event.pointerType !== 'touch' && !group.contains(event.relatedTarget)
        && !group.querySelector(':focus-visible')) closeTimer = setTimeout(close, 160);
  });
  page.addEventListener('focusin', (event) => {
    const group = event.target.closest('.card-help-anchor');
    if (group && event.target.matches(':focus-visible')) show(group);
  });
  page.addEventListener('focusout', (event) => {
    const group = event.target.closest('.card-help-anchor');
    if (group && !group.matches(':hover')) close();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') close();
  });
}

function card(title, body, { period = '', wide = false, href = '', info = '' } = {}) {
  const detail = href ? `<a class="period card-detail" href="${safe(href)}" aria-label="${safe(period || '자세히 보기')} · ${safe(title)}">${safe(period || '자세히 보기')}</a>` : period ? `<span class="period">${safe(period)}</span>` : '';
  return `<section class="card${wide ? ' wide' : ''}"><header><h2>${safe(title)}</h2>${cardHelp(title, info)}${detail}</header>${body}</section>`;
}

// One node per API in the visible analysis set. Links point to its newest window.
function trafficSnapshot(operations) {
  const rows = opsInvestigationVisibleRows(operations).filter(row => !opsInvestigationReplay(row))
    .sort((a,b) => Date.parse(b.at) - Date.parse(a.at));
  const groups = new Map();
  const feed = rows.map(row => {
    const status = opsInvestigationStatus(operations.stage2?.[row.id]);
    const api = row.payload.api_id || row.payload.result?.api_id || 'API 미확인';
    const href = '/traffic?analysis=' + encodeURIComponent(row.id);
    if (!groups.has(api)) groups.set(api, {api, href, count:0, bola:0, held:0});
    const group = groups.get(api);
    group.count++;
    if (status.key === 'BOLA') group.bola++;
    if (status.key === '보류') group.held++;
    return {api, href, status, at:row.at};
  });
  return {feed, groups:[...groups.values()].sort((a,b) => b.count - a.count)};
}

function apiOrbit(groups) {
  if (!groups.length) return '<div class="empty"><strong>아직 분석한 API가 없습니다</strong><p>로그를 수집하면 API별 분석 구간이 표시됩니다.</p><a href="/inventory#inputs">로그 연결</a></div>';
  const slots = [[161,102],[551,102],[360,275],[115,222],[605,222]];
  const links = [], nodes = [], labels = [];
  groups.slice(0,slots.length).forEach(({api, count, held, bola, href}, i) => {
    const [x,y] = slots[i];
    const tone = bola ? 'danger' : held ? 'hold' : 'neutral';
    const summary = count + '구간' + (bola ? ' · BOLA ' + bola : held ? ' · 보류 ' + held : '');
    const route = `M360 183 Q${(360+x)/2} ${(183+y)/2-48} ${x} ${y}`;
    links.push(`<g class="signal-${tone}"><path d="${route}" opacity=".45"/><path class="packet" style="animation-delay:-${i*.65}s" d="${route}" pathLength="100"/></g>`);
    nodes.push(`<g class="signal-${tone}" transform="translate(${x} ${y})">
      <path d="M-57 14l28-19h58l28 19-28 19h-58z" fill="currentColor" fill-opacity=".07" stroke-opacity=".32"/>
      <ellipse class="echo" cx="0" cy="14" rx="32" ry="10"/>
      <path d="M-39 15 0 0 35 20M0 0v14" opacity=".55"/>
      <circle cx="-39" cy="15" r="2"/><circle cx="35" cy="20" r="2"/>
      <use href="#api-crystal"/></g>`);
    const name = api.split('/').filter(part => part && !part.startsWith('{')).at(-1) || api;
    const pos = `--node-x:${x/7.2}%;--node-y:${y/7.2}cqw`;
    labels.push(`<a class="orbit-label signal-${tone} ${i < 2 ? 'above' : 'below'}" style="${pos}"
      href="${safe(href)}" aria-label="${safe(api)} · ${summary}">
      <span class="orbit-key"><b>${safe(name)}</b> ${count}</span>
      <span class="orbit-detail"><code>${safe(api).replaceAll('/', '<wbr>/')}</code><span>${summary}</span></span>
    </a>`);
  });
  return `<div class="orbit">
    <svg viewBox="0 0 720 350" aria-hidden="true" fill="none" stroke="currentColor">
      <defs>
        <path id="api-crystal" d="M0-14 10 0 0 13-10 0Z M0-14V13 M-10 0 0-4 10 0 0 5Z" fill="currentColor" fill-opacity=".24"/>
        <linearGradient id="sweep"><stop stop-color="currentColor" stop-opacity="0"/><stop offset="1" stop-color="currentColor" stop-opacity=".26"/></linearGradient>
      </defs>
      <g transform="translate(360 192) scale(1 .46)">
        <g opacity=".24" stroke-dasharray="2 6"><circle r="312"/><circle r="235"/><circle r="155"/></g>
        <circle r="302" stroke-width="7" stroke-dasharray="1 12" opacity=".36"/>
        <path class="radar" stroke="none" fill="url(#sweep)" d="M0 0 -142 -266 A302 302 0 0 1 0 -302Z"/>
      </g>
      ${links.join('')}${nodes.join('')}
      <g transform="translate(360 183)"><ellipse cy="11" rx="42" ry="15" fill="currentColor" fill-opacity=".09"/><use href="#api-crystal" transform="scale(1.65)"/></g>
      <text x="360" y="146" text-anchor="middle" stroke="none" fill="currentColor">AP-EYE</text>
    </svg>${labels.join('')}</div>`;
}

function verdictStats(totals) {
  const counts = ['정상','보류','BOLA'].map(key => totals[key] || 0);
  const complete = counts.reduce((a,b) => a+b,0);
  const all = complete + (totals.failed || 0) + (totals.waiting || 0);
  return {counts, all, pct: all ? Math.floor(100 * complete / all) : null};
}

function verdictMeter({counts, pct}) {
  const ticks = Array.from({length:51}, (_,i) =>
    `<path transform="rotate(${i*3.6-90} 110 110)" d="M110 11v${i%5 ? 12 : 18}" stroke="${i < Math.round(51*pct/100) ? 'currentColor' : 'var(--line)'}"/>`).join('');
  return `<div class="meter-body"><svg viewBox="0 0 220 128" role="img" aria-label="판정 완료율 ${pct === null ? '집계 없음' : pct+'%'}">
    <g stroke-width="3.4">${ticks}</g>
    <text x="110" y="107" text-anchor="middle">${pct === null ? '―' : pct+'%'}</text></svg>
    <dl>${counts.map((n,i)=>`<div><dt>${['정상','보류','BOLA'][i]}</dt><dd>${n.toLocaleString('ko-KR')}</dd></div>`).join('')}</dl></div>`;
}

function overviewPanels(summary, data) {
  const {groups,feed} = trafficSnapshot(data);
  const stats = verdictStats(data.stage2_totals || {});
  const latest = feed.slice(0,5).map(({api,href,status,at}) =>
    `<li><a href="${safe(href)}"><time title="${safe(kst(at))}">${safe(kst(at).slice(11))}</time><code>${safe(api)}</code>${opsInvestigationBadge(status)}</a></li>`).join('');
  const rank = groups.slice(0,5).map(({api,href,count}) =>
    `<li><a href="${safe(href)}"><code>${safe(api)}</code><meter min="0" max="${groups[0].count}" value="${count}" aria-label="최다 구간 대비"></meter><b>${count}</b></a></li>`).join('');
  const empty = '<p class="hint">표시할 분석 구간이 없습니다.</p>';
  return {
    ...detectionPanels(summary,data,stats),
    network: apiOrbit(groups),
    meter: verdictMeter(stats),
    feed: latest ? `<ol class="event-feed">${latest}</ol>` : empty,
    rank: rank ? `<ol class="endpoint-rank">${rank}</ol>` : empty,
  };
}

function bindOverview(previous) {
  const root = $('#overview');
  async function refresh() {
    if (!root.isConnected) return;
    try {
      if (document.hidden) return;
      const next = overviewPanels(...await Promise.all([api('/api/summary'), api('/api/operations')]));
      if (!root.isConnected) return;
      root.closest('.home-grid').querySelectorAll('[data-visual]').forEach(panel => {
        const i = panel.dataset.visual;
        if (next[i] === previous[i] || panel.contains(document.activeElement)) return;
        panel.innerHTML = next[i];
        previous[i] = next[i];
      });
    } catch (error) {
      console.warn('대시보드 갱신 실패', error);
    } finally {
      if (root.isConnected) setTimeout(refresh, 15000);
    }
  }
  setTimeout(refresh, 15000);
}

function overview({network, meter, feed, rank, flow}) {
  return `<div id="overview"><div class="overview-grid">
      ${card('국가별 트래픽', attackMapPanel(), { wide: true, info: MAP_CREDIT })}
      <section class="card network"><h2>API별 분석 흐름</h2><div data-visual="network">${network}</div></section>
      <section class="card meter-panel"><h2>2차 판정 완료율</h2><div data-visual="meter">${meter}</div></section>
      ${card('탐지 흐름', `<div data-visual="flow">${flow}</div>`, {info:[
        '막대마다 해당 항목의 건수를 표시합니다.',
        '현재 분석 기준과 일치하는 트래픽 판정만 집계합니다. 같은 요청은 최신 유효 판정 한 건으로 셉니다.',
      ]})}
      <section class="card"><header><h2>최근 분석</h2><a href="/traffic">전체 보기 ›</a></header><div data-visual="feed">${feed}</div></section>
      <section class="card"><h2>API별 분석 구간 수</h2><div data-visual="rank">${rank}</div></section>
    </div></div>`;
}

function detectionPanels(summary, operations, stats) {
  const unified = operations.findings || {};
  const automatic = unified.automatic ?? operations.analyses.filter(row => row.payload.origin === 'auto_window').length;
  const alerts = unified.alerts ?? operations.analyses.filter(row => row.payload.origin === 'auto_window' && row.payload.result?.alert === true).length;
  const findings = operations.scans.flatMap((row) => row.payload.result?.findings || []);
  const count = (label) => findings.filter((row) => row.verdict === label).length;
  const bolaHref = unified.items?.find(item => item.source === 'traffic')?.href || '/traffic';
  const lastSeen = kst(operations.input.traffic?.payload.last_seen);
  const verdicts = operations.stage2_totals || {};
  const todos = [
    verdicts.BOLA && [bolaHref, 'BOLA 판정 확인', verdicts.BOLA, '건', 'red'],
    unified.scan_bola && ['/scan', '능동 검사 BOLA 판정 확인', unified.scan_bola, '건', 'red'],
    alerts && ['/traffic', '이상 징후 확인', alerts, '건', 'amber'],
    !lastSeen && ['/inventory#inputs', '트래픽 로그 연결', '', '', 'amber'],
    summary.traffic_only && ['/inventory', '명세에 없는 API 검토', summary.traffic_only, '개', 'blue'],
    verdicts['보류'] && ['/traffic', '2차 판정 보류', verdicts['보류'], '건', 'gray'],
    count('보류') && ['/scan', '보류된 검사 결과', count('보류'), '건', 'gray'],
  ].filter(Boolean);
  const queue = todos.length
    ? `<ol class="queue">${todos.map(([href, text, n, unit, tone]) => `<li><a href="${safe(href)}"><span class="dot dot-${tone}"></span><span class="queue-text">${safe(text)}</span><strong>${safe(n)}${safe(unit)}</strong><span class="arrow" aria-hidden="true">›</span></a></li>`).join('')}</ol>`
    : '<div class="empty"><strong>모두 처리됨</strong></div>';
  const stages = [
    ['/inventory', 'API', summary.apis],
    ['/traffic', '자동 평가', automatic],
    ['/traffic', '이상 징후', alerts],
    ['/traffic', '2차 분석', stats.all],
    [bolaHref, 'BOLA 판정', verdicts.BOLA ?? 0, 'bola'],
  ];
  const top = Math.max(...stages.map((row) => row[2]), 1);
  const flow = `<ol class="flow">${stages.map(([href, label, n, status = 'neutral']) => `<li data-status="${safe(status)}"><a href="${safe(href)}"><span>${safe(label)}</span><span class="flow-track"><span style="width:${n ? Math.max(n / top * 100, 2) : 0}%"></span></span><strong>${safe(n)}</strong></a></li>`).join('')}</ol>`;
  return {flow,queue};
}

async function renderHome(user) {
  const panels = overviewPanels(...await Promise.all([api('/api/summary'),api('/api/operations')]));
  const audit = user.role === 'admin' ? card('최근 감사 이력', auditTable((await api('/api/audit')).slice(0, 5)), { period: '전체 보기', href: '/audit', wide: true }) : '';
  $('#page').innerHTML = `<div class="grid home-grid">${overview(panels)}
    ${card('할 일', `<div data-visual="queue">${panels.queue}</div>`, {wide:true})}
    ${card('요청 추이', trafficChartPanel(), { wide: true, info: [
      '최근 로그를 최대 5,000줄(2MB 한도)까지 15초마다 다시 읽습니다.',
      '빈 구간은 수집 자료가 없는 시간대입니다. 요청 0건은 관측된 값으로 따로 표시합니다.',
    ] })}${audit}</div>`;
  bindOverview(panels);
  bindTrafficChart();
  bindAttackMap().catch(() => { $('#attack-map').innerHTML = '<p class="empty">지도를 불러오지 못했습니다</p>'; });
}

const resultLabel = { ok: '성공', completed: '완료', pending: '대기 중', running: '진행 중', failed: '실패', denied: '거부', locked: '잠김', skipped: '생략' };
const auditActionLabel = { login: '로그인', logout: '로그아웃', 'analysis.stage2.enqueue': '2차 분석 등록', 'analysis.stage2.complete': '2차 분석 완료', 'spec.import': 'API 명세 반영', 'inventory.annotate': 'API 정보 수정', access: '접근 확인' };
const inventoryStatus = { spec_only: '명세에만 있음', traffic_only: '트래픽에만 있음', both: '명세 + 트래픽' };
const criticalityLabel = { high: '높음', medium: '보통', low: '낮음' };
const changeLabel = { added: '명세에 추가', changed: '명세 변경', removed: '명세에서 빠짐', observed: '트래픽에서 처음 관측', gone: '사라짐' };

async function renderInventory(user) {
  const [data, operations] = await opsLoadRows($('#page'),
    () => Promise.all([api('/api/inventory'), api('/api/operations')]), 'API 목록을 불러오는 중', 6);
  const editable = user.role === 'admin' || user.role === 'analyst';
  const reviewNames = { shadow: '명세 미확인', stale: '오래 관측되지 않음', unobserved: '관측 기록 없음' };
  const days = data.review_policy?.stale_after_days;
  $('#page-title').textContent = 'API 인벤토리';
  const filters = `<div class="inventory-tools"><label class="inventory-search"><span class="sr-only">검색</span><input type="search" id="inventory-search" placeholder="경로·설명·담당자 검색" maxlength="200"></label><label>대조 결과<select id="inventory-status"><option value="all">전체</option>${Object.entries(inventoryStatus).map(([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select></label><label>출처<select id="inventory-source"><option value="all">전체</option><option value="openapi">OpenAPI</option><option value="traffic">트래픽</option></select></label><label>검토 대상<select id="inventory-review"><option value="all">전체</option>${Object.entries(reviewNames).map(([key, label]) => `<option value="${key}">${label}</option>`).join('')}</select></label><span id="inventory-count" class="sr-only" role="status"></span></div>`;
  const review = `<div class="inventory-review" aria-label="검토 후보"><button type="button" data-inventory-review="all" aria-pressed="true">전체 API<strong>${data.apis.length}</strong></button>${Object.entries(reviewNames).map(([key, label]) => `<button type="button" data-inventory-review="${key}" aria-pressed="false">${label}<strong>${data.apis.filter((row) => row.review_flags?.includes(key)).length}</strong></button>`).join('')}</div>`;
  const reviewInfo = [
    'API 명세를 실제 관측 기록과 대조합니다. 경로를 식별하지 못한 요청도 명세 미확인에 포함됩니다.',
    `마지막 관측 후 ${days == null ? '설정한 기간' : `${days}일`}이 지나면 수집 누락이나 폐기 여부를 검토합니다.`,
  ];
  const history = `<details class="inventory-history"><summary>최근 변경 이력 ${data.changes.length}건</summary><div class="table-wrap"><table><thead><tr><th>시각</th><th>API</th><th>변경</th><th>출처</th></tr></thead><tbody>${data.changes.map((row) => `<tr><td>${safe(kst(row.at))}</td><td><code>${safe(row.api_id)}</code></td><td>${safe(changeLabel[row.change] || row.change)}</td><td>${safe(row.source)}</td></tr>`).join('')}</tbody></table></div>${data.changes.length ? '' : '<p class="hint">아직 변경 이력이 없습니다.</p>'}</details>`;
  $('#page').innerHTML = card('API 인벤토리', review + filters + '<div id="inventory-list" class="table-wrap" role="region" aria-label="API 목록" tabindex="0"></div>' + history, { wide: true, info: reviewInfo })
    + '<dialog id="inventory-dialog" class="inventory-dialog" aria-labelledby="inventory-dialog-title"></dialog>';
  const dialog = $('#inventory-dialog');
  let openedId = null;
  // Column sort keeps the path groups: rows sort inside each group, and the API column also orders the groups. Empty values stay last.
  let sort = null;
  const sortValue = { api: (row) => `${row.path} ${row.method}`, status: (row) => inventoryStatus[row.status] || '', review: (row) => (row.review_flags || []).map((flag) => reviewNames[flag] || flag).join(', '), seen: (row) => row.last_seen || '', owner: (row) => row.owner || '' };
  const columns = [['api', 'API'], ['status', '출처 대조'], ['review', '검토 후보'], ['seen', '마지막 관측'], ['owner', '담당자']];

  function draw() {
    const query = $('#inventory-search').value.trim().toLocaleLowerCase();
    const shown = data.apis.filter((row) => ($('#inventory-status').value === 'all' || row.status === $('#inventory-status').value)
      && ($('#inventory-source').value === 'all' || row.sources.includes($('#inventory-source').value))
      && ($('#inventory-review').value === 'all' || row.review_flags?.includes($('#inventory-review').value))
      && (!query || [row.api_id, row.owner, row.schema?.summary, row.schema?.description].some((value) => String(value || '').toLocaleLowerCase().includes(query))));
    $('#inventory-count').textContent = shown.length === data.apis.length ? `API ${shown.length}개` : `${shown.length}개 표시 · 전체 ${data.apis.length}개`;
    document.querySelectorAll('[data-inventory-review]').forEach((button) => button.setAttribute('aria-pressed', String(button.dataset.inventoryReview === $('#inventory-review').value)));
    // Group by resource (first two fixed path segments) so related endpoints read together.
    const groupOf = (path) => '/' + String(path || '').split('/').filter((part) => part && !part.startsWith('{')).slice(0, 2).join('/');
    const groups = new Map();
    for (const row of [...shown].sort((a, b) => String(a.path).localeCompare(String(b.path)) || String(a.method).localeCompare(String(b.method)))) {
      const key = groupOf(row.path);
      groups.set(key, [...(groups.get(key) || []), row]);
    }
    const rowHtml = (row) => {
      const summary = row.schema?.summary || '';
      const description = row.schema?.description || '';
      const seen = kst(row.last_seen);
      const text = [summary, description].find((value) => value && value !== row.api_id) || '';  // skip specs whose summary just repeats "METHOD /path"
      return `<tr data-inventory-id="${safe(row.api_id)}"><td><button type="button" class="inventory-endpoint" data-inventory-open="${safe(row.api_id)}" data-mode="detail" aria-label="${safe(row.api_id)} 상세"><span class="method-badge method-${safe(String(row.method).toLowerCase())}">${safe(row.method)}</span><code>${safe(row.path)}</code></button>${text ? `<span class="inventory-secondary inventory-summary">${safe(text)}</span>` : ''}${row.host ? `<span class="inventory-secondary">${safe(row.host)}</span>` : ''}</td>`
        + `<td><span class="inventory-source-badge inventory-status-${safe(row.status)}">${safe(inventoryStatus[row.status] || '미분류')}</span></td><td><div class="inventory-flags">${row.review_flags?.length ? row.review_flags.map((flag) => `<span class="inventory-flag inventory-flag-${safe(flag)}">${safe(reviewNames[flag] || flag)}</span>`).join('') : '<span class="inventory-secondary">-</span>'}</div></td>`
        + `<td>${seen ? `<span class="inventory-date">${safe(seen.slice(0, 16))}</span>` : '<span class="inventory-secondary">없음</span>'}</td><td><span>${safe(row.owner || '-')}</span>${row.criticality ? `<span class="inventory-secondary">중요도 ${safe(criticalityLabel[row.criticality])}</span>` : ''}</td>`
        + `<td>${editable ? `<button type="button" class="inventory-edit" data-inventory-open="${safe(row.api_id)}" data-mode="edit">수정</button>` : ''}</td></tr>`;
    };
    const compare = (a, b) => { const x = sortValue[sort.key](a), y = sortValue[sort.key](b); return !x || !y ? !x - !y : x.localeCompare(y, 'ko') * sort.dir; };
    const ordered = sort?.key === 'api' && sort.dir < 0 ? [...groups].reverse() : [...groups];
    const rows = ordered.map(([key, items]) => `<tr class="inventory-group"><th scope="colgroup" colspan="6"><code>${safe(key)}</code><span>${items.length}개</span></th></tr>${(sort ? [...items].sort(compare) : items).map(rowHtml).join('')}`).join('');
    // Lucide icons (ISC): arrow-up-down, arrow-up-narrow-wide, arrow-down-wide-narrow
    const sortIcons = {
      none: '<path d="m21 16-4 4-4-4"/><path d="M17 20V4"/><path d="m3 8 4-4 4 4"/><path d="M7 4v16"/>',
      ascending: '<path d="m3 8 4-4 4 4"/><path d="M7 4v16"/><path d="M11 12h4"/><path d="M11 16h7"/><path d="M11 20h10"/>',
      descending: '<path d="m3 16 4 4 4-4"/><path d="M7 20V4"/><path d="M11 4h10"/><path d="M11 8h7"/><path d="M11 12h4"/>',
    };
    const sortNames = { none: '정렬 안 함', ascending: '오름차순', descending: '내림차순' };
    const head = columns.map(([key, label]) => {
      const state = sort?.key === key ? (sort.dir > 0 ? 'ascending' : 'descending') : 'none';
      return `<th scope="col" aria-sort="${state}"><span class="inventory-th">${label}<button type="button" class="inventory-sort" data-sort="${key}" aria-label="${label} 정렬, 현재 ${sortNames[state]}"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${sortIcons[state]}</svg></button></span></th>`;
    }).join('');
    if (!shown.length) {
      $('#inventory-list').innerHTML = data.apis.length
        ? '<div class="empty"><strong>조건에 맞는 API가 없습니다</strong><p>검색어나 필터를 바꾸면 다른 API를 볼 수 있습니다.</p><button type="button" id="inventory-clear">검색·필터 초기화</button></div>'
        : '<div class="empty"><strong>아직 등록된 API가 없습니다</strong><p>명세나 게이트웨이 로그를 반영하면 API가 표시됩니다.</p><button type="button" id="inventory-input-open">명세·로그 확인하기</button></div>';
      $('#inventory-clear')?.addEventListener('click', () => { $('#inventory-search').value = ''; for (const id of ['inventory-status', 'inventory-source', 'inventory-review']) $('#' + id).value = 'all'; draw(); });
      $('#inventory-input-open')?.addEventListener('click', () => { const inputs = $('.inventory-inputs'); inputs.open = true; inputs.scrollIntoView({block:'start'}); inputs.querySelector('summary').focus(); });
      return;
    }
    $('#inventory-list').innerHTML = `<table class="inventory-table"><caption class="sr-only">API 목록, 출처, 검토 후보와 담당자. API를 누르면 상세가 열립니다</caption><thead><tr>${head}<th scope="col"><span class="sr-only">작업</span></th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  let identityMotion;
  function openRow(id, editing, origin) {
    const row = data.apis.find((item) => item.api_id === id);
    if (!row) return;
    openedId = id;
    const fields = editing && editable ? `<form class="inventory-form" data-api-id="${safe(row.api_id)}"><label>API 담당자<input name="owner" maxlength="200" value="${safe(row.owner || '')}"></label><label>중요도<select name="criticality">${['', 'high', 'medium', 'low'].map((key) => `<option value="${key}"${(row.criticality || '') === key ? ' selected' : ''}>${criticalityLabel[key] || '미정'}</option>`).join('')}</select></label><label>민감 데이터<input name="sensitive_data" value="${safe((row.sensitive_data || []).join(', '))}" placeholder="쉼표로 구분"></label><button type="submit">저장</button><span class="save-status" role="status"></span></form>`
      : `<dl class="inventory-detail"><dt>API 담당자</dt><dd>${safe(row.owner || '미정')}</dd><dt>중요도</dt><dd>${safe(criticalityLabel[row.criticality] || '미정')}</dd><dt>민감 데이터</dt><dd>${safe((row.sensitive_data || []).join(', ') || '미정')}</dd><dt>처음 관측</dt><dd>${safe(kst(row.first_seen) || '없음')}</dd><dt>마지막 관측</dt><dd>${safe(kst(row.last_seen) || '없음')}</dd></dl>`;
    dialog.innerHTML = `<header class="inventory-dialog-header"><h2 id="inventory-dialog-title">${editing && editable ? '운영자 정보 수정' : 'API 상세'}</h2><button type="button" data-inventory-close aria-label="상세 창 닫기">×</button></header><p class="inventory-dialog-api"><code><span class="method-badge method-${safe(String(row.method).toLowerCase())}">${safe(row.method)}</span> ${safe(row.path)}</code></p><div class="inventory-detail-description">${row.schema?.summary ? `<strong>${safe(row.schema.summary)}</strong>` : ''}<p>${safe(row.schema?.description || (row.schema?.summary ? '' : '명세 설명이 없습니다. 설명이 포함된 명세를 다시 반영하면 표시됩니다.'))}</p></div>${fields}`;
    dialog.showModal();
    if (origin && !editing && !opsMotionQuery.matches) {
      const identity = dialog.querySelector('.inventory-dialog-api code');
      const target = identity.getBoundingClientRect();
      if (!identity.animate || !target.width || !origin.width) return;
      const clone = identity.cloneNode(true);
      clone.classList.add('inventory-identity-flight');
      clone.setAttribute('aria-hidden', 'true');
      clone.style.insetInlineStart = `${target.left}px`;
      clone.style.insetBlockStart = `${target.top}px`;
      identity.after(clone);
      identity.style.opacity = '0';
      identityMotion = clone.animate([
        {transform:`translate(${origin.left - target.left}px,${origin.top - target.top}px)`, opacity:.65},
        {transform:'none', opacity:1},
      ], {duration:180, easing:opsMotionEase});
      const removeClone = () => { clone.remove(); identity.style.removeProperty('opacity'); };
      identityMotion.finished.then(removeClone, removeClone);
    }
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
    const key = event.target.closest('[data-sort]')?.dataset.sort;
    if (key) {
      sort = sort?.key !== key ? { key, dir: 1 } : sort.dir > 0 ? { key, dir: -1 } : null;
      draw();
      $(`[data-sort="${key}"]`)?.focus();
      return;
    }
    const button = event.target.closest('[data-inventory-open]');
    if (button) openRow(button.dataset.inventoryOpen, button.dataset.mode === 'edit',
      event.detail > 0 ? button.getBoundingClientRect() : null);
  });
  dialog.addEventListener('click', (event) => { if (event.target.closest('[data-inventory-close]')) dialog.close(); });
  dialog.addEventListener('close', () => {
    identityMotion?.cancel();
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
  $('#page').insertAdjacentHTML('beforeend', '<details id="inputs" class="inventory-inputs"><summary>명세·로그 반영과 연결 상태</summary>' + opsInputs(user, operations) + '</details>');
  opsBindInputs();
  draw();
  if (location.hash === '#inputs') { const inputs = $('#inputs'); inputs.open = true; inputs.scrollIntoView({block:'start'}); }
}
function auditTable(rows) {
  if (!rows.length) return '<div class="empty"><strong>표시할 정보가 없습니다</strong></div>';
  return `<div class="table-wrap" role="region" aria-label="감사 이력 표" tabindex="0"><table><thead><tr><th>시각</th><th>사용자</th><th>작업</th><th>대상</th><th>결과</th></tr></thead><tbody>${rows.map((row) =>
    `<tr><td>${safe(kst(row.at))}</td><td>${safe(row.username || '-')}</td><td>${safe(auditActionLabel[row.action] || row.action)}</td><td class="audit-target" title="${safe(row.target || '-')}">${safe(row.target || '-')}</td>`
    + `<td><span class="result result-${safe(row.result)}${['failed','denied','locked'].includes(row.result) ? ' audit-event-flag' : ''}">${safe(resultLabel[row.result] || row.result)}</span></td></tr>`).join('')}</tbody></table></div>`;
}

async function main() {
  await window.opsEnvironmentReady;
  const user = await api('/api/me');
  $('#user-name').textContent = user.username;
  $('#user-role').textContent = roleLabel[user.role] || user.role;
  document.querySelectorAll('[data-role="admin"]').forEach((link) => { link.hidden = user.role !== 'admin'; });
  document.querySelectorAll('[data-nav]').forEach(link => {
    const current = link.dataset.nav === path;
    link.classList.toggle('active', current || (path.startsWith('/analyzers/') && link.dataset.nav === '/analyzers'));
    if (current) link.setAttribute('aria-current', 'page');
  });
  const tick = () => { $('#now').textContent = kst(new Date().toISOString()); };
  tick();
  setInterval(tick, 1000);  // 시계는 1초마다 갱신
  if (path === '/') return renderHome(user);
  if (path === '/inventory') return renderInventory(user);
  if (path === '/analyzers/backups') return renderRuleBackups(user);
  if (path === '/analyzers/ml-models') return renderMlModels(user);
  if (path === '/analyzers/ownership') return renderOwnership(user);
  if (['/traffic', '/scan', '/analyzers'].includes(path)) return renderOps(user, path);
  if (path === '/audit') {
    $('#page-title').textContent = '감사 이력';
    const rows = await opsLoadRows($('#page'), () => api('/api/audit'), '감사 이력을 불러오는 중', 5);
    $('#page').innerHTML = card('로그인·권한 거부·변경 작업', auditTable(rows), { period: '최근 100건', wide: true });
    return;
  }
}

function bindThemeToggle() {
  const button = $('#theme-toggle');
  const meta = $('meta[name="color-scheme"]');
  if (!button || !meta) return;

  const key = 'ap-eye-color-scheme';
  const system = matchMedia('(prefers-color-scheme: dark)');
  const systemScheme = () => system.matches ? 'dark' : 'light';
  const activeScheme = () => meta.content === 'light dark' ? systemScheme() : meta.content;
  const update = () => {
    const dark = activeScheme() === 'dark';
    button.setAttribute('aria-pressed', String(dark));
    button.title = dark ? '라이트 모드로 전환' : '다크 모드로 전환';
  };

  button.addEventListener('click', () => {
    const next = activeScheme() === 'dark' ? 'light' : 'dark';
    const followsSystem = next === systemScheme();
    meta.content = followsSystem ? 'light dark' : next;
    try {
      if (followsSystem) localStorage.removeItem(key);
      else localStorage.setItem(key, next);
    } catch {}
    update();
  });
  system.addEventListener('change', update);
  window.addEventListener('storage', (event) => {
    if (event.key !== key && event.key !== null) return;
    meta.content = ['light', 'dark'].includes(event.newValue) ? event.newValue : 'light dark';
    update();
  });
  update();
  button.hidden = false;
}

function bindNavigation() {
  const menu = $('#menu-toggle');
  const narrow = matchMedia('(max-width: 900px)');
  const toggle = open => menu.setAttribute('aria-expanded', String(open));
  const reset = () => {
    menu.hidden = !narrow.matches;
    toggle(!narrow.matches);
  };
  reset();
  narrow.addEventListener('change', reset);
  menu.addEventListener('click', () => toggle(menu.getAttribute('aria-expanded') !== 'true'));
  $('.topbar').addEventListener('keydown', event => {
    if (event.key === 'Escape' && narrow.matches) {
      toggle(false);
      menu.focus();
    }
  });
}

bindNavigation();
bindThemeToggle();
bindCardHelpFallback();

$('#logout').addEventListener('click', async () => {
  await fetch('/api/logout', { method: 'POST' });
  location.href = '/login';
});

main().catch((error) => { $('#page').innerHTML = `<p class="form-error">불러오지 못했습니다: ${safe(error.message)}</p>`; });
