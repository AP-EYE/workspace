"""Validate and summarize four private #335 live-replay reports for sharing."""

from __future__ import annotations

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path


APPS = ("crapi", "dvapi", "vuln-bank", "vulnshop")
SCORABLE = frozenset({"confirmed_exposure", "allowed_owner_read", "allowed_public_read",
                      "allowed_owner_public_profile", "allowed_cross_user_public_profile", "blocked"})


def digest(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def expected_cases(dataset: Path):
    with gzip.open(dataset / "development-input.jsonl.gz", "rt", encoding="utf-8") as stream:
        get_ids = {r["request_id"] for line in stream if (r := json.loads(line))["method"] == "GET"}
    with gzip.open(dataset / "development-truth.jsonl.gz", "rt", encoding="utf-8") as stream:
        return {r["request_id"]: (r["app"], r["truth_status"], r.get("response_sha256"))
                for line in stream if (r := json.loads(line))["request_id"] in get_ids
                and r["truth_status"] in SCORABLE}


def summarize(dataset: Path, reports: Path):
    expected = expected_cases(dataset)
    seen = set()
    by_app = {}
    for app in APPS:
        path = reports / f"replay-hash-v3-{app}.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("schema") != "ap-eye.issue335.replay-preflight/1" or report.get("app") != app:
            raise ValueError(f"invalid report: {app}")
        rows = report["cases"]
        ids = [row["request_id"] for row in rows]
        if len(ids) != len(set(ids)) or set(ids) & seen:
            raise ValueError(f"duplicate request ID: {app}")
        seen.update(ids)
        for row in rows:
            source = expected.get(row["request_id"])
            if source is None or source[:2] != (app, row["truth_status"]):
                raise ValueError(f"input/truth mismatch: {app}")
            if (type(row.get("raw_sha256_equal")) is bool) != bool(source[2]):
                raise ValueError(f"source response hash availability mismatch: {app}")
        states = Counter(row["state"] for row in rows)
        paths = Counter(path for row in rows for path in row.get("changed_nonsecret_json_paths", []))
        by_app[app] = {
            "cases": len(rows), "states": dict(sorted(states.items())),
            "status_equal": sum(row.get("status_equal") is True for row in rows),
            "raw_sha256_available": sum(type(row.get("raw_sha256_equal")) is bool for row in rows),
            "raw_sha256_equal": sum(row.get("raw_sha256_equal") is True for row in rows),
            "nonsecret_json_equal": sum(row.get("nonsecret_json_equal") is True for row in rows),
            "changed_nonsecret_json_paths": dict(sorted(paths.items())),
            "observed_at": report.get("observed_at"),
            "private_report_sha256": digest(path),
        }
    if seen != set(expected):
        raise ValueError(f"missing={len(set(expected)-seen)} extra={len(seen-set(expected))}")
    return {
        "schema": "ap-eye.issue335.replay-preflight-summary/2",
        "meaning": "Local source-case replay, not Akto/AP-EYE detection or performance",
        "dataset_manifest_sha256": digest(dataset / "manifest-v3.json"),
        "total_cases": len(expected),
        "total_status_equal": sum(x["status_equal"] for x in by_app.values()),
        "total_raw_sha256_available": sum(x["raw_sha256_available"] for x in by_app.values()),
        "total_raw_sha256_equal": sum(x["raw_sha256_equal"] for x in by_app.values()),
        "total_nonsecret_json_equal": sum(x["nonsecret_json_equal"] for x in by_app.values()),
        "by_app": by_app,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = summarize(args.dataset, args.reports)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("total_cases", "total_status_equal",
                                                     "total_raw_sha256_available", "total_raw_sha256_equal",
                                                     "total_nonsecret_json_equal")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
