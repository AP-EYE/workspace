// 공격 지도(11/30 피드백): 접속 국가 -> 이 서버로 들어온 요청을 선으로 그리고, 2차 BOLA 판정이 있는 선을 빨갛게 표시한다.
// 원본 IP는 없다. 게이트웨이가 요청 순간 DB-IP Lite로 조회한 국가만 분석 창별로 모은 값이다.
// Equal Earth 투영(면적 보존, 대륙 모양 자연스러움). 서버가 한국이라 태평양을 가운데 둔다. 남극(-58° 아래)은 잘라낸다.
const MAP_W = 960, LAT_TOP = 84, LAT_BOTTOM = -58;
const mapProjection = d3.geoEqualEarth().rotate([-150, 0]).fitWidth(MAP_W, { type: 'Sphere' });
const MAP_H = (() => {
  const top = mapProjection([150, LAT_TOP])[1], bottom = mapProjection([150, LAT_BOTTOM])[1], [tx, ty] = mapProjection.translate();
  mapProjection.translate([tx, ty - top]);
  return Math.round(bottom - top);
})();
const mapGeoPath = d3.geoPath(mapProjection);
const SERVER = { country: 'KR', point: [127.0, 37.5], label: '분석 대상 서버 (서울)' };  // ponytail: 서버 위치 고정, 여러 서버면 설정으로
const MAP_CREDIT = [
  '국가 정보는 DB-IP (CC BY 4.0)를 사용합니다. 원본 IP는 저장하지 않습니다.',
  '지도는 Natural Earth 1:50m와 d3-geo (ISC), 국기는 flag-icons (MIT)를 사용합니다.',
];
const flowLabel = { bola: 'BOLA 판정', suspect: '1차 의심', hold: '보류', held: '입력 부족',
  undecided: '2차 판정 없음', normal: '정상 흐름' };
const flowOrder = { normal: 0, undecided: 1, held: 2, hold: 3, suspect: 4, bola: 5 };
const MAP_MAX_FLOWS = 15;

const mapXY = (point) => mapProjection(point);
// 국경 링은 d3-geo 방향(바깥 시계방향)으로 저장돼 있다(world-50m.json). 투영 경계를 넘는 다각형은 d3가 잘라 준다.
const mapPath = (polygons) => mapGeoPath({ type: 'MultiPolygon', coordinates: polygons }) || '';

const flowLevel = (flow) => flow.level || 'undecided';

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

// 위협 지도 관례(Fortinet 상단 지표, Radware 국가별 목록, Elastic 방향 곡선, Cloudflare 위치 고지)를
// Astryx 구성으로 옮겼다: 지표는 세로 구분선으로 나눈 한 줄(DividerVertical), 순위는 구분선 있는 List/ListItem,
// 색은 data 토큰(요청량은 blue 순차 ramp, 상태는 red/orange 범주색).
const nf = new Intl.NumberFormat('ko-KR');
const mapKpi = (label, value, note = '', tone = '') => `<div class="map-metric"><span class="map-metric-label">${safe(label)}</span>`
  + `<strong class="map-metric-value${tone ? ' is-' + tone : ''}">${safe(value)}</strong>${note ? `<span class="map-metric-note">${safe(note)}</span>` : ''}</div>`;
const mapStatus = { bola: 'BOLA 판정', suspect: '1차 의심', hold: '보류', held: '입력 부족',
  undecided: '2차 판정 없음', normal: '정상' };

