"""Rule prefilter before the 2nd LLM, measured on the 656 set (no model calls).

Filters use only observable request facts (status, path, response has data), never
ground-truth labels. Labels are joined only afterwards to count what each stage keeps.
"""
from collections import Counter
import json
import sys
from pathlib import Path
from urllib.parse import unquote


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth'  # #302 ground truth
sys.path.insert(0, str(GT))
from label_all import ADMIN_EP, PUBLIC_EP, RAW, SELF_EP, body, has_data, logged, match
JEV = ROOT / 'docs/research/2026-12-04-jev-artex/live-first/results.jsonl'


def stage(r):
    """Return the first rule that drops the request, or None if it goes to the LLM."""
    app, st = r['campaign_app'], r['http_status']
    path = unquote(r['filebeat_source']['url']['path'])
    if not 200 <= st < 300:
        return '1_non_2xx'
    if match(app, path, PUBLIC_EP) or (match(app, path, SELF_EP) and path != '/api/getSolves'):
        return '2_public_or_self_endpoint'
    if logged(r) == 'full' and not match(app, path, ADMIN_EP) and not has_data(body(r)):
        return '3_no_object_data'
    return None


def main():
    gt = {g['request_id']: g for g in map(json.loads, (GT / 'ground-truth-656.jsonl').read_text(encoding='utf-8').splitlines())}
    jev = {j['request_id']: j['choice'] for j in map(json.loads, JEV.read_text(encoding='utf-8').splitlines())}
    raw = {r['campaign_request_id']: r for r in (json.loads(x) for x in RAW.read_text(encoding='utf-8').splitlines()[1::2])}
    drop = {rid: stage(raw[rid]) for rid in gt}

    def count(ids):
        return {'total': len(ids), **Counter(gt[i]['label'] for i in ids)}

    rules_left = [i for i in gt if drop[i] is None]
    out = {
        'model_calls': 0,
        'all': count(list(gt)),
        'dropped_by_stage': {s: count([i for i in gt if drop[i] == s]) for s in sorted({d for d in drop.values() if d})},
        'rules_only_to_llm': count(rules_left),
        'jev_only_to_llm': count([i for i in gt if jev[i] != 'normal']),
        'rules_then_jev_to_llm': count([i for i in rules_left if jev[i] != 'normal']),
        'jev_normal_after_rules': count([i for i in rules_left if jev[i] == 'normal']),
        'rules_left_by_endpoint': dict(Counter(f"{gt[i]['app']} {gt[i]['path'] if '/api/user/' not in gt[i]['path'] else '/api/user/{x}'}"
                                               for i in rules_left).most_common()),
    }
    assert all(drop[i] is None for i in gt if gt[i]['label'] == 'bola'), 'rule dropped a BOLA'
    (HERE / 'prefilter-result.json').write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
