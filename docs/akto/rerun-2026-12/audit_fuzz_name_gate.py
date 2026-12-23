"""Measure FUZZ_USER_ID's parameter-name gate on #289 development requests.

This is a static prerequisite check, not an Akto run or a vulnerability verdict.
Only aggregate counts and parameter names are written; raw values stay private.
"""

from __future__ import annotations

from collections import Counter, defaultdict
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl


ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "team_hub/docs/dataset/issue289-development-v1"
RAW = ROOT / ".research-tmp/issue289-bulk-v1/logs"
TEMPLATE = ROOT / "team_hub/docs/akto/issue-38/bola-templates/BOLA by Accessing Existing User Data Through User ID Fuzzing.yaml"
OUTPUT = Path(__file__).resolve().parent / "artifacts/fuzz-name-gate-audit.json"
ADDED_NAMES = ("email", "merchant_id", "paymentId", "creatorId")
NEGATIVE = {"allowed_owner_read", "allowed_public_read", "allowed_owner_public_profile",
            "allowed_cross_user_public_profile", "blocked"}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_gzip(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def body_names(value):
    if isinstance(value, dict):
        return set(value)
    return set()


def main():
    global DATASET, RAW, TEMPLATE, OUTPUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--raw", type=Path, default=RAW,
                        help="directory with crapi/dvapi/vuln-bank/vulnshop access.log")
    parser.add_argument("--template", type=Path, default=TEMPLATE)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    DATASET, RAW, TEMPLATE, OUTPUT = args.dataset, args.raw, args.template, args.output
    text = TEMPLATE.read_text(encoding="utf-8")
    patterns = re.findall(r"^\s+regex: '([^']+)'$", text, flags=re.MULTILINE)
    if len(patterns) != 3:
        raise ValueError("expected three FUZZ_USER_ID parameter-name patterns")
    # The first two select request-body and query names; the third draws sample IDs.
    before = tuple(re.compile(pattern) for pattern in patterns[:2])
    after = tuple(re.compile(pattern + "|" + "|".join("^" + re.escape(x) + "$" for x in ADDED_NAMES))
                  for pattern in patterns[:2])
    truth = {r["request_id"]: r for r in read_gzip(DATASET / "development-truth.jsonl.gz")}
    inputs = {r["request_id"]: r for r in read_gzip(DATASET / "development-input.jsonl.gz")}
    if truth.keys() != inputs.keys():
        raise ValueError("development input/truth IDs differ")
    aggregate = defaultdict(Counter)
    key_counts = defaultdict(Counter)
    seen = set()
    for app in ("crapi", "dvapi", "vuln-bank", "vulnshop"):
        with (RAW / app / "access.log").open(encoding="utf-8") as stream:
            for line in stream:
                event = json.loads(line)
                rid = event["request"]["headers"].get("x-request-id")
                if rid not in inputs:
                    continue
                if rid in seen:
                    raise ValueError("duplicate matching raw request")
                seen.add(rid)
                inp = inputs[rid]
                if inp["app"] != app or inp["method"] != event["method"]:
                    raise ValueError("raw event does not match handoff input")
                label = truth[rid]["truth_status"]
                if event["method"] != "GET" or label not in NEGATIVE | {"confirmed_exposure"}:
                    continue
                category = "positive" if label == "confirmed_exposure" else "negative"
                query_keys = {key for key, _ in parse_qsl(event.get("query") or "", keep_blank_values=True)}
                request_keys = body_names(event["request"]["body"].get("content"))
                matched_before = any(before[0].search(key) for key in request_keys) or any(
                    before[1].search(key) for key in query_keys)
                matched_after = any(after[0].search(key) for key in request_keys) or any(
                    after[1].search(key) for key in query_keys)
                bucket = aggregate[(app, category)]
                bucket["total"] += 1
                bucket["name_gate_before"] += int(matched_before)
                bucket["name_gate_after"] += int(matched_after)
                bucket["newly_name_matched"] += int(matched_after and not matched_before)
                bucket["has_auth_header"] += int(bool(event["request"]["headers"].get("authorization")))
                bucket["http_2xx"] += int(200 <= event["status"] < 300)
                key_counts[(app, category)].update(query_keys | request_keys)
    if seen != inputs.keys():
        raise ValueError(f"raw source missing {len(inputs.keys() - seen)} development IDs")
    out = {
        "schema": "ap-eye.issue335.fuzz-name-gate-audit/1",
        "method": "Static query/body parameter-name match only; Akto auth, response, wordlist, execution and validation not assessed.",
        "dataset_manifest_sha256": sha(DATASET / "manifest-v3.json"),
        "template_sha256": sha(TEMPLATE),
        "proposed_added_names": ADDED_NAMES,
        "development_raw_ids_matched": len(seen),
        "by_app_and_truth": {
            app: {category: {**aggregate[(app, category)], "parameter_names": dict(key_counts[(app, category)])}
                  for category in ("positive", "negative")}
            for app in ("crapi", "dvapi", "vuln-bank", "vulnshop")},
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"raw_ids": len(seen), "positive": {app: out["by_app_and_truth"][app]["positive"]
                      for app in out["by_app_and_truth"]}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
