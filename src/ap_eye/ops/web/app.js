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

// 아직 만들지 않은 기능은 동작하는 것처럼 보이지 않게 빈 상태로 표시한다(#80 완료 조건)
const pending = (what, next) => `<div class="empty"><div class="empty-art" aria-hidden="true"></div><strong>준비 중</strong><p>${safe(what)}</p><small>${safe(next)}</small></div>`;

function card(title, body, { period = '', wide = false } = {}) {
  return `<section class="card${wide ? ' wide' : ''}"><header><h2>${safe(title)}</h2>${period ? `<span class="period">${safe(period)}</span>` : ''}</header>${body}</section>`;
}

const PENDING_PAGES = {
  '/inventory': ['API 인벤토리', 'OpenAPI·게이트웨이 입력의 연결 상태와 API 목록', '다음 단계: 입력·인벤토리 화면'],
  '/traffic': ['트래픽 분석', '이상 징후 알림과 근거, 조치 상태', '다음 단계: 알림과 판정 결과 화면'],
  '/scan': ['능동 검사', '검사 대상·계정·허용 범위 확인과 승인 후 실행', '다음 단계: 능동 검사 화면 (#54)'],
  '/analyzers': ['분석기', '기본 분석기 규칙 조정과 조직 ML 분석기 연결 상태', '다음 단계: 분석기 관리 화면 (#76)'],
};

async function renderHome(user) {
  const summary = await api('/api/summary');
  const inventory = `<div class="kpi-main"><span>전체 API</span><strong>${safe(summary.apis)}</strong></div>
    <div class="kpi-row"><div><strong class="red">${safe(summary.traffic_only)}</strong><span>트래픽에만 있음</span></div>
    <div><strong class="gray">${safe(summary.spec_only)}</strong><span>명세에만 있음</span></div>
    <div><strong class="teal">${safe(summary.both)}</strong><span>명세 + 트래픽</span></div></div>`;
  const seen = `<div class="kpi-main"><span>마지막 관측</span><strong class="time">${safe(kst(summary.last_seen) || '관측 없음')}</strong></div><p class="hint">게이트웨이에서 마지막으로 요청을 받은 시각</p>`;
  const cards = [
    card('API 인벤토리 현황', inventory, { period: '누적' }),
    card('트래픽 수집', seen, { period: '누적' }),
    card('이상 징후 알림', pending('트래픽 이상 징후 알림과 근거', '권한 판정(BOLA)과 따로 표시합니다'), { period: '최근 24시간' }),
    card('읽기 검사 결과', pending('정상 · 보류 · BOLA 판정과 근거', '이상 징후 알림이 검사를 자동으로 시작하지 않습니다'), { period: '최근 24시간' }),
    card('분석기 상태', pending('기본 분석기와 조직 ML 분석기의 연결·실패 상태', '분석기 관리 화면에서 규칙을 조정합니다')),
  ];
  if (user.role === 'admin') {
    const rows = (await api('/api/audit')).slice(0, 6);
    cards.push(card('최근 감사 이력', auditTable(rows), { period: '최근 6건', wide: true }));
  }
  $('#page').innerHTML = `<div class="grid">${cards.join('')}</div>`;
}

const resultLabel = { ok: '성공', failed: '실패', denied: '거부', locked: '잠김' };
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
  if (path === '/audit') {
    $('#page-title').textContent = '감사 이력';
    $('#page').innerHTML = card('로그인·권한 거부·변경 작업', auditTable(await api('/api/audit')), { period: '최근 100건', wide: true });
    return;
  }
  const [title, what, next] = PENDING_PAGES[path];
  $('#page-title').textContent = title;
  $('#page').innerHTML = card(title, pending(what, next), { wide: true });
}

$('#logout').addEventListener('click', async () => {
  await fetch('/api/logout', { method: 'POST' });
  location.href = '/login';
});

main().catch((error) => { $('#page').innerHTML = `<p class="form-error">불러오지 못했습니다: ${safe(error.message)}</p>`; });
