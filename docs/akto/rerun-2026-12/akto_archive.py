"""Audit the historical #335 Akto pilot using the shared, body-free snapshot."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from pathlib import Path

from case_alignment import MANIFEST, PILOT_FILES, checked_text, development, require
from score import read_jsonl

HERE = Path(__file__).resolve().parent
LOCK = "2f800e398d08c58b3274b62b3ed2375f458df27a39621453bc2ef86c7920cb5a"
BATCH = "a1c60f7c9630ee276784b6fc1898eec397934f0826415868006e747985815658"
STATIC = "0565b0f36188f642d5f2b71016454c309e093beab4c11db0cf6b836c1f192300"
ADD, AUTH, BEFORE, AFTER = ("ADD_USER_ID", "REPLACE_AUTH_TOKEN", "FUZZ_USER_ID",
                            "ISSUE335_FUZZ_OWNER_NAMES")
TEMPLATES = (ADD, AUTH, BEFORE, AFTER)
SKIPS = ("api_selection_filters", "authentication_check", "private_variable_context")
RESPONSES = ("common_200", "common_500", "other_200", "other_500")
NUMERIC = (*RESPONSES, "auth_changed", "response_equal")
HEADER = ("ordinal", "batch", "template", "result", *NUMERIC)
KEYS = ("app", "api_id", "source_label")
LEDGER = ("request_id", *KEYS, "truth_status", "preflight", "with_query", "batch",
          "baseline_source_state", *TEMPLATES, "scope", "alert_policy_review",
          "original_request_verdict", "fuzz_common_attempts",
          *(f"{t}_{k}" for t in TEMPLATES for k in ("http_200", "http_500")))


def read_events(folder, digest):
    data = (folder / "archive-events.csv").read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == digest, "event digest mismatch")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8")))
    require(reader.fieldnames == list(HEADER), "unexpected event fields")
    for row in reader:
        require(set(row) == set(HEADER) and None not in row.values(), "invalid columns")
        for key in ("ordinal", "batch", *NUMERIC):
            row[key] = int(row[key])
        yield row


def describe(row):
    """Classify recorded transport outcomes without deciding BOLA."""
    result = row["result"]
    ok = row["common_200"] + row["other_200"]
    errors = row["common_500"] + row["other_500"]
    require(all(type(row[k]) is int and row[k] >= 0 for k in NUMERIC), "invalid event count")
    require(row["auth_changed"] <= ok + errors and row["response_equal"] <= ok + errors,
            "more flags than responses")
    if result in (*SKIPS, "not_imported"):
        require(not ok and not errors, "unexecuted row has responses")
        return result
    require(result in ("alert", "no_alert") and ok + errors > 0, "missing execution")
    if result == "alert":
        require(ok == 1 and not errors, "alert needs separate response review")
        return "alert"
    if not ok:
        return "only_500"
    return "mixed_200_500" if errors else "only_200"


def join_events(cases, rows, batches):
    # The pilot used one case per app/API in each batch. Index zero was setup.
    lanes = defaultdict(list)
    for i, case in enumerate(cases, 1):
        lanes[case["app"], case["api_id"]].append(i)
    require(all(len(lane) > max(batches) for lane in lanes.values()), "short source sequence")
    expected = {lane[n]: n for lane in lanes.values() for n in batches}
    groups = defaultdict(dict)
    for row in rows:
        i, t = row["ordinal"], row["template"]
        require(expected.get(i) == row["batch"], "wrong source or batch")
        require(t not in groups[i], "duplicate template per source")
        status = describe(row)
        require((t == "none") == (status == "not_imported"), "invalid import status")
        if t not in (BEFORE, AFTER):
            require(not row["common_200"] and not row["common_500"], "not a paired template")
        groups[i][t] = row
    require(groups.keys() == expected.keys(), "missing pilot cases")
    for i, group in groups.items():
        if set(group) == {"none"}:
            require(cases[i - 1]["status"] == 404, "unexpected import omission")
            continue
        require(set(group) == set(TEMPLATES), "missing or unknown template")
        for k in ("common_200", "common_500"):
            require(group[BEFORE][k] == group[AFTER][k], "paired counts disagree")
        # The body-free export can prove status agreement only for uniform pairs per source.
        require(not (group[BEFORE]["common_200"] and group[BEFORE]["common_500"]),
                "individual pair evidence required for mixed common statuses")
    return groups


def source_state(group):
    if not group:
        return "outside_pilot"
    if "none" in group:
        return "not_imported"
    states = [describe(group[k]) for k in (ADD, AUTH, BEFORE)]
    if "alert" in states:
        return "alert"
    if all(s in SKIPS for s in states):
        return "all_skip"
    return "executed_no_alert"


def replay_classes(cases, metadata):
    classes = ["byte_equal"] * len(cases)
    for status, indices in metadata["response"].items():
        require(status in ("content_changed", "partial_only"), "unsupported replay class")
        for i in indices:
            require(1 <= i <= len(cases) and classes[i-1] == "byte_equal", "bad replay index")
            classes[i-1] = status
    require(Counter(classes) == metadata["counts"], "replay totals differ")
    for case, state in zip(cases, classes):
        if state != "content_changed":
            require(bool(case["response_sha256"]) == (state == "byte_equal"), "hash unavailable")
    return classes


def summarize(cases, groups, classes, query_ids):
    by_truth = defaultdict(Counter)
    by_evidence = defaultdict(lambda: defaultdict(Counter))
    by_api = defaultdict(Counter)
    transport = defaultdict(Counter)
    per_template = defaultdict(Counter)
    pairs = Counter()
    alert_truth = Counter()
    for i, (case, replay) in enumerate(zip(cases, classes, strict=True), 1):
        key = (case["app"], case["api_id"], case["label"])
        stats = by_api[key]
        group = groups.get(i, {})
        state = source_state(group)
        by_truth[case["label"]][state] += 1
        if group:
            by_evidence[replay][case["label"]][state] += 1
        stats["requests"] += 1
        stats[state] += 1
        stats[replay] += 1
        has_query = case["request_id"] in query_ids
        stats["with_query"] += int(has_query)
        if state == "alert":
            alert_truth[case["truth_status"]] += 1
        for t in TEMPLATES:
            if t not in group:
                continue
            row = group[t]
            status = describe(row)
            per_template[(*key, t)][status] += 1
            totals = transport[t]
            totals[status] += 1
            totals.update({k: row[k] for k in NUMERIC})
            if status in SKIPS:
                totals["skip"] += 1
            else:
                totals["executed"] += 1
                totals["http_200"] += row["common_200"] + row["other_200"]
                totals["http_500"] += row["common_500"] + row["other_500"]
                totals["attempts"] += sum(row[k] for k in RESPONSES)
                totals["sources_with_200"] += int(status != "only_500")
        if BEFORE in group:
            pairs[describe(group[BEFORE]) + " -> " + describe(group[AFTER])] += 1
    for counts in transport.values():
        for key in ("alert", "executed", "skip", "only_200", "only_500", "mixed_200_500", *SKIPS):
            counts.setdefault(key, 0)
        counts["executed_no_alert"] = counts["executed"] - counts["alert"]
    report = {"schema": "ap-eye.issue335.archive-audit/1", "dataset_manifest_sha256": MANIFEST,
              "source_requests": len(cases), "pilot": len(groups), "source_association": by_truth,
              "alert_source_truth": alert_truth, "by_template": transport, "fuzz_pairs": pairs,
              "pilot_by_preflight": by_evidence,
              "pilot_linkage": {
                  "direct_template_rows": sum(c["executed"] for c in transport.values()),
                  "single_sample_skip_rows": sum(c["skip"] for c in transport.values()),
                  "attempts": sum(c["attempts"] for c in transport.values()),
                  "not_imported_sources": sum("none" in g for g in groups.values()),
              },
              "unit": "source association only", "original_request_metrics": None}
    return report, by_api, per_template


def make_ledger(cases, groups, classes, query_ids, reviews):
    """Record missing measurements as blank. A recorded Skip emitted zero requests."""
    for i, (case, preflight) in enumerate(zip(cases, classes, strict=True), 1):
        group = groups.get(i, {})
        batch = next(iter(group.values()))["batch"] if group else ""
        scope = "outside_batches" if not group else ("setup" if batch == 0 else "pilot")
        state = source_state(group)
        flags = [describe(group[t]) if t in group else state for t in TEMPLATES]
        review = reviews.get(i, "")
        if state == "alert":
            if scope == "setup":
                review = "setup_not_reviewed"
            require(review, "missing policy review")
        common = ""
        counts = []
        if BEFORE in group:
            common = group[BEFORE]["common_200"] + group[BEFORE]["common_500"]
        for t in TEMPLATES:
            if t in group:
                counts.extend(group[t]["common_" + status] + group[t]["other_" + status]
                              for status in ("200", "500"))
            else:
                counts.extend(("", ""))
        yield [case["request_id"], case["app"], case["api_id"], case["label"],
               case["truth_status"], preflight, int(case["request_id"] in query_ids),
               batch, state, *flags, scope, review, "unavailable", common, *counts]


def write_csv(path, header, rows):
    with path.open("w", encoding="utf8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def matrix(path, keys, values, columns):
    write_csv(path, [*keys, *columns],
              ([*key, *(counts[k] for k in columns)] for key, counts in sorted(values.items())))


def verify_templates(metadata, previous, cases):
    static = checked_text(HERE / "artifacts/fuzz-name-gate-audit.json", STATIC)
    require(static["dataset_manifest_sha256"] == MANIFEST, "different static audit dataset")
    require(set(metadata["loaded_yaml"]) == set(metadata["source_yaml"]) == set(TEMPLATES),
            "wrong template set")
    for name, record in metadata["source_yaml"].items():
        data = (HERE.parent / record["source"]).read_bytes().replace(b"\r\n", b"\n")
        digest = hashlib.sha256(data).hexdigest()
        require(digest == record["source_sha256_lf"] and record["same_parsed_content_as_loaded"],
                "changed template source")
        if name == BEFORE:
            require(hashlib.sha256(data.replace(b"\n", b"\r\n")).hexdigest()
                    == static["template_sha256"], "different static template")
        if name == AFTER:
            require(digest == previous["variant_source_yaml_sha256"], "variant source mismatch")
    require(metadata["loaded_yaml"][BEFORE] == previous["stock_fuzz_yaml_sha256"]
            and metadata["loaded_yaml"][AFTER] == previous["variant_loaded_yaml_sha256"],
            "different loaded versions")
    totals = Counter((case["app"], case["label"]) for case in cases)
    gate = defaultdict(Counter)
    for app, labels in static["by_app_and_truth"].items():
        for truth, row in labels.items():
            require(totals.pop((app, truth)) == row["total"], "different static counts")
            gate[truth].update({k: row[k] for k in ("total", "name_gate_before", "name_gate_after",
                                                   "newly_name_matched")})
    require(not totals, "incomplete static coverage")
    return gate


def alert_audit(cases, groups, classes, policy):
    """The body-free archive cannot establish the probe's authenticated subject."""
    source_truth = Counter()
    reviews = {}
    owner_only = public = 0
    for i, group in groups.items():
        if source_state(group) != "alert":
            continue
        source = cases[i - 1]
        alerts = [r for r in group.values() if r["result"] == "alert"]
        require(len(alerts) == 1 and alerts[0]["template"] == AUTH, "unexpected alert")
        row = alerts[0]
        require(row["auth_changed"] == row["response_equal"] == 1 and source["status"] == 200,
                "missing alert evidence")
        truth = source["truth_status"]
        source_truth[truth] += 1
        app, api = source["app"], source["api_id"]
        restricted = policy[app]["owners"][api]["owner_only"]
        if restricted is True:
            require(classes[i - 1] == "byte_equal"
                    and truth in ("allowed_owner_read", "confirmed_exposure"), "owner evidence")
            owner_only += 1
            reviews[i] = "owner_only_needs_private_identity_evidence"
        else:
            require(restricted is False and (app, api) == ("dvapi", "GET /api/user/{username}")
                    and truth in ("allowed_owner_public_profile", "allowed_cross_user_public_profile"),
                    "unverified public policy")
            public += 1
            reviews[i] = "false_alert_public_profile"
    n = owner_only + public
    return {
        "schema": "ap-eye.issue335.probe-alert-audit/3",
        "scope": "body-free archive of REPLACE_AUTH_TOKEN alerts in seven nonrandom local Akto batches",
        "alerts_reviewed": n,
        "owner_only_identity_not_in_archive": owner_only,
        "false_alert_public_profile": public,
        "precision_from_archive": None,
        "private_identity_evidence": "artifacts/probe-role-evidence.json",
        "original_request_truth_of_alerts": dict(source_truth),
        "recall": None,
        "paired_ap_eye_performance": None,
    }, reviews