async function bindAttackMap() {
  const root = $('#attack-map');
  if (!root) return;
  const world = await fetch('/world-50m.json').then((r) => r.json());
  const byCode = Object.fromEntries(world.countries.filter((c) => c.c).map((c) => [c.c, c]));
  const land = world.countries.map((c) => `<path class="map-land" data-code="${safe(c.c || '')}" d="${mapPath(c.p)}"></path>`).join('');
  const [sx, sy] = mapXY(SERVER.point);
  root.innerHTML = `<div class="map-layout"><div class="map-stage"><svg class="attack-map" viewBox="0 0 ${MAP_W} ${MAP_H}" role="img" aria-label="요청 출발 국가에서 서버로 들어온 요청 지도">
      <path class="map-ocean" d="${mapGeoPath({ type: 'Sphere' })}"></path><path class="map-graticule" d="${mapGeoPath(d3.geoGraticule10())}"></path><g class="map-lands">${land}</g><g class="map-flows"></g><g class="map-markers"></g>
      <g class="map-marker" data-x="${sx}" data-y="${sy}"><circle class="map-pulse" r="7"></circle><circle class="map-pulse map-pulse-late" r="7"></circle><circle class="map-server" r="5.5"></circle></g></svg>
    <div class="map-zoom" role="group" aria-label="지도 확대"><button type="button" data-zoom="in" aria-label="확대" title="확대"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg></button><button type="button" data-zoom="out" aria-label="축소" title="축소"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M5 12h14"/></svg></button><button type="button" data-zoom="reset" aria-label="전체 보기" title="전체 보기"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg></button></div>
    <div class="map-tip" hidden></div></div>
    <aside class="map-rail"><div class="map-metrics" id="map-kpis"></div><div class="map-rail-head"><h3>국가별 요청</h3></div><ol class="map-rank"></ol></aside></div>
    <div class="map-foot"><div class="map-legend"><span class="map-key map-key-bola">BOLA 판정</span><span class="map-key map-key-suspect">1차 의심</span><span class="map-key map-key-hold">보류</span><span class="map-key map-key-held">입력 부족·판정 없음</span><span class="map-key map-key-normal">정상</span><span class="map-key map-key-server">${safe(SERVER.label)}</span>
      <span class="map-scale">요청량 <span>적음</span><i></i><span>많음</span></span></div></div>`;
  const svg = root.querySelector('svg'), tip = root.querySelector('.map-tip'), stage = root.querySelector('.map-stage');
  let view = { x: 0, y: 0, w: MAP_W, h: MAP_H }, flows = new Map();
  let focusedCode = null, metrics = null, signature = '', loading = false;
  let frame = 0;
  const stopFling = () => { cancelAnimationFrame(frame); frame = 0; };
  const moveView = (x, y) => {
    view = {...view, x:Math.min(Math.max(x, 0), MAP_W - view.w), y:Math.min(Math.max(y, 0), MAP_H - view.h)};
    applyView();
  };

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
  // 순위 행과 지도를 서로 강조한다
  const focus = (code) => {
    focusedCode = code;
    root.querySelectorAll('[data-code]').forEach((el) => el.classList.toggle('is-focus', !!code && el.dataset.code === code));
    root.classList.toggle('has-focus', !!code);
  };
  svg.addEventListener('wheel', (event) => { event.preventDefault(); stopFling(); zoomAt(event.deltaY < 0 ? 1.25 : 0.8, ...svgPoint(event)); }, { passive: false });
  root.querySelectorAll('[data-zoom]').forEach((button) => button.addEventListener('click', () => {
    stopFling();
    // 버튼 확대는 서버(서울)를 고정점으로 한다. 휠 확대는 커서 위치 기준
    if (button.dataset.zoom === 'reset') { view = { x: 0, y: 0, w: MAP_W, h: MAP_H }; applyView(); } else zoomAt(button.dataset.zoom === 'in' ? 1.5 : 1 / 1.5, ...mapXY(SERVER.point));
  }));
  let drag = null;
  svg.addEventListener('pointerdown', event => {
    if (!event.isPrimary || event.button !== 0 || view.w === MAP_W) return;
    stopFling();
    drag = {pointer:event.pointerId, x:event.clientX, y:event.clientY, time:event.timeStamp, vx:0, vy:0};
    svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener('pointermove', (event) => {
    if (drag?.pointer === event.pointerId) {
      const box = svg.getBoundingClientRect();
      const dx = (drag.x - event.clientX) / box.width * view.w, dy = (drag.y - event.clientY) / box.height * view.h;
      const ms = Math.max(event.timeStamp - drag.time, 8);
      drag = {...drag, x:event.clientX, y:event.clientY, time:event.timeStamp, vx:dx/ms, vy:dy/ms};
      moveView(view.x + dx, view.y + dy);
      return;
    }
    const code = event.target.closest('[data-code]')?.dataset.code;
    const country = code && byCode[code];
    if (!country) { tip.hidden = true; focus(null); return; }
    const flow = flows.get(code);
    focus(flow ? code : null);
    tip.innerHTML = `<strong>${flagImg(code)} ${safe(country.n)} ${safe(code)}</strong>` + (flow
      ? `<span class="map-status map-status-${flowLevel(flow)}">${flowLabel[flowLevel(flow)]}</span><span>요청 ${nf.format(flow.requests)}건 · 1차 의심 ${flow.suspect} · BOLA ${flow.bola}</span>${flow.apis.map((a) => `<code>${safe(a)}</code>`).join('')}`
      : '<span>관측된 요청 없음</span>');
    const box = stage.getBoundingClientRect();
    tip.style.left = `${Math.min(event.clientX - box.left + 14, box.width - 260)}px`;
    tip.style.top = `${event.clientY - box.top + 14}px`;
    tip.hidden = false;
  });
  svg.addEventListener('pointerup', event => {
    if (drag?.pointer !== event.pointerId) return;
    const {vx, vy, time} = drag;
    drag = null;
    if (opsMotionQuery.matches || event.timeStamp - time > 65 || Math.hypot(vx, vy) < .2) return;
    const start = performance.now(), {x,y,w,h} = view;
    const dx = Math.max(-w / 5, Math.min(w / 5, vx * 65));
    const dy = Math.max(-h / 5, Math.min(h / 5, vy * 65));
    const coast = now => {
      if (opsMotionQuery.matches) { stopFling(); return; }
      const progress = Math.min(1, (now - start) / 150);
      const eased = 1 - (1 - progress) ** 3;
      moveView(x + dx * eased, y + dy * eased);
      frame = progress < 1 ? requestAnimationFrame(coast) : 0;
    };
    frame = requestAnimationFrame(coast);
  });
  svg.addEventListener('pointercancel', event => { if (drag?.pointer === event.pointerId) drag = null; });
  svg.addEventListener('lostpointercapture', event => { if (drag?.pointer === event.pointerId) drag = null; });
  svg.addEventListener('pointerleave', () => { tip.hidden = true; focus(null); });
  root.querySelector('.map-rank').addEventListener('pointerover', (event) => focus(event.target.closest('[data-code]')?.dataset.code));
  root.querySelector('.map-rank').addEventListener('pointerleave', () => focus(null));

  const draw = async () => {
    if (!root.isConnected) return;
    const geo = await api('/api/traffic/geo');
    const totals = geo.findings || {};
    const nextSignature = JSON.stringify([geo.flows, geo.unknown_requests, totals]);
    if (signature === nextSignature) return;
    signature = nextSignature;
    const oldFlows = flows;
    flows = new Map(geo.flows.map((flow) => [flow.country, flow]));
    const requests = geo.flows.reduce((sum, flow) => sum + flow.requests, 0);
    const max = Math.max(1, ...geo.flows.map((flow) => flow.requests));
    const level = (n) => Math.log1p(n) / Math.log1p(max);  // 0..1, 로그 척도
    const next = [
      ['요청 국가', geo.flows.length, '개국', ''],
      ['국가 확인 요청', requests, '건', ''],
      ['1차 의심', geo.flows.reduce((sum, flow) => sum + flow.suspect, 0), '건', 'suspect'],
      ['BOLA 판정', totals.traffic_bola ?? totals.total_bola ?? 0, '건', 'bola'],
    ];
    const kpis = root.querySelector('#map-kpis');
    const changes = next.map((row, i) => metrics ? row[1] - metrics[i][1] : 0);
    kpis.innerHTML = next.map(([name, value, unit, tone], i) => {
      const delta = changes[i];
      return mapKpi(name, `${nf.format(value)}${unit}`, delta ? `직전 갱신 ${delta > 0 ? '+' : '−'}${nf.format(Math.abs(delta))}${unit}` : '', tone);
    }).join('');
    changes.forEach((delta, i) => {
      if (delta) opsHighlight(kpis.children[i], i === 3 && delta > 0 ? 'alert' : 'change');
    });
    svg.querySelectorAll('.map-land').forEach((path) => {
      const flow = flows.get(path.dataset.code);
      path.setAttribute('class', `map-land${flow ? ' map-land-' + flowLevel(flow) : ''}${path.dataset.code === SERVER.country ? ' map-land-server' : ''}`);
      path.style.setProperty('--level', flow ? (0.25 + 0.75 * level(flow.requests)).toFixed(2) : '');
    });
    // ponytail: 선은 위험도·요청량 상위 MAP_MAX_FLOWS개만 그린다(나머지 국가는 색칠과 목록으로만). 많이 들어와도 겹쳐 뭉개지지 않게.
    const drawn = geo.flows.filter((flow) => byCode[flow.country])
      .sort((a, b) => (flowOrder[flowLevel(b)] - flowOrder[flowLevel(a)]) || (b.requests - a.requests)).slice(0, MAP_MAX_FLOWS)
      .sort((a, b) => flowOrder[flowLevel(a)] - flowOrder[flowLevel(b)]);
    svg.querySelector('.map-flows').innerHTML = drawn.filter((flow) => flow.country !== SERVER.country).map((flow, i) => {
      const d = flowCurve(byCode[flow.country].l, SERVER.point), lv = flowLevel(flow), width = (0.6 + 1.2 * level(flow.requests)).toFixed(1);
      return `<g class="map-flow-group" data-code="${safe(flow.country)}"><path class="map-flow map-flow-${lv}" d="${d}" style="stroke-width:${width}"></path>`
        + `<path class="map-comet map-comet-${lv}" d="${d}" pathLength="100" style="stroke-width:${width};animation-delay:${(-i * 0.37).toFixed(2)}s"></path></g>`;
    }).join('');
    svg.querySelector('.map-markers').innerHTML = drawn.map((flow) => {
      const [x, y] = flow.country === SERVER.country ? [sx, sy] : mapXY(byCode[flow.country].l), lv = flowLevel(flow);
      const r = (1.8 + 1.4 * level(flow.requests)).toFixed(1);
      return `<g class="map-marker" data-code="${safe(flow.country)}" data-x="${x}" data-y="${y}">${metrics && flow.bola > (oldFlows.get(flow.country)?.bola || 0) ? `<circle class="map-pulse map-pulse-bola" r="${r}"></circle>` : ''}<circle class="map-origin map-origin-${lv}" r="${r}"></circle></g>`;
    }).join('');
    applyView();
    const ranked = [...geo.flows].sort((a, b) => (flowOrder[flowLevel(b)] - flowOrder[flowLevel(a)]) || (b.requests - a.requests));
    const unknownBola = totals.unknown_traffic_bola ?? totals.unknown_country_bola ?? 0;
    const item = (code, start, label, value, status) => `<li class="map-item"${code ? ` data-code="${safe(code)}"` : ''}>${start}`
      + `<span class="map-item-text"><span class="map-item-label">${label}</span>${status}</span>`
      + `<span class="map-item-value">${safe(value)}</span></li>`;
    const status = (lv, n) => `<span class="map-item-status is-${lv}">${mapStatus[lv]}${lv !== 'normal' && n ? ` ${n}건` : ''}</span>`;
    const rows = ranked.slice(0, 8).map((flow) => {
      const lv = flowLevel(flow);
      return item(flow.country, flagImg(flow.country), `${safe(byCode[flow.country]?.n || flow.country)}${flow.country === SERVER.country ? ' <em>국내</em>' : ''}`,
        `${nf.format(flow.requests)}건`, status(lv, flow[lv]));
    });
    if (unknownBola || geo.unknown_requests) {
      rows.push(item('', '<span class="map-item-icon" aria-hidden="true">?</span>', '국가 미확인',
        geo.unknown_requests ? `${nf.format(geo.unknown_requests)}건` : '', unknownBola ? status('bola', unknownBola) : ''));
    }
    const rank = root.querySelector('.map-rank');
    rank.innerHTML = rows.join('') || '<li class="map-item-empty">국가가 확인된 요청이 아직 없습니다.</li>';
    if (metrics) rank.querySelectorAll('[data-code]').forEach(item => {
      const current = flows.get(item.dataset.code), before = oldFlows.get(item.dataset.code);
      if (!before || current.requests !== before.requests || current.bola !== before.bola || current.suspect !== before.suspect)
        opsHighlight(item, current.bola > (before?.bola || 0) ? 'alert' : 'change');
    });
    metrics = next;
    focus(focusedCode);
  };
  await draw();
  const timer = setInterval(async () => {
    if (!root.isConnected) { clearInterval(timer); stopFling(); return; }
    if (document.hidden || loading) return;
    loading = true;
    try { await draw(); } catch {} finally { loading = false; }
  }, 15000);
}
