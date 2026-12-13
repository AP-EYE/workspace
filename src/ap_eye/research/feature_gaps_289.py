"""#318: run the feature code on the #289 development-v1 inputs and count what is missing, and why.

Reads only the ``*-input`` files (never ``*-truth`` or the sealed evaluation candidates). The shared rows are
already pseudonymized, so this does not replay raw gateway events: each row is mapped to the safe row that
``screening.features.collector_events`` would have produced, as far as the row allows:

* ``api_id``: the dataset folds every API without an ownership rule into ``OTHER_CONFIG_UNMAPPED``. Those rows
  are kept apart per method and ``path_key`` (their paths have no object variable in this data: 5-6 per app).
* ``record_id``: the pseudonymized path when the API template has a path variable, else the value of the owner
  rule's query key (features.request_object_id, #318). ``--before-318`` leaves query IDs out, as before.
* ``record_sequential``/``owner_is_other`` and the request sizes come from the row's precomputed ``features``
  (numeric object IDs cannot be recomputed from pseudonyms).
* ``owners``: the value pseudonyms at the ownership rule's pointer or query key (only equality is needed).
* IP and User-Agent are not in the shared data: those features are missing for a data reason, not a code one.

Windows are 300 s, aligned to the epoch, per split, API and actor (anonymous rows are reported separately, as
in collector_events). The output is counts only.

    python -m ap_eye.research.feature_gaps_289 [--data DIR] [--out FILE] [--before-318]
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ap_eye.analyzers.behavior_rules import aggregate_window
from ap_eye.analyzers.ml_request_adapter import REQUEST_FEATURES
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES, window_to_vector
from ap_eye.screening import features as common

SPLITS = ("train", "calibration", "development")
UNMAPPED = "OTHER_CONFIG_UNMAPPED"
SECONDS = 300
DEFAULT_DATA = Path(__file__).resolve().parents[3] / "docs" / "dataset" / "issue289-development-v1"


def load(data: Path, split: str) -> list[dict]:
    with gzip.open(data / f"{split}-input.jsonl.gz", "rt", encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def api_key(row: dict) -> str:
    if row["api_id"] == UNMAPPED:
        return f"{row['method']} {UNMAPPED}:{row['path_key'][:8]}"
    return row["api_id"]


def owners_of(row: dict, rule: dict | None) -> list[str]:
    """Value pseudonyms of the owner, as ownership.response_owners would find them (2xx only)."""
    if rule is None or not 200 <= row["status"] <= 299:
        return []
    if rule.get("query"):
        values = row["query_keys"].get(rule["query"]) or []
        return list(values) if len(values) == 1 else []
    pattern = re.compile("^" + re.sub(r"/\d+(?=/|$)", "/[0-9]+", re.escape(rule["owner"])) + "$")
    return [leaf["value_key"] for leaf in row["response_evidence"]["leaves"]
            if pattern.match(leaf["field"]) and leaf["kind"] in ("int", "str")]


def record_id(row: dict, api: str, rule: dict | None, query_ids: bool) -> str | None:
    """features.request_object_id on a shared row: the path variable, else the owner rule's query key (#318)."""
    if re.search(r"\{[^{}]+\}", api):
        return row["path_key"]
    values = row["query_keys"].get(rule["query"]) or [] if query_ids and rule and rule.get("query") else []
    return values[0] if len(values) == 1 else None


def safe_row(row: dict, rule: dict | None, query_ids: bool = True) -> dict:
    feats = row["features"]
    api = api_key(row)
    owners = owners_of(row, rule)
    return {"timestamp": row["time"], "api_id": api, "actor": row["actor_key"] or None,
            "record_id": record_id(row, api, rule, query_ids),
            "ip": "", "ip_kind": "unknown", "ip_reputation": {}, "ua": "", "ua_kind": "unknown",
            "status": row["status"],
            "response_object_count": None if feats["response_object_count"] == -1 else feats["response_object_count"],
            "response_body_bytes": None if feats["response_bytes"] == -1 else feats["response_bytes"],
            "request_body_bytes": None if feats["request_bytes"] == -1 else feats["request_bytes"],
            "duration_ms": None if feats["duration_ms"] == -1 else feats["duration_ms"],
            "record_sequential": feats["record_sequential"],
            "owners": owners, "owner_status": "ok" if owners else "not_configured" if rule is None else "no_owner",
            "owner_is_other": feats["owner_is_other"]}