def verify_rollup(report, previous, alerts):
    require(previous["dataset_manifest_sha256"] == MANIFEST
            and report["pilot"] == previous["source_requests"], "unexpected pilot")
    require(report["alert_source_truth"] == alerts["original_request_truth_of_alerts"],
            "different alert sources")
    require(previous["public_profile_auth_alerts"] == alerts["false_alert_public_profile"]
            and previous["auth_probe_alerts"] == dict.fromkeys(("auth_changed", "response_equal"),
                                                               alerts["alerts_reviewed"]),
            "different historical alerts")
    for label, counts in report["source_association"].items():
        require(sum(counts.values()) - counts["outside_pilot"] == previous["source_truth"][label]
                and counts["alert"] == previous["baseline_alerts_by_source_truth"][label],
                "source truth counts differ")
    for t, counts in report["by_template"].items():
        name = ("variant/" if t == AFTER else "baseline/") + t
        old = previous["template_case_status"][name]
        tests = previous["template_test_status"][name]
        require(counts["executed"] + counts["skip"] == previous["imported_requests"],
                "different import count")
        require((counts["alert"], counts["executed"] - counts["alert"], counts["skip"]) ==
                tuple(old.get(k, 0) for k in ("detected", "not_detected", "skip")),
                "previous per-template totals differ")
        require(counts["attempts"] == tests.get("detected", 0) + tests.get("not_detected", 0)
                and all(counts[s] == tests.get("skip:" + s, 0) for s in SKIPS),
                "attempt or skip reason totals differ")


