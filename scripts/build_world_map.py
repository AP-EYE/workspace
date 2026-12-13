"""Build ops/web/world-50m.json from Natural Earth 1:50m admin 0 geojson (v5.1.2).

Usage: python scripts/build_world_map.py ne_50m_admin_0_countries.geojson src/ap_eye/ops/web/world-50m.json 0.04
RDP-simplified (eps in degrees), snapped to a 0.02 degree grid, Antarctica dropped.
"""
import json, sys

def signed(r):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(r, r[1:]))

def rdp(pts, eps):
    if len(pts) < 3: return pts
    (x1, y1), (x2, y2) = pts[0], pts[-1]
    dx, dy = x2 - x1, y2 - y1; n = (dx * dx + dy * dy) ** .5 or 1e-12
    i, dmax = 0, -1
    for k in range(1, len(pts) - 1):
        d = abs(dy * pts[k][0] - dx * pts[k][1] + x2 * y1 - y2 * x1) / n if (dx or dy) else ((pts[k][0]-x1)**2+(pts[k][1]-y1)**2)**.5
        if d > dmax: i, dmax = k, d
    if dmax <= eps: return [pts[0], pts[-1]]
    return rdp(pts[:i + 1], eps)[:-1] + rdp(pts[i:], eps)

sys.setrecursionlimit(100000)
src, dst, eps = sys.argv[1], sys.argv[2], float(sys.argv[3])
g = json.load(open(src, encoding='utf-8')); out = []; pts = 0
SHORT = {'KR': '한국', 'CN': '중국', 'TW': '대만', 'KP': '북한', 'AU': '호주', 'ZA': '남아공', 'CF': '중앙아프리카', 'CG': '콩고', 'CD': '콩고민주공화국'}  # dashboard names
main = {f['properties']['ISO_A2'] for f in g['features'] if len(f['properties']['ISO_A2']) == 2}
for f in g['features']:
    p = f['properties']
    # ISO_A2 first; ISO_A2_EH only fills gaps (France, Norway, Taiwan). Territories whose EH code
    # repeats a sovereign country (Indian Ocean Ter. -> AU) get no code, so AU flows land on Australia.
    code = p['ISO_A2'] if len(p['ISO_A2']) == 2 else p['ISO_A2_EH'] if len(p['ISO_A2_EH']) == 2 and p['ISO_A2_EH'] not in main else ''
    if code == 'AQ': continue
    geom = f['geometry']; polys = geom['coordinates'] if geom['type'] == 'MultiPolygon' else [geom['coordinates']]
    P = []
    for poly in polys:
        R = []
        for ring in poly:
            sign = signed(ring) > 0
            ring = rdp(ring[:-1], eps) + [ring[0]]
            r = []
            for x, y in ring:
                q = [round(round(x / .02) * .02, 2), round(round(y / .02) * .02, 2)]
                if not r or r[-1] != q: r.append(q)
            # simplification can flip a sliver ring; drop it, else d3 fills the whole globe
            if len(r) >= 4 and (signed(r) > 0) == sign: R.append(r); pts += len(r)
        if R: P.append(R)
    if P: out.append({'c': code, 'n': SHORT.get(code) or p.get('NAME_KO') or p['NAME'], 'l': [round(p['LABEL_X'], 1), round(p['LABEL_Y'], 1)], 'p': P})
s = json.dumps({'source': 'Natural Earth 1:50m admin 0 countries v5.1.2 (public domain), simplified', 'countries': out}, ensure_ascii=False, separators=(',', ':'))
open(dst, 'w', encoding='utf-8').write(s)
print(len(out), pts, len(s.encode()), 'TW' in {c['c'] for c in out}, 'KR' in {c['c'] for c in out})
