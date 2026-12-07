// 공격 지도(11/30 피드백): 출발 국가 -> 이 서버로 들어온 요청을 선으로 그리고, 2차 BOLA 판정이 있는 선을 빨갛게 표시한다.
// 원본 IP는 없다. 게이트웨이가 요청 순간 DB-IP Lite로 조회한 국가만 분석 창별로 모은 값이다.
const MAP_W = 960, MAP_H = 440, LAT_TOP = 84, LAT_BOTTOM = -58;
const SERVER = { country: 'KR', point: [127.0, 37.5], label: '분석 대상 서버 (서울)' };  // ponytail: 서버 위치 고정, 여러 서버면 설정으로
const MAP_CREDIT = 'IP Geolocation by DB-IP (CC BY 4.0) · 지도 Natural Earth · 국기 flag-icons (MIT). 원본 IP는 저장하지 않습니다.';
const flowLabel = { bola: 'BOLA 판정', suspect: '1차 의심', normal: '정상 흐름' };
const flowOrder = { normal: 0, suspect: 1, bola: 2 };

function mapXY([lon, lat]) {
  return [((lon + 180) / 360) * MAP_W, ((LAT_TOP - lat) / (LAT_TOP - LAT_BOTTOM)) * MAP_H];
}

function mapPath(polygons) {
  return polygons.map((rings) => rings.map((ring) => 'M' + ring.map((p) => mapXY(p).map((v) => v.toFixed(1)).join(',')).join('L') + 'Z').join('')).join('');
}

const flowLevel = (flow) => (flow.bola ? 'bola' : flow.suspect ? 'suspect' : 'normal');

function flowCurve(from, to) {
  const [x1, y1] = mapXY(from), [x2, y2] = mapXY(to);
  const lift = Math.min(160, Math.hypot(x2 - x1, y2 - y1) * 0.35);
  return `M${x1.toFixed(1)},${y1.toFixed(1)} Q${((x1 + x2) / 2).toFixed(1)},${(Math.min(y1, y2) - lift).toFixed(1)} ${x2.toFixed(1)},${y2.toFixed(1)}`;
}

function flagImg(code) {
  return `<img class="flag" src="/flags/${safe(code.toLowerCase())}.svg" alt="" width="20" height="15" onerror="this.remove()">`;
}

function attackMapPanel() {
  return `<div class="attack-map-wrap" id="attack-map"><p class="empty">지도를 불러오는 중입니다</p></div>`;
}

