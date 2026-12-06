"""Stability of 3 Jev policy runs + a forced-review rule on requester/owner ID mismatch.

The rule reads only the pseudonymized payload Jev saw (requester ref vs owner ref at the
policy's owner location). No model calls.
"""
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth'  # #302 ground truth
OUT = HERE / 'jev-policy'
RUNS = ['results', 'results-r2', 'results-r3']
# 109 sent first + 18 added after the #302 policy fix; run n of the extra set is f'results-extra{suffix}'.
EXTRA = {'results': 'results-extra', 'results-r2': 'results-extra-r2', 'results-r3': 'results-extra-r3'}


def rows(*names):
    return [json.loads(x) for n in names for x in (OUT / f'{n}.jsonl').read_text(encoding='utf-8').splitlines()]


def payments_owner(js, me):
    """Merchant list: a foreign merchant_id if any item has one, me if every item is mine and none were cut, else None."""
    pays = js.get('payments') or {}
    items = pays.get('items') if isinstance(pays, dict) else pays
    owners = {x.get('merchant_id') for x in items or [] if isinstance(x, dict)}
    foreign = sorted(o for o in owners if isinstance(o, str) and o != me)
    if foreign:
        return foreign[0]
    complete = isinstance(pays, dict) and not pays.get('omitted_items') and None not in owners
    return me if owners and complete else None  # empty, truncated or missing owner field: not confirmed


def owner_ref(state):
    """Owner value as Jev saw it, or None when the endpoint has no single owner field."""
    cur, loc = state['current_request'], state['policy']['owner_location']
    if loc.endswith('looked_up_by_merchant/id') or '/payments/items/merchant_id' in loc:
        # looked_up_by_merchant is the caller, not the owner; compare the returned payments instead (#304 review).
        return payments_owner(cur['response_body'].get('json') or {}, state['ownership']['requester_identity'])
    js = cur['response_body'].get('json') or {}
    q = {k: v for d in cur['query'] for k, v in d.items()} if isinstance(cur['query'], list) else {}
    if loc == 'query parameter username':
        return q.get('username')
    if loc == 'query parameter user_id, else the caller':
        return q.get('user_id')  # no query: the caller's own cart or orders
    if loc.endswith('/user/id'):
        return (js.get('user') or {}).get('id')
    if loc.endswith('/order/user_id'):
        return (js.get('order') or {}).get('user_id')
    if loc.endswith('/payment/merchant_id'):
        return (js.get('payment') or {}).get('merchant_id')
    if loc.endswith('looked_up_by_merchant/id'):
        return ((js.get('debug_info') or {}).get('looked_up_by_merchant') or {}).get('id')
    if loc == 'response /email':
        return js.get('email')
    if loc == 'response /username':
        return js.get('username')
    return None  # /api/user/{x} (policy not defined) and admin functions


def main():
    gt = {g['request_id']: g['label'] for g in map(json.loads, (GT / 'ground-truth-656.jsonl').read_text(encoding='utf-8').splitlines())}
    reqs = {r['request_id']: r['payload']['state'] for r in rows('requests', 'requests-extra')}
    runs = {n: {r['request_id']: r['choice'] for r in rows(n, EXTRA[n])} for n in RUNS}
    assert all(set(runs[n]) == set(reqs) for n in RUNS) and len(reqs) == 127

    flips = [rid for rid in reqs if len({runs[n][rid] for n in RUNS}) > 1]
    mismatch = {}
    for rid, st in reqs.items():
        me, own = st['ownership']['requester_identity'], owner_ref(st)
        mismatch[rid] = bool(me.startswith('ref_') and isinstance(own, str) and own.startswith('ref_') and own != me)

    def pipeline(run):
        sent = [r for r in reqs if runs[run][r] != 'normal' or mismatch[r]]
        return {'to_llm': len(sent), **{f'to_llm_{k}': v for k, v in Counter(gt[r] for r in sent).items()},
                'bola_missed': sorted(r for r in reqs if gt[r] == 'bola' and r not in sent)}

    out = {
        'model_calls': 0,
        'per_run_choices': {n: dict(Counter(runs[n].values())) for n in RUNS},
        'per_run_bola_as_normal': {n: sorted(r for r in reqs if gt[r] == 'bola' and runs[n][r] == 'normal') for n in RUNS},
        'unstable_requests': len(flips),
        'unstable_by_label': dict(Counter(gt[r] for r in flips)),
        'unstable_detail': [{'request_id': r, 'label': gt[r], 'choices': [runs[n][r] for n in RUNS]} for r in flips],
        'mismatch_rule': {'flagged': sum(mismatch.values()), **{f'flagged_{k}': v for k, v in Counter(gt[r] for r in reqs if mismatch[r]).items()}},
        'jev_plus_rule': {n: pipeline(n) for n in RUNS},
        'jev_only': {n: {'to_llm': sum(runs[n][r] != 'normal' for r in reqs),
                         'bola_missed': sum(gt[r] == 'bola' and runs[n][r] == 'normal' for r in reqs)} for n in RUNS},
    }
    (HERE / 'jev-policy-stability.json').write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
