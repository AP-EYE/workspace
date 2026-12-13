"""Compare archived request verdicts for #335. Reads only files, never HTTP logs."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from score import ARMS, STATUSES, label, read_jsonl, score, sha256, unique, validate_bundle

MANIFEST = "647a254d5de0da262a34014aaa74e41ca4c25a30d7c28e6378cee60a8a4304e3"
PREFLIGHT = "0b63f78c35343789ef71f0598593dd9ba1a14c2b72e7ae3f883074efa6066648"
PILOT_FILES = {
    "stock-three-pilot.json": "adc93093e91f022421cf6e63fc565f48f8669511ff82b53ec3a7b7420a736be4",
    "fuzz-name-variant-pilot.json": "8ae3064a8ff227d8bd710c217d718bf347bf7115871782074e05b8a76e672820",
    "fuzz-name-pilot-outcomes.json": "7578d19f5ca12a9e34fe895cedaf5ad87b1b9ee3765457d0ab7401fe9648f6fb",
}
APPS = ("crapi", "dvapi", "vuln-bank", "vulnshop")
READY = {"detected", "not_detected", "skip", "abstain"}
CHECKS = ("requester", "object", "permission", "outcome", "attribution")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checked_text(path, checksum, newline=b"\n"):
    # The original manifest and policy were hashed on Windows; Git stores LF.
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", newline)
    require(hashlib.sha256(data).hexdigest() == checksum, f"wrong snapshot: {path.name}")
    return json.loads(data)


def development(dataset):
    manifest = checked_text(dataset / "manifest-v3.json", MANIFEST, b"\r\n")
    checked_text(dataset / "policy-observation-config.json",
                 manifest["policy_observation_config_sha256"], b"\r\n")
    tables = []
    for kind in ("input", "truth"):
        name = f"development-{kind}.jsonl.gz"
        expected = manifest["files"][name]
        require(sha256(dataset / name) == expected["sha256"], f"changed {kind}")
        table = unique(read_jsonl(dataset / name))
        require(len(table) == expected["rows"], f"wrong row count: {kind}")
        tables.append(table)
    inputs, truth = tables
    require(inputs.keys() == truth.keys(), "input and truth IDs differ")
    cases = {}
    for rid, src in inputs.items():
        ref = truth[rid]
        require(src["split"] == ref["split"] == "development"
                and src["app"] == ref["app"] and src["status"] == ref["status"],
                "different source, split, or status")
        category = label(ref["truth_status"], src["method"])
        if category in {"positive", "negative"}:
            cases[rid] = {"request_id": rid, "app": src["app"], "label": category,
                          "truth_status": ref["truth_status"], "status": src["status"],
                          "response_sha256": ref.get("response_sha256"),
                          "api_id": src["api_id"], "actor_key": src.get("actor_key"),
                          "path_key": src["path_key"]}
    return cases, set(inputs)


def response_class(case, row):
    require(case["app"] == row["app"] and case["truth_status"] == row["truth_status"]
            and case["status"] == row["recorded_status"], "source/report mismatch")
    if row["state"] != "replayed":
        return "replay_missing"
    same_status = row["current_status"] == row["recorded_status"]
    require(row["status_equal"] is same_status, "inconsistent status flag")
    full, partial = row.get("raw_sha256_equal"), row.get("nonsecret_json_equal")
    require((type(full) is bool if case["response_sha256"] else full is None)
            and type(partial) is bool, "inconsistent response evidence")
    require(partial == (row["changed_nonsecret_json_paths"] == [])
            and not (full is True and not partial), "conflicting content flags")
    if not same_status:
        return "status_changed"
    if not partial or full is False:
        return "content_changed"
    return "byte_equal" if full else "partial_only"


def read_replays(cases, artifacts, reports):
    summary = checked_text(artifacts / "replay-preflight-summary.json", PREFLIGHT)
    require(summary["dataset_manifest_sha256"] == MANIFEST, "different replay dataset")
    classes = {}
    for app in APPS:
        path = reports / f"replay-hash-v3-{app}.json"
        data = path.read_bytes()
        info = summary["by_app"][app]
        require(hashlib.sha256(data).hexdigest() == info["private_report_sha256"],
                f"report hash mismatch: {app}")
        report = json.loads(data)
        require(report["schema"] == "ap-eye.issue335.replay-preflight/1"
                and report["app"] == app and len(report["cases"]) == info["cases"],
                "different report header")
        for rid, row in unique(report["cases"]).items():
            require(rid in cases and rid not in classes and row["app"] == app,
                    "duplicate or foreign replay ID")
            classes[rid] = response_class(cases[rid], row)
    require(cases.keys() == classes.keys(), "missing replay IDs")
    return classes


def ambiguity(cases, classes):
    """Diagnostic only: would one label per group contradict the fixed truth?"""
    out = []
    keys = ["app", "api_id", "status"]
    for extra in (None, "path_key", "response_sha256", "actor_key"):
        if extra:
            keys.append(extra)
        groups = defaultdict(Counter)
        for rid, case in cases.items():
            if classes[rid] == "byte_equal":
                groups[tuple(case[k] for k in keys)][case["label"]] += 1
        mixed = [v for v in groups.values() if len(v) > 1]
        out.append({"keys": list(keys), "groups": len(groups), "mixed_groups": len(mixed),
                    "mixed_rows": sum(g.total() for g in mixed),
                    "mixed_positive": sum(g["positive"] for g in mixed),
                    "mixed_negative": sum(g["negative"] for g in mixed),
                    "minimum_disagreements_if_one_label_per_group":
                        sum(min(g.values()) for g in mixed)})
    return out


def inspect_pilot(artifacts, classes):
    def read(name):
        return checked_text(artifacts / name, PILOT_FILES[name])

    stock = read("stock-three-pilot.json")
    variant = read("fuzz-name-variant-pilot.json")
    pair = read("fuzz-name-pilot-outcomes.json")
    ids = set(stock["case_ids"])
    require(len(ids) == len(stock["case_ids"]) == len(variant["case_ids"])
            and ids == set(variant["case_ids"]) and ids <= classes.keys()
            and variant["dataset_manifest_sha256"] == MANIFEST, "different pilot cases")
    for key in ("har_sha256", "collection_id"):
        require(stock[key] == variant[key] == pair[key], "different collection")
    for key in ("baseline_run_id", "variant_run_id", "stock_template_sha256", "variant_loaded_sha256"):
        require(variant[key] == pair[key], "different pilot runs")
    # Membership of a collection is not a request-level result.
    def counts(rows):
        return Counter("no_request_binding" if not test["emitted"] else "api_only"
                       for row in rows for test in row["tests"])

    observations = {"stock": counts(stock["rows"])}
    for group in pair["arms"]:
        observations["name_" + group["arm"]] = counts(group["rows"])
    return ids, {"unique_source_cases": len(ids),
                 "replay_evidence": Counter(classes[rid] for rid in ids),
                 "unmatched_observations": observations}


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def reviewed(row, case):
    """Validate a documented review of the stored evidence, not the contents of that evidence."""
    status = row["status"]
    require(status in STATUSES, "unknown status")
    if status in {"error", "unmatched"}:
        return status
    if not nonempty(row.get("evidence_ref")):
        return "unmatched"
    if status in ("skip", "abstain") and not nonempty(row.get("reason")):
        return "unmatched"
    proof = row.get("case_review")
    if not (row.get("case_match") == "verified" and isinstance(proof, dict)
            and proof.get("app") == case["app"]
            and all(proof.get(k) is True for k in CHECKS)):
        return "unmatched"
    # The preflight snapshot is a separate event. Only a review of the
    # result's own source can establish equivalence.
    basis = proof.get("basis")
    if basis not in {"original", "replay"}:
        return "unmatched"
    if basis == "replay" and not (proof.get("response_equivalent") is True
                                  and nonempty(proof.get("response_ref"))):
        return "unmatched"
    return status


def saved_results(paths, cases, all_ids):
    arms, sources = {}, {}
    for path in paths:
        bundle = json.loads(path.read_bytes())
        validate_bundle(bundle, MANIFEST)
        arm = bundle["arm"]
        require(arm not in arms, "duplicate result bundle")
        records = unique(bundle["records"])
        require(records.keys() <= all_ids, "unknown result ID")
        arm_rows = arms[arm] = {}
        sources[arm] = sha256(path)
        for rid, row in records.items():
            if rid not in cases:
                continue
            result = reviewed(row, cases[rid])
            arm_rows[rid] = {**row, "status": result}
    return {arm: arms.get(arm, {}) for arm in ARMS}, sources


def paired(cases, arms, names):
    ids = [rid for rid in cases
           if all(arms[name].get(rid, {}).get("status") in READY for name in names)]
    complete = len(ids) == len(cases) and bool(ids)
    counts = Counter(cases[rid]["label"] for rid in ids)
    values = {}
    for name in names:
        if not ids:
            break
        result = score([cases[rid] for rid in ids], [arms[name][rid] for rid in ids])
        values[name] = {"tp": result["observed_tp"], "fp": result["observed_fp"],
                        "tn": result["observed_tn"], "by_truth": result["outcomes_by_truth"],
                        **result["metrics"]}
    return {"target": len(cases), "paired": len(ids), "unpaired": len(cases) - len(ids),
            "positive": counts["positive"], "negative": counts["negative"],
            "full_cohort": values if complete else None,
            "matched_subset_only": values if ids and not complete else None}


def summarize(cases, classes, pilot, arms, sources):
    by_response, by_app, by_truth = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    outcomes = {name: defaultdict(Counter) for name in ARMS}
    for rid, case in cases.items():
        state = classes[rid]
        by_response[state][case["label"]] += 1
        by_app[case["app"]][state] += 1
        by_truth[case["truth_status"]][state] += 1
        for name in ARMS:
            status = arms[name].get(rid, {}).get("status", "missing")
            outcomes[name][case["label"]][status] += 1
    comparisons = {name: paired(cases, arms, (ARMS[0], name)) for name in ARMS[1:]}
    comparisons["all_three"] = paired(cases, arms, ARMS)
    return {"schema": "ap-eye.issue335.case-v1", "dataset_manifest_sha256": MANIFEST,
            "replay_summary_sha256_lf": PREFLIGHT, "target": len(cases),
            "response_by_label": by_response, "by_app": by_app, "by_truth": by_truth,
            "ambiguity_on_byte_equal_only": ambiguity(cases, classes),
            "pilot": pilot, "result_sha256": sources,
            "request_outcomes": outcomes, "paired_with_ap_eye_final": comparisons}


def write_ledger(path, cases, classes, pilot_ids, arms):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["request_id", "app", "label", "truth_status", "preflight_response",
                         "pilot_source_only", *ARMS, "all_three_paired"])
        for rid, case in cases.items():
            states = [arms[a].get(rid, {}).get("status", "missing") for a in ARMS]
            writer.writerow([rid, case["app"], case["label"], case["truth_status"], classes[rid],
                             int(rid in pilot_ids), *states, int(all(s in READY for s in states))])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--artifacts", type=Path, default=Path(__file__).parent / "artifacts")
    parser.add_argument("--results", type=Path, action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, help="Optional private matching table outside the repository")
    args = parser.parse_args()
    targets = [args.output.resolve()]
    if args.ledger:
        targets.append(args.ledger.resolve())
        require(not any((p / ".git").exists() for p in targets[-1].parents),
                "keep the private ledger outside a checkout")
    require(len(set(targets)) == len(targets), "output paths must differ")
    for path in targets:
        require(not any(d.resolve() in path.parents for d in (args.dataset, args.reports))
                and path not in {p.resolve() for p in args.results}, "cannot overwrite inputs")
    cases, all_ids = development(args.dataset)
    classes = read_replays(cases, args.artifacts, args.reports)
    ids, pilot = inspect_pilot(args.artifacts, classes)
    arms, sources = saved_results(args.results, cases, all_ids)
    result = summarize(cases, classes, pilot, arms, sources)
    if args.ledger:
        write_ledger(args.ledger, cases, classes, ids, arms)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_bytes((json.dumps(result, sort_keys=True, indent=2) + "\n").encode())
    print(json.dumps({"response": result["response_by_label"], "paired":
                      {k: v["paired"] for k, v in result["paired_with_ap_eye_final"].items()}}))


if __name__ == "__main__":
    main()
