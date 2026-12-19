"""Aggregate the #327 feature baseline and archived Akto coverage on #289.

Only reads the pinned, pseudonymized snapshot. No tool verdicts are inferred.
"""
from collections import Counter, defaultdict
import json

from akto_archive import HERE, LEDGER, LOCK, MANIFEST, audit
from case_alignment import require
from score import divide, read_jsonl, unique


def feature_counts(rows):
    """A binary flag means 'selected for review', not an access decision."""
    counts = Counter()
    for row in rows:
        value = row["owner_is_other"]
        require(type(value) is int and value in (-1, 0, 1), "invalid ownership feature")
        positive = row["source_label"] == "positive"
        require(row["source_label"] in ("positive", "negative"), "invalid reference")
        if value == 1:
            counts["tp" if positive else "fp"] += 1
        else:
            counts["fn" if positive else "tn"] += 1
        if value == -1:
            counts["unknown_positive" if positive else "unknown_negative"] += 1
    tp, fp, tn, fn = (counts[k] for k in ("tp", "fp", "tn", "fn"))
    return dict(n=len(rows), tp=tp, fp=fp, tn=tn, fn=fn,
                unknown_positive=counts["unknown_positive"],
                unknown_negative=counts["unknown_negative"],
                precision=divide(tp, tp + fp), recall=divide(tp, tp + fn),
                fpr=divide(fp, fp + tn), accuracy=divide(tp + tn, len(rows)))


def summarize(rows):
    pilot = [row for row in rows if row["scope"] == "pilot"]
    states = defaultdict(Counter)
    for row in pilot:
        states[row["baseline_source_state"]][str(row["owner_is_other"])] += 1
    return {
        "feature_baseline": feature_counts(rows),
        "flagged_by_truth": Counter(row["truth_status"] for row in rows if row["owner_is_other"] == 1),
        "unknown_by_truth": Counter(row["truth_status"] for row in rows if row["owner_is_other"] == -1),
        "akto_scope": Counter(row["scope"] for row in rows),
        "pilot_source_states_by_feature": states,
    }


def report():
    dataset = HERE / "../../dataset/issue289-development-v1"
    # audit verifies input and truth hashes, row identity and archived observations.
    _, _, _, ledger, _ = audit(dataset)
    inputs = unique(read_jsonl(dataset / "development-input.jsonl.gz"))
    features = {rid: row["features"]["owner_is_other"] for rid, row in inputs.items()}
    indexed = unique(dict(zip(LEDGER, values, strict=True)) for values in ledger)
    require(indexed.keys() <= features.keys(), "missing original input")
    by_app = defaultdict(list)
    for rid, row in indexed.items():
        require(row["app"] == inputs[rid]["app"], "app mismatch")
        row["owner_is_other"] = features[rid]
        by_app[row["app"]].append(row)
    return {
        "schema": "ap-eye.issue335.source-comparison/1",
        "manifest_sha256": MANIFEST, "archive_sources_sha256_lf": LOCK,
        "development": len(inputs), "excluded": len(inputs) - len(indexed),
        "baseline": "owner_is_other == 1", "unknown_feature": -1,
        "all_apps": summarize(list(indexed.values())),
        "by_app": {app: summarize(rows) for app, rows in by_app.items()},
    }


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, sort_keys=True))
