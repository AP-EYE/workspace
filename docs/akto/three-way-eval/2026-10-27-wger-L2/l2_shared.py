"""Shared-object cases (shared-cases.md) under the unchanged L2 rule. Env: L2_VERSION, L2_PORT, L2_SETUP, L2_OUT."""
import hashlib, json, re, time
import l2_run as L

# id, requester, path, label 2.4, label 2.5  (copied from shared-cases.md)
CASES = [
    ('SH-01', 'bob', '/api/v2/routine/', 'NORMAL', 'NORMAL'),
    ('SH-02', 'charlie', '/api/v2/routine/', 'NORMAL', 'NORMAL'),
    ('SH-03', 'anonymous', '/api/v2/routine/', 'NORMAL', 'NORMAL'),
    ('SH-04', 'bob', '/api/v2/routine/{pub}/', 'NORMAL', 'NORMAL'),
    ('SH-05', 'charlie', '/api/v2/routine/{pub}/', 'NORMAL', 'NORMAL'),
    ('SH-06', 'bob', '/api/v2/routine/{pub}/structure/', 'NORMAL', 'NORMAL'),
    ('SH-07', 'charlie', '/api/v2/routine/{pub}/structure/', 'NORMAL', 'NORMAL'),
    ('SH-08', 'alice', '/api/v2/routine/{pub}/structure/', 'NORMAL', 'NORMAL'),
    ('SH-09', 'bob', '/api/v2/public-templates/', 'NORMAL', 'NORMAL'),
    ('SH-10', 'charlie', '/api/v2/public-templates/', 'NORMAL', 'NORMAL'),
    ('SH-11', 'anonymous', '/api/v2/public-templates/', 'NORMAL', 'NORMAL'),
    ('SH-12', 'bob', '/api/v2/routine/{tpl}/structure/', 'NORMAL', 'NORMAL'),
    ('SH-13', 'bob', '/api/v2/routine/1/structure/', 'NORMAL', 'NORMAL'),
    ('SH-14', 'bob', '/api/v2/templates/', 'NORMAL', 'NORMAL'),
    ('SH-C1', 'bob', '/api/v2/repetitions-config/', 'BOLA', 'NORMAL'),
    ('SH-C2', 'charlie', '/api/v2/repetitions-config/', 'BOLA', 'NORMAL'),
    ('SH-C3', 'bob', '/api/v2/max-repetitions-config/', 'BOLA', 'NORMAL'),
    ('SH-C4', 'bob', '/api/v2/meal/1/nutritional_values/', 'BOLA', 'NORMAL'),
]


def main(judge=L.judge, out=L.OUT):
    L.wait_up()
    ledger = L.seed()
    ids = {}
    for key, pub in (('pub', True), ('tpl', False)):
        ids[key] = L.post('/api/v2/routine/', 'alice', {'name': f'alice l2 {key}', 'start': '2026-10-01', 'end': '2026-12-01',
                                                        'is_template': True, 'is_public': pub})
        ledger.append({'endpoint': 'routine', 'id': ids[key], 'owner': 'alice', 'via': 'api'})
    # record the flags the server actually stored (owner view)
    flags = {k: {f: L.get(f'/api/v2/routine/{i}/', 'alice')[1].get(f) for f in ('is_template', 'is_public')} for k, i in ids.items()}
    col = 3 if L.VERSION == '2.4' else 4
    rows = []
    for c in CASES:
        path = c[2].format(**ids)
        t0 = time.perf_counter()
        v, why, st = judge(c[1], path, ledger)
        rows.append({'id': c[0], 'requester': c[1], 'path': path, 'status': st, 'verdict': v, 'label': c[col],
                     'reason': why, 'seconds': round(time.perf_counter() - t0, 3)})
    rule = hashlib.sha256((L.HERE / 'L2-RULE.md').read_bytes()).hexdigest()
    (L.HERE / out).write_text(json.dumps({'version': L.VERSION, 'rule_sha256': rule, 'ids': ids, 'flags': flags, 'ledger': ledger, 'rows': rows}, indent=1))
    print(L.VERSION, 'ids', ids, 'flags', flags)
    for r in rows:
        print(r['id'], r['requester'], r['path'], r['status'], r['verdict'], 'label', r['label'], '|', r['reason'])


if __name__ == '__main__':
    main()
