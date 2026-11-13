"""Evaluate one frozen request-level research signal against separate labels."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path


def evaluate_request_rule(run: Path, frozen: Path) -> dict:
    rule_bytes = frozen.read_bytes()
    rule = json.loads(rule_bytes)
    if (rule.get("name") != "research_path_dotdot_candidate_v1"
            or rule.get("feature") != "path_dotdot_segment"
            or rule.get("condition") != "equals true"
            or rule.get("label_target") != "ATRDF request Attack_Tag == Directory Traversal"):
        raise ValueError("unsupported or changed frozen rule")
    labels = {}
    with (run / "labels.jsonl").open(encoding="utf-8") as inp:
        for line in inp:
            label = json.loads(line)
            if label["event_id"] in labels:
                raise ValueError("duplicate label")
            labels[label["event_id"]] = label
    counts = Counter()
    seen = set()
    with (run / "events.jsonl").open(encoding="utf-8") as inp:
        for line in inp:
            event = json.loads(line)
            event_id = event["event_id"]
            if event_id in seen or event_id not in labels:
                raise ValueError("missing/duplicate event label")
            seen.add(event_id)
            label = labels[event_id]
            positive = label.get("original_attack_type") == "Directory Traversal"
            evidence = event.get("features", {}).get("path_dotdot_segment")
            if not isinstance(evidence, bool):
                counts["unevaluable"] += 1
            elif label.get("original_label") is None:
                counts["unlabelled_alerts" if evidence else "unlabelled_no_alerts"] += 1
            elif positive and evidence:
                counts["tp"] += 1
            elif positive:
                counts["fn"] += 1
            elif evidence and label["original_label"] == "normal":
                counts["fp_normal"] += 1
            elif evidence:
                counts["fp_other_attack"] += 1
            else:
                counts["tn"] += 1
    if len(seen) != len(labels):
        raise ValueError("event/label count mismatch")
    output = {name: counts[name] for name in ("tp", "fn", "fp_normal", "fp_other_attack", "tn", "unevaluable",
                                               "unlabelled_alerts", "unlabelled_no_alerts")}
    output["rows"] = len(seen)
    output["precision"] = (counts["tp"] / (counts["tp"] + counts["fp_normal"] + counts["fp_other_attack"])
                           if counts["tp"] + counts["fp_normal"] + counts["fp_other_attack"] else None)
    output["recall"] = counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else None
    output["rule_sha256"] = hashlib.sha256(rule_bytes).hexdigest()
    output["assessment"] = ("unlabelled_only_alert_counts_not_detection_performance"
                            if counts["unlabelled_alerts"] + counts["unlabelled_no_alerts"] == len(seen)
                            else "request_label_comparison_not_external_detection")
    return output
