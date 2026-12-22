#!/usr/bin/env python3
"""#383: turn a run_cases.py result JSON into the de-identified results/p2-summary.csv.

usage: python summarize_results.py results/p2-YYYYMMDD-HHMMSS.json [out.csv]

Checks before writing: every expected case appears once, every case has exactly the 9 templates,
no (case, template) pair is missing or duplicated. Only stage, status codes, similarity and the
skip stage name are written; Akto error text (which can quote response bodies) is reduced to the
filter name.
"""
import csv
import json
import re
import sys
from pathlib import Path

CASES = ['D1', 'D2', 'D3', 'V1', 'V2', 'V3', 'V4']
TEMPLATES = ['ADD_USER_ID', 'FUZZ_USER_ID', 'REPLACE_AUTH_TOKEN', 'APEYE383_MID_NO_PRIVATE_GATE',
             'APEYE383_OWNER_REQ', 'APEYE383_OWNER_RESP', 'APEYE383_OWNER_RESP_POLICY',
             'APEYE383_OWNER_RESP2', 'APEYE383_OWNER_RESP2_POLICY']


def reason(stage):
    if stage['stage'] != 'SKIP':
        return ''
    text = ' '.join(stage['reason'])
    if 'No test requests created' in text:
        return 'no_test_requests_created'
    m = re.search(r'skipping execution:\s*\n\s*\n([a-z_]+)(?::([a-z_]+))?', text)
    if not m:
        return 'api_selection_filters'
    first, sub = m.group(1), m.group(2)
    if first in ('response_payload', 'query_param') and not sub:
        sub = 'for_one key'
    return 'api_selection_filters: ' + first + (':' + sub if sub else '')


def main():
    src = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path('results') / 'p2-summary.csv'
    rows = json.loads(src.read_text(encoding='utf-8'))['rows']
    ids = [r['case_id'] for r in rows]
    assert sorted(ids) == sorted(CASES) and len(ids) == len(set(ids)), ('cases', ids)
    for r in rows:
        assert sorted(r['stages']) == sorted(TEMPLATES), (r['case_id'], sorted(r['stages']))
    order = {c: i for i, c in enumerate(CASES)}
    with out.open('w', newline='', encoding='utf-8-sig') as fh:
        w = csv.writer(fh)
        w.writerow(['case_id', 'app', 'expected', 'template', 'stage', 'test_status', 'percentage_match', 'skip_reason'])
        n = 0
        for r in sorted(rows, key=lambda x: order[x['case_id']]):
            for t in TEMPLATES:
                s = r['stages'][t]
                w.writerow([r['case_id'], r['app'], r['expected'], t, s['stage'],
                            ';'.join(map(str, s.get('test_status', []))),
                            ';'.join(f'{x:.1f}' for x in s.get('percentage_match', []) if x is not None),
                            reason(s)])
                n += 1
    assert n == len(CASES) * len(TEMPLATES)
    print(json.dumps({'out': str(out), 'rows': n, 'cases': len(CASES), 'templates': len(TEMPLATES)}))


if __name__ == '__main__':
    main()