def audit(dataset):
    cases = list(development(dataset)[0].values())
    metadata = checked_text(HERE / "artifacts/archive-sources.json", LOCK)
    require(metadata["manifest"] == MANIFEST, "foreign dataset")
    classes = replay_classes(cases, metadata)
    rows = read_events(HERE / "artifacts", metadata["events_sha256_lf"])
    all_groups = join_events(cases, rows, range(8))
    setup = {i: g for i, g in all_groups.items() if next(iter(g.values()))["batch"] == 0}
    groups = {i: g for i, g in all_groups.items() if i not in setup}
    inputs = read_jsonl(dataset / "development-input.jsonl.gz")
    query_ids = {v["request_id"] for v in inputs if v["query_keys"]}
    report, coverage, matrix_rows = summarize(cases, groups, classes, query_ids)
    setup_report, _, _ = summarize(cases, setup, classes, query_ids)
    report["setup_only"] = {k: setup_report[k] for k in ("pilot", "by_template", "fuzz_pairs",
                                                         "pilot_linkage", "pilot_by_preflight")}
    report["setup_only"]["source_states"] = dict(Counter(source_state(g) for g in setup.values()))
    report["distinct_batch_sources"] = len(all_groups)
    report["outside_all_batches"] = len(cases) - len(all_groups)
    early = checked_text(HERE / "artifacts/stock-three-pilot.json", PILOT_FILES["stock-three-pilot.json"])
    old_ids = set(early["case_ids"])
    report["early_pilot_overlap"] = {
        scope: sum(cases[i-1]["request_id"] in old_ids for i in subset)
        for scope, subset in (("setup", setup), ("pilot", groups))}
    require(sum(report["early_pilot_overlap"].values()) == len(old_ids) == 2, "pilot overlap changed")
    old = checked_text(HERE / "akto-batch-summary.json", BATCH)
    report["akto_version"] = old["akto_version"]
    report["static_name_match_only"] = verify_templates(metadata, old, cases)
    policy = json.loads((dataset / "policy-observation-config.json").read_bytes())
    alerts, reviews = alert_audit(cases, groups, classes, policy)
    verify_rollup(report, old, alerts)
    ledger = list(make_ledger(cases, all_groups, classes, query_ids, reviews))
    return report, coverage, matrix_rows, ledger, alerts


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dataset", type=Path, default=HERE / "../../dataset/issue289-development-v1")
    p.add_argument("--output", type=Path, required=True, help="Output root with artifacts/ subfolder")
    p.add_argument("--ledger", type=Path, help="Optional full ledger outside the checkout")
    args = p.parse_args()
    root = args.output.resolve()
    out = root / "artifacts"
    require(not root.is_relative_to(args.dataset.resolve()), "do not write to the dataset")
    if args.ledger:
        require(not args.ledger.resolve().is_relative_to(HERE.parents[2])
                and not args.ledger.resolve().is_relative_to(args.dataset.resolve()),
                "keep ledger outside checkout and dataset")
    report, coverage, results, ledger, alerts = audit(args.dataset)
    out.mkdir(parents=True, exist_ok=True)
    (root / "akto-probe-alert-audit.json").write_text(
        json.dumps(alerts, indent=2, sort_keys=True) + "\n", encoding="utf8", newline="\n")
    (out / "archive-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                                             encoding="utf8", newline="\n")
    matrix(out / "archive-coverage.csv", KEYS, coverage,
           ["requests", "byte_equal", "partial_only", "content_changed", "with_query",
            "outside_pilot", "not_imported", "all_skip", "executed_no_alert", "alert"])
    matrix(out / "archive-matrix.csv", (*KEYS, "template"), results,
           ["alert", "only_200", "mixed_200_500", "only_500", *SKIPS])
    if args.ledger:
        args.ledger.parent.mkdir(parents=True, exist_ok=True)
        write_csv(args.ledger, LEDGER, ledger)
    print(json.dumps(report["source_association"], sort_keys=True))


if __name__ == "__main__":
    main()
