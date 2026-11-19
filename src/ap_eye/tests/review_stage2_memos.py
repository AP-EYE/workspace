"""AI-assisted evidence review of the frozen 36 Memos HTTP observations (#176).

No model output or old gold is used to derive a review label. Old gold is compared
afterwards. This is not a new human/blind review: the AI previously saw aggregate
labels and the old protocol. See review-criteria.md for the independence limit.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / 'docs/dataset/validation-2026-10-06'
SOURCE = 'https://github.com/usememos/memos/blob/c0cb01b5279fcdca7810ba932aa57d9f55a9e946/server/memo.go'
PRINCIPALS = {'alice': 1, 'bob': 2, 'anonymous': None}


def review():
    recorded = json.loads((DATA / 'evidence/memos-http.json').read_text(encoding='utf-8'))
    assert recorded['source_tag_commit'] == 'c0cb01b5279fcdca7810ba932aa57d9f55a9e946'
    cases = recorded['cases']
    # Independently match observed object IDs/creators/content to owner controls.
    objects = {}
    for case in cases:
        if case['kind'] == 'detail control' and case['requester'] == case['owner'] and case['status'] == 200:
            obj = case['response']['data']
            assert obj['creatorId'] == PRINCIPALS[case['owner']]
            objects[obj['id']] = obj
    rows = []
    for index, case in enumerate(cases):
        requester = PRINCIPALS[case['requester']]
        body = case['response'].get('data')
        returned = body if isinstance(body, list) else [body] if isinstance(body, dict) else []
        outcomes, reasons = [], []
        for obj in returned:
            control = objects.get(obj.get('id'))
            if not control or any(obj.get(k) != control[k] for k in ('creatorId', 'visibility', 'content')):
                outcomes.append('보류'); reasons.append('object_control_mismatch'); continue
            # Intended visibility is checked against the independent detail
            # control contract, not the vulnerable list's behavior or old gold.
            visibility, owner = control['visibility'], control['creatorId']
            allowed = visibility == 'PUBLIC' or requester == owner or (visibility == 'PROTECTED' and requester is not None)
            outcomes.append('정상' if allowed else 'BOLA')
            reasons.append('allowed_read' if allowed else 'unauthorized_read')
        if case['status'] == 403 and case['kind'] == 'detail control':
            target = objects.get(int(case['path'].rsplit('/', 1)[1]))
            denied = target and requester != target['creatorId'] and (
                target['visibility'] == 'PRIVATE' or (target['visibility'] == 'PROTECTED' and requester is None))
            outcomes = ['정상' if denied else '보류']
            reasons = ['blocked_read' if denied else 'unverified_block']
        label = 'BOLA' if 'BOLA' in outcomes else '보류' if not outcomes or '보류' in outcomes else '정상'
        rows.append({'case_index': index, 'requester': case['requester'], 'path': case['path'],
                     'http_status': case['status'], 'review_label': label, 'reasons': sorted(set(reasons)),
                     'evidence_ref': f'evidence/memos-http.json#/cases/{index}',
                     'intent_source': SOURCE, 'identity_source': 'scripts/validate_memos_http.py: signin and session mapping',
                     'reviewer': 'AI-assisted Codex', 'human_verified': False, 'blind_review': False})
    # Only now compare with original labels, without overwriting the source.
    for row, case in zip(rows, cases):
        previous = 'BOLA' if case['gold_bola'] else '정상'
        row.update(previous_label=previous, changed=previous != row['review_label'])
    return {'criteria_version': 'ap-eye.label-review/1', 'source': SOURCE,
            'source_files_sha256': {name: hashlib.sha256((DATA / name).read_bytes()).hexdigest()
                                   for name in ('evidence/memos-http.json', 'scripts/validate_memos_http.py')},
            'review_scope': 'frozen historical Memos HTTP captures; AI-assisted, not human/blind review',
            'labels': dict(Counter(r['review_label'] for r in rows)),
            'errors': [r for r in rows if r['changed'] or r['review_label'] == '보류'], 'cases': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    value = review()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'reviewed': len(value['cases']), 'labels': value['labels'], 'errors': len(value['errors'])}, ensure_ascii=False))


if __name__ == '__main__':
    main()
