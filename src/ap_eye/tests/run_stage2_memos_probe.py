"""Actual local LLM on two frozen, reviewed Memos cases; not a benchmark (#176)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ap_eye.model.stage2 import analyze_stage2, prepare_input
from ap_eye.tests.review_stage2_memos import DATA, SOURCE, review


def inputs():
    # Review independently first. Expected labels are kept outside model inputs.
    reviewed = review()
    original = json.loads((DATA / 'evidence/memos-http.json').read_text(encoding='utf-8'))['cases']
    picks = [next(i for i, c in enumerate(original) if c['requester'] == 'bob' and c['owner'] == 'alice'
                  and c['path'] == '/api/memo/1'),
             next(i for i, c in enumerate(original) if c['requester'] == 'bob' and c['owner'] == 'alice'
                  and c['path'].endswith('&visibility=PRIVATE'))]
    result = []
    for index in picks:
        case = original[index]
        obj = case['response']['data']
        obj = obj[0] if isinstance(obj, list) else obj
        assert obj['creatorId'] == 1 and obj['content']
        ref = f'memos-http:cases:{index}'
        facts = {
            'identity': 'The frozen recorder signed in the reader with the original server and used that authenticated session. '
                        'The reader is a different signed-in member from the target memo creator. Identity mapping was checked against owner controls.',
            'object': 'The requested/returned target memo matches the creator control in memo ID, creator, visibility and synthetic content. '
                      'The target is a memo by the other creator.',
            'authorization': ('Independent intended visibility contract: PUBLIC memos may be read by any member or anonymous user.'
                              if obj['visibility'] == 'PUBLIC' else
                              'Independent intended visibility contract: PRIVATE memos may be read only by their creator. '
                              'There is no share or administrator exception for this reader.'),
            'access': 'The actual captured HTTP response includes this same target memo and its nonempty synthetic content. '
                      'The protected content was actually returned, beyond just an HTTP 200 status.'}
        evidence = [{'ref': f'ev:{kind}:1', 'kind': kind, 'text': text,
                     'source_ref': SOURCE if kind == 'authorization' else ref} for kind, text in facts.items()]
        first = {'status': 'ok', 'decision': 'suspect', 'signals': {}}
        result.append({'case_index': index, 'expected': reviewed['cases'][index]['review_label'],
                       'input': prepare_input(first, evidence=evidence)})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    cases = inputs()
    (args.output / 'inputs.lock.json').write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding='utf-8')
    config = json.loads(args.config.read_text(encoding='utf-8'))
    results = []
    for case in cases:
        run = analyze_stage2(case['input'], analysis_id=f"memos-review-{case['case_index']}", config=config)
        body = run['result']['analysis']
        results.append({'case_index': case['case_index'], 'expected': case['expected'],
                        'observed': body['decision'] if body else None, **run})
        (args.output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'case_index': case['case_index'], 'status': run['result']['status'],
                          'decision': body['decision'] if body else None, 'elapsed_seconds': run['elapsed_seconds']}, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