def bucket(timestamp: str) -> datetime:
    epoch = int(common.stamp(timestamp).timestamp())
    return datetime.fromtimestamp(epoch - epoch % SECONDS, tz=timezone.utc)


def measure(data: Path, *, query_ids: bool = True) -> dict:
    config = json.loads((data / "policy-observation-config.json").read_text(encoding="utf-8"))
    result: dict = {"common_window": {}, "ml_window": {}, "ml_request": {}, "rows": {}}
    for split in SPLITS:
        rows = load(data, split)
        groups: dict = defaultdict(list)
        anonymous = Counter()
        for row in rows:
            rule = (config.get(row["app"], {}).get("owners") or {}).get(row["api_id"])
            safe = safe_row(row, rule, query_ids)
            if safe["actor"] is None:
                anonymous[row["app"]] += 1
                continue
            groups[(row["app"], safe["api_id"], safe["actor"])].append(safe)
        result["rows"][split] = {"requests": len(rows), "anonymous": dict(anonymous)}

        cw = {"windows": 0, "missing": Counter(), "reasons": Counter(), "by_api": defaultdict(Counter)}
        mw = {"windows": 0, "scorable": 0, "none": Counter(), "zero_distinct_without_ids": 0,
              "partial_ids": 0, "by_api": defaultdict(Counter)}
        for (app, api, actor), events in groups.items():
            starts = sorted({bucket(e["timestamp"]) for e in events})
            begin, finish = starts[0].isoformat(), (starts[-1].timestamp() + SECONDS)
            finish = datetime.fromtimestamp(finish, tz=timezone.utc).isoformat()
            for start in starts:
                window = common.window(events, api_id=api, actor=actor, start=start.isoformat(), seconds=SECONDS,
                                       coverage_start=begin, coverage_end=finish)
                cw["windows"] += 1
                for name, value in window["values"].items():
                    if value == common.MISSING:
                        cw["missing"][name] += 1
                        cw["reasons"][(name, window["missing"][name])] += 1
                        cw["by_api"][f"{app} {api}"][name] += 1
                cw["by_api"][f"{app} {api}"]["windows"] += 1

                aggregate = aggregate_window(events, api, actor, start.isoformat(), SECONDS)
                mw["windows"] += 1
                vector = window_to_vector(aggregate)
                mw["scorable"] += vector is not None
                for name in WINDOW_FEATURES:
                    if aggregate[name] is None:
                        mw["none"][name] += 1
                        mw["by_api"][f"{app} {api}"][name] += 1
                if aggregate["requests"] and aggregate["identified_requests"] == 0:
                    mw["zero_distinct_without_ids"] += 1
                    mw["by_api"][f"{app} {api}"]["distinct_ratio_0_without_ids"] += 1
                elif 0 < aggregate["identified_requests"] < aggregate["requests"]:
                    mw["partial_ids"] += 1
                mw["by_api"][f"{app} {api}"]["windows"] += 1
        result["common_window"][split] = cw
        result["ml_window"][split] = mw

        mr = {"missing": Counter(), "reasons": Counter(), "by_api": defaultdict(Counter), "checks": Counter()}
        for row in rows:
            feats = row["features"]
            for name in REQUEST_FEATURES:
                if feats[name] == -1:
                    mr["missing"][name] += 1
                    mr["by_api"][f"{row['app']} {api_key(row)}"][name] += 1
            for name, reason in row["missing_reasons"].items():
                mr["reasons"][(name, reason)] += 1
            if feats["status_class"] != row["status"] // 100:
                mr["checks"]["status_class_mismatch"] += 1
            if not 200 <= row["status"] <= 299 and feats["response_object_count"] not in (-1, 0):
                mr["checks"]["objects_on_non_2xx"] += 1
            if feats["owner_is_other"] in (0, 1) and not 200 <= row["status"] <= 299:
                mr["checks"]["owner_on_non_2xx"] += 1
        mr["by_api"] = {key: dict(value) for key, value in mr["by_api"].items()}
        result["ml_request"][split] = mr
    return result


def jsonable(value):
    if isinstance(value, dict):
        return {(" | ".join(k) if isinstance(k, tuple) else k): jsonable(v) for k, v in value.items()}
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--before-318", action="store_true",
                        help="no query object IDs, as the feature code was before #318")
    args = parser.parse_args()
    result = jsonable(measure(args.data, query_ids=not args.before_318))
    text = json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
