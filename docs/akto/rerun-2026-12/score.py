"""Audit #289 files and score saved request verdicts. No detector or network calls."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re

ARMS = ("ap_eye_final", "akto_before", "akto_after")
NEGATIVE = {"allowed_owner_read", "allowed_public_read",
            "allowed_owner_public_profile", "allowed_cross_user_public_profile", "blocked"}
CONTEXT = {"normal_setup", "normal_setup_or_support", "login_succeeded",
           "authentication_denied_as_expected"}
STATUSES = {"detected", "not_detected", "skip", "abstain", "error", "unmatched"}
HASH = re.compile(r"[0-9a-f]{64}\Z")


def sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_jsonl(path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def unique(rows):
    result = {}
    for row in rows:
        rid = row["request_id"]
        if not isinstance(rid, str) or not rid or rid in result:
            raise ValueError("empty or duplicate request_id")
        result[rid] = row
    return result


def label(truth, method):
    if truth not in NEGATIVE | CONTEXT | {"confirmed_exposure", "inconclusive"}:
        raise ValueError(f"unknown truth_status: {truth}")
    if truth == "inconclusive":
        return "unknown"
    if truth in CONTEXT or method != "GET":
        return "context"
    return "positive" if truth == "confirmed_exposure" else "negative"


def audit(dataset):
    manifest_path = dataset / "manifest-v3.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest["schema"] != "ap-eye.issue289.safe-handoff/3":
        raise ValueError("unsupported dataset schema")
    checked = {}
    for name, expected in manifest["files"].items():
        if Path(name).name != name:
            raise ValueError("manifest filename must be a basename")
        path = dataset / name
        measured = {"sha256": sha256(path), "bytes": path.stat().st_size}
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            measured["rows"] = sum(bool(line.strip()) for line in stream)
        if measured != expected:
            raise ValueError(f"dataset file mismatch: {name}")
        checked[name] = measured
    if sha256(dataset / "policy-observation-config.json") != manifest["policy_observation_config_sha256"]:
        raise ValueError("policy hash mismatch")
    inputs = unique(read_jsonl(dataset / "development-input.jsonl.gz"))
    truths = unique(read_jsonl(dataset / "development-truth.jsonl.gz"))
    if inputs.keys() != truths.keys():
        raise ValueError("input/truth IDs differ")
    cases = []
    apps, categories, truth_counts = defaultdict(Counter), Counter(), Counter()
    for rid, inp in inputs.items():
        truth = truths[rid]
        if inp["split"] != "development" or truth["split"] != "development" or inp["app"] != truth["app"]:
            raise ValueError("split or app mismatch")
        category = label(truth["truth_status"], inp["method"])
        cases.append({"request_id": rid, "app": inp["app"], "api_id": inp["api_id"],
                      "method": inp["method"], "truth_status": truth["truth_status"], "label": category})
        apps[inp["app"]][category] += 1
        categories[category] += 1
        truth_counts[truth["truth_status"]] += 1
    profile = {"schema": "ap-eye.issue335.dataset-audit/1",
               "dataset_manifest_sha256": sha256(manifest_path),
               "development_requests": len(cases), "files": checked,
               "scoring_categories": dict(categories), "by_app": dict(apps),
               "truth_status_counts": dict(truth_counts),
               "evaluation_unit": "request", "is_detection_experiment": False}
    return cases, profile


def validate_bundle(bundle, manifest_hash):
    if bundle.get("schema") != "ap-eye.issue335.saved-results/1":
        raise ValueError("unsupported results schema")
    if bundle.get("arm") not in ARMS:
        raise ValueError("unknown comparison arm")
    if bundle.get("dataset_manifest_sha256") != manifest_hash:
        raise ValueError("results use a different dataset manifest")
    if bundle.get("evaluation_unit") != "request":
        raise ValueError("endpoint results cannot be scored as request verdicts")
    if not isinstance(bundle.get("config_sha256"), str) or not HASH.fullmatch(bundle["config_sha256"]):
        raise ValueError("config_sha256 must identify the frozen configuration")
    for key in ("detector_version", "run_id", "evidence_index"):
        if not isinstance(bundle.get(key), str) or not bundle[key].strip():
            raise ValueError(f"missing provenance: {key}")
    if not isinstance(bundle.get("records"), list):
        raise ValueError("records must be a list")


def divide(numerator, denominator):
    return numerator / denominator if denominator else None


def score(cases, records):
    truth = unique(cases)
    verdicts = unique(records)
    if verdicts.keys() - truth.keys():
        raise ValueError("results contain IDs outside the fixed input")
    for row in verdicts.values():
        status = row.get("status")
        if status not in STATUSES:
            raise ValueError("unsupported result status")
        if not isinstance(row.get("evidence_ref"), str) or not row["evidence_ref"].strip():
            raise ValueError("saved result requires an evidence reference")
        if status in {"detected", "not_detected", "skip", "abstain"} and row.get("case_match") != "verified":
            raise ValueError("a scorable verdict must correspond to the original evaluation case")
        if status not in {"detected", "not_detected"} and (
                not isinstance(row.get("reason"), str) or not row["reason"].strip()):
            raise ValueError("non-verdict outcome requires a reason")
    matrix = defaultdict(Counter)
    for rid, case in truth.items():
        matrix[case["label"]][verdicts.get(rid, {}).get("status", "missing")] += 1
    pos, neg = matrix["positive"], matrix["negative"]
    blockers = sum(c[s] for c in (pos, neg) for s in ("missing", "error", "unmatched"))
    total_pos, total_neg = sum(pos.values()), sum(neg.values())
    complete = blockers == 0 and total_pos + total_neg > 0
    tp, fp, tn = pos["detected"], neg["detected"], neg["not_detected"]
    tested_pos = pos["detected"] + pos["not_detected"] + pos["abstain"]
    return {
        "state": "complete" if complete else ("incomplete" if records else "not_run"),
        "input_requests": len(cases), "result_records": len(records),
        "scoring_requests": total_pos + total_neg,
        "observed_tp": tp, "observed_fp": fp, "observed_tn": tn,
        "observed_positive_non_alerts": pos["not_detected"] + pos["skip"] + pos["abstain"],
        "outcomes_by_truth": {key: dict(value) for key, value in matrix.items()},
        "metrics": {
            "fn_including_skip_and_abstain": total_pos - tp if complete else None,
            "precision": divide(tp, tp + fp) if complete else None,
            "recall_all_positives": divide(tp, total_pos) if complete else None,
            "recall_tested_positives": divide(tp, tested_pos) if complete else None,
            "fpr_decided_negatives": divide(fp, fp + tn) if complete else None,
            "tested_positive_coverage": divide(tested_pos, total_pos) if complete else None,
        },
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--results", action="append", default=[], type=Path)
    args = parser.parse_args()
    dataset, output = args.dataset.resolve(), args.output.resolve()
    if output == dataset or dataset in output.parents:
        raise ValueError("output must not be inside the source dataset")
    cases, profile = audit(dataset)
    arms = {}
    for path in args.results:
        bundle = json.loads(path.read_text(encoding="utf-8-sig"))
        validate_bundle(bundle, profile["dataset_manifest_sha256"])
        arm = bundle["arm"]
        if arm in arms:
            raise ValueError("one result bundle per arm; do not mix configurations")
        arms[arm] = {"provenance": {k: v for k, v in bundle.items() if k != "records"},
                     "result_file_sha256": sha256(path), **score(cases, bundle["records"])}
    for arm in ARMS:
        if arm not in arms:
            arms[arm] = score(cases, [])
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "dataset-audit.json", profile)
    write_json(output / "comparison.json", {"schema": "ap-eye.issue335.comparison/1",
               "dataset_manifest_sha256": profile["dataset_manifest_sha256"],
               "scorer_sha256": sha256(__file__), "arms": arms,
               "note": "Counts describe saved verdicts. This command does not run detectors or verify the meaning of evidence references."})
    with (output / "request-ledger.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(cases[0]))
        writer.writeheader()
        writer.writerows(cases)
    with (output / "comparison.csv").open("w", encoding="utf-8", newline="") as stream:
        metric_names = list(arms[ARMS[0]]["metrics"])
        writer = csv.DictWriter(stream, fieldnames=["arm", "state", "result_records", *metric_names])
        writer.writeheader()
        for arm in ARMS:
            item = arms[arm]
            writer.writerow({"arm": arm, "state": item["state"], "result_records": item["result_records"],
                             **{k: "NA" if v is None else v for k, v in item["metrics"].items()}})
    print(json.dumps({"requests": len(cases), "categories": profile["scoring_categories"],
                      "arms": {k: v["state"] for k, v in arms.items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