async function bindAttackMap() {
  const root = $('#attack-map');
  if (!root) return;
  const world = await fetch('/world-110m.json').then((r) => r.json());
  const byCode = Object.fromEntries(world.countries.filter((c) => c.c).map((c) => [c.c, c]));
  const land = world.countries.map((c) => `<path class="map-land" data-code="${safe(c.c || '')}" d="${mapPath(c.p)}"></path>`).join('');
  const [sx, sy] = mapXY(SERVER.point);
  root.innerHTML = `<p id="map-outcomes">BOLA 집계를 불러오는 중입니다.</p><div class="map-stage"><svg class="attack-map" viewBox="0 0 ${MAP_W} ${MAP_H}" role="img" aria-label="출발 국가에서 서버로 들어온 요청 지도" aria-describedby="map-outcomes">
      <g class="map-lands">${land}</g><g class="map-flows"></g><g class="map-markers"></g>
      <g class="map-marker" data-x="${sx}" data-y="${sy}"><circle class="map-server" r="6"></circle></g></svg>
    <div class="map-zoom" role="group" aria-label="지도 확대"><button type="button" data-zoom="in" aria-label="확대" title="확대"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button><button type="button" data-zoom="out" aria-label="축소" title="축소"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M5 12h14"/></svg></button><button type="button" data-zoom="reset" aria-label="전체 보기" title="전체 보기"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg></button></div>
    <div class="map-tip" hidden></div></div>
    <p class="map-legend"><span class="map-key map-key-bola">BOLA 판정 (2차)</span><span class="map-key map-key-suspect">1차 의심</span><span class="map-key map-key-normal">정상 흐름</span><span class="map-key map-key-server">${safe(SERVER.label)}</span></p>
    <ul class="map-origins"></ul>`;
  const svg = root.querySelector('svg'), tip = root.querySelector('.map-tip'), stage = root.querySelector('.map-stage');
  let view = { x: 0, y: 0, w: MAP_W, h: MAP_H }, flows = new Map();

  // 확대해도 국기·점 크기는 그대로 두고 위치만 따라가게 한다
  const applyView = () => {
    svg.setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
    const k = view.w / MAP_W;
    svg.querySelectorAll('.map-marker').forEach((g) => g.setAttribute('transform', `translate(${g.dataset.x},${g.dataset.y}) scale(${k})`));
  };
  const zoomAt = (factor, cx = view.x + view.w / 2, cy = view.y + view.h / 2) => {
    const w = Math.min(MAP_W, Math.max(MAP_W / 12, view.w / factor)), h = w * MAP_H / MAP_W;
    const x = cx - (cx - view.x) * (w / view.w), y = cy - (cy - view.y) * (h / view.h);
    view = { w, h, x: Math.min(Math.max(x, 0), MAP_W - w), y: Math.min(Math.max(y, 0), MAP_H - h) };
    applyView();
  };
  const svgPoint = (event) => {
    const box = svg.getBoundingClientRect();
    return [view.x + (event.clientX - box.left) / box.width * view.w, view.y + (event.clientY - box.top) / box.height * view.h];
  };
  svg.addEventListener('wheel', (event) => { event.preventDefault(); zoomAt(event.deltaY < 0 ? 1.25 : 0.8, ...svgPoint(event)); }, { passive: false });
  root.querySelectorAll('[data-zoom]').forEach((button) => button.addEventListener('click', () => {
    // 버튼 확대는 서버(서울)를 고정점으로 한다. 휠 확대는 커서 위치 기준
    if (button.dataset.zoom === 'reset') { view = { x: 0, y: 0, w: MAP_W, h: MAP_H }; applyView(); } else zoomAt(button.dataset.zoom === 'in' ? 1.5 : 1 / 1.5, ...mapXY(SERVER.point));
  }));
  let drag = null;
  svg.addEventListener('pointerdown', (event) => { drag = { x: event.clientX, y: event.clientY, view }; svg.setPointerCapture(event.pointerId); });
  svg.addEventListener('pointermove', (event) => {
    if (drag) {
      const box = svg.getBoundingClientRect();
      const x = drag.view.x - (event.clientX - drag.x) / box.width * drag.view.w, y = drag.view.y - (event.clientY - drag.y) / box.height * drag.view.h;
      view = { ...drag.view, x: Math.min(Math.max(x, 0), MAP_W - view.w), y: Math.min(Math.max(y, 0), MAP_H - view.h) };
      applyView();
      return;
    }
    const code = event.target.closest('[data-code]')?.dataset.code;
    const country = code && byCode[code];
    if (!country) { tip.hidden = true; return; }
    const flow = flows.get(code);
    tip.innerHTML = `<strong>${flagImg(code)} ${safe(country.n)} ${safe(code)}</strong>` + (flow
      ? `<span class="map-status map-status-${flowLevel(flow)}">${flowLabel[flowLevel(flow)]}</span><span>요청 ${flow.requests}건 · 분석 창 ${flow.windows}개 · 1차 의심 ${flow.suspect} · BOLA ${flow.bola}</span>${flow.apis.map((a) => `<code>${safe(a)}</code>`).join('')}`
      : '<span>관측된 요청 없음</span>');
    const box = stage.getBoundingClientRect();
    tip.style.left = `${Math.min(event.clientX - box.left + 14, box.width - 240)}px`;
    tip.style.top = `${event.clientY - box.top + 14}px`;
    tip.hidden = false;
  });
  svg.addEventListener('pointerup', () => { drag = null; });
  svg.addEventListener('pointerleave', () => { tip.hidden = true; });

  const draw = async () => {
    if (!root.isConnected) return;
    const geo = await api('/api/traffic/geo');
    const totals = geo.findings || {};
    root.querySelector('#map-outcomes').textContent = `BOLA 판정 ${totals.total_bola ?? 0}건 (평가 ${totals.evaluation_bola ?? 0}건 포함) · 국가 확인 ${totals.known_country_bola ?? 0}건 · 국가 미확인 ${totals.unknown_country_bola ?? 0}건. 같은 요청은 한 번만 집계합니다.`;
    flows = new Map(geo.flows.map((flow) => [flow.country, flow]));
    svg.querySelectorAll('.map-land').forEach((path) => {
      const flow = flows.get(path.dataset.code);
      path.setAttribute('class', `map-land${flow ? ' map-land-' + flowLevel(flow) : ''}${path.dataset.code === SERVER.country ? ' map-land-server' : ''}`);
    });
    const drawn = geo.flows.filter((flow) => byCode[flow.country]).sort((a, b) => flowOrder[flowLevel(a)] - flowOrder[flowLevel(b)]);
    svg.querySelector('.map-flows').innerHTML = drawn.filter((flow) => flow.country !== SERVER.country).map((flow) =>
      `<path class="map-flow map-flow-${flowLevel(flow)}" data-code="${safe(flow.country)}" d="${flowCurve(byCode[flow.country].l, SERVER.point)}" style="stroke-width:${(1.5 + Math.log2(1 + flow.requests) * 0.6).toFixed(1)}"></path>`).join('');
    svg.querySelector('.map-markers').innerHTML = drawn.map((flow) => {
      const [x, y] = mapXY(byCode[flow.country].l), level = flowLevel(flow);
      return `<g class="map-marker" data-code="${safe(flow.country)}" data-x="${x}" data-y="${y}"><circle class="map-origin map-origin-${level}" r="4"></circle></g>`;
    }).join('');
    applyView();
    root.querySelector('.map-origins').innerHTML = geo.flows.map((flow) => `<li class="map-origin-chip map-origin-chip-${flowLevel(flow)}">${flagImg(flow.country)}<strong>${safe(flow.country)}</strong>`
      + `<span>${safe(byCode[flow.country]?.n || '')}</span><span class="map-status map-status-${flowLevel(flow)}">${flowLabel[flowLevel(flow)]}</span><span>${flow.requests}건</span></li>`).join('');
  };
  await draw();
  const timer = setInterval(() => (root.isConnected ? draw().catch(() => {}) : clearInterval(timer)), 15000);
}
