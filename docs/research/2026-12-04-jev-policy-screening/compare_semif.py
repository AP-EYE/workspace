"""Jev vs local SemIf (Qwen3-4B) on the same 109 policy payloads. No model calls.

Compares hard choices and, because SemIf answers suspect for almost everything, also how well
P(normal) separates ground-truth normal from BOLA (pairwise AUC, Mann-Whitney).
"""
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth'
OLD = ROOT / 'docs/research/2026-12-04-jev-artex'
# Policy runs: 109 sent first + 18 added after the #302 policy fix (same runner and model).
RUNS = {'jev_policy': [HERE / 'jev-policy/results.jsonl', HERE / 'jev-policy/results-extra.jsonl'],
        'semif_policy': [HERE / 'jev-policy/semif-run/results.jsonl', HERE / 'jev-policy/semif-run-extra/results.jsonl'],
        'jev_no_policy': OLD / 'live-first/results.jsonl', 'semif_no_policy': OLD / 'semif-final/results.jsonl'}


def load(paths):
    paths = paths if isinstance(paths, list) else [paths]
    return {r['request_id']: r for p in paths for r in map(json.loads, p.read_text(encoding='utf-8').splitlines())}


def auc(pos, neg):
    """P(score of a BOLA row > score of a normal row); ties count half."""
    return round(sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg)), 4)


def main():
    gt = {g['request_id']: g['label'] for g in map(json.loads, (GT / 'ground-truth-656.jsonl').read_text(encoding='utf-8').splitlines())}
    ids = list(load(RUNS['jev_policy']))
    out = {'requests': len(ids), 'labels': dict(Counter(gt[i] for i in ids)), 'model_calls': 0, 'models': {}}
    for name, path in RUNS.items():
        res = load(path)
        susp = {i: 1 - res[i]['probabilities']['normal'] for i in ids}
        bola = [i for i in ids if gt[i] == 'bola']
        normal = [i for i in ids if gt[i] == 'normal']
        out['models'][name] = {
            'crosstab': dict(sorted(Counter(f"{gt[i]}->{res[i]['choice']}" for i in ids).items())),
            'to_stage2': sum(res[i]['choice'] != 'normal' for i in ids),
            'bola_missed_as_normal': sum(res[i]['choice'] == 'normal' for i in bola),
            'normal_filtered': sum(res[i]['choice'] == 'normal' for i in normal),
            'auc_not_normal_bola_vs_normal': auc([susp[i] for i in bola], [susp[i] for i in normal]),
            'median_latency_ms': sorted(res[i]['latency_ms'] for i in ids)[len(ids) // 2],
        }
    (HERE / 'semif-comparison.json').write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
