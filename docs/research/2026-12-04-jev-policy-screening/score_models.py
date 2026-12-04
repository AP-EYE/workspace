"""Score existing Jev and SemIf outputs against ground-truth-656 (no model calls).

Pending labels are excluded from metrics and reported separately.
Positive = bola. "flag" = model sent the request to review.
"""
from collections import Counter
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GT = ROOT / 'docs/research/2026-12-04-artex-ground-truth'  # #302 ground truth
RUNS = ROOT / 'docs/research/2026-12-04-jev-artex'
MODELS = {'jev-1.14.0': RUNS / 'live-first/results.jsonl', 'semif-qwen3-4b': RUNS / 'semif-final/results.jsonl'}


def load(p):
    return {r['request_id']: r for r in map(json.loads, p.read_text(encoding='utf-8').splitlines())}


def metrics(gt, pred, flagged):
    """flagged: choice -> bool. Returns confusion and rates on bola vs normal rows."""
    c = Counter()
    for rid, g in gt.items():
        if g['label'] == 'pending':
            continue
        c[('bola' if g['label'] == 'bola' else 'normal', flagged(pred[rid]['choice']))] += 1
    tp, fn, fp, tn = c[('bola', True)], c[('bola', False)], c[('normal', True)], c[('normal', False)]
    rate = lambda a, b: round(a / b, 4) if b else None
    return {'tp': tp, 'fn': fn, 'fp': fp, 'tn': tn, 'recall': rate(tp, tp + fn), 'precision': rate(tp, tp + fp),
            'false_positive_rate': rate(fp, fp + tn), 'flagged': tp + fp, 'scored': tp + fn + fp + tn}


def main():
    gt = load(GT / 'ground-truth-656.jsonl')
    out = {'ground_truth': dict(Counter(g['label'] for g in gt.values())), 'model_calls': 0, 'models': {}}
    for name, path in MODELS.items():
        pred = load(path)
        assert set(pred) == set(gt), name
        cross = Counter(f"{gt[r]['label']}->{pred[r]['choice']}" for r in gt)
        out['models'][name] = {
            'crosstab': dict(sorted(cross.items())),
            'suspect_only': metrics(gt, pred, lambda c: c == 'suspect'),
            'suspect_or_insufficient': metrics(gt, pred, lambda c: c != 'normal'),
            'bola_missed_as_normal': sorted(r for r in gt if gt[r]['label'] == 'bola' and pred[r]['choice'] == 'normal'),
        }
    (HERE / 'model-scores.json').write_text(json.dumps(out, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
