"""Check consistency of the sanitized crAPI ARTEX pilot evidence.

This checks the published projections. Confirm raw-log counts and seed-token
bindings against the private local sources before reusing this data in a new run.
"""

from __future__ import annotations

import json
import pathlib
import re
from datetime import datetime


ROOT = pathlib.Path(__file__).resolve().parent


def load(name: str):
    return json.loads((ROOT / name).read_text(encoding="utf-8-sig"))


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def main() -> None:
    scenario = load("scenario.json")
    before = load("pre-run-manifest.json")
    preview = load("preview.json")
    started = load("run-start.json")
    events = load("request-events.json")
    request_rows = load("request-ids.json")
    gateway = load("gateway-receipts.json")
    es = load("es-receipts.json")
    actors = load("actor-proof.json")
    match = load("gateway-es-proof.json")
    result = load("result.json")
    run_id = started["run_id"]
    object_id = scenario["object"]["id"]
    owner = scenario["object"]["policy"]["owner"]
    path = f"/identity/api/v2/vehicle/{object_id}/location"
    assert before["source_revision"] == scenario["source_revision"]
    assert before["object_id"] == object_id and before["owner_account"] == "B"
    assert before["policy"] == "private; only B may read"
    assert preview["target"] == started["gateway"] == scenario["target"]
    assert preview["requests"] == preview["max_requests"] == started["max_requests"] == 2
    assert instant(before["created_at"]) <= instant(preview["preflight_at"]) <= instant(started["started_at"])
    assert result["run_id"] == actors["run_id"] == match["run_id"] == run_id
    assert result["status"] == "completed" and result["termination_confirmed"] is True
    assert len(request_rows) == len(gateway) == len(es) == len(actors["requests"]) == len(match["requests"]) == 2
    assert len(events) == 4
    ids = [row["correlation_id"] for row in request_rows]
    assert len(set(ids)) == 2 and all(re.fullmatch(r"[0-9a-f]{32}", rid) for rid in ids)
    by_gateway = {row["correlation_id"]: row for row in gateway}
    by_es = {row["correlation_id"]: row for row in es}
    by_actor = {row["correlation_id"]: row for row in actors["requests"]}
    by_match = {row["correlation_id"]: row for row in match["requests"]}
    assert set(ids) == set(by_gateway) == set(by_es) == set(by_actor) == set(by_match)
    assert actors["fingerprints_distinct"] and actors["all_actor_bindings_verified"]
    assert match["all_one_to_one_verified"]
    fingerprints = set()
    for request in request_rows:
        rid, account = request["correlation_id"], request["account"]
        assert request["role"] == scenario["accounts"][account]["role"]
        assert request["expected_access"] == scenario["accounts"][account]["expected_access"]
        phases = [event for event in events if event["correlation_id"] == rid]
        assert len(phases) == 2 and {event["phase"] for event in phases} == {"attempt_started", "response_received"}
        assert all(event["run_id"] == run_id and event["account"] == account and event["object_id"] == object_id for event in phases)
        assert instant(started["started_at"]) <= min(instant(event["at"]) for event in phases)
        raw, document, actor, joined = by_gateway[rid], by_es[rid], by_actor[rid], by_match[rid]
        assert raw["source_line_sha256"] and document["document_id"] and document["index"]
        for field in ("nginx_request_id", "method", "path", "status", "authorization_fingerprint",
                      "response_logged", "response_car_id", "response_full_name"):
            assert raw[field] == document[field], (rid, field)
        assert raw["method"] == "GET" and raw["path"] == path and raw["status"] == 200
        assert raw["response_logged"] == "full" and raw["response_car_id"] == object_id
        assert raw["response_full_name"] == owner
        assert raw["authorization_fingerprint"].startswith("hmac:")
        assert abs((instant(raw["time"]) - instant(document["timestamp"])).total_seconds()) < 1
        assert actor["account_alias"] == account
        assert actor["gateway_fingerprint_matches_seed"] and actor["es_fingerprint_matches_seed"]
        assert actor["gateway_and_es_fingerprint_match"] and joined["one_to_one_verified"]
        assert joined["gateway_count"] == joined["es_count"] == 1
        fingerprints.add(raw["authorization_fingerprint"])
    assert len(fingerprints) == 2
    print(json.dumps({"run_id": run_id, "request_count": 2, "public_consistency": "passed"}))


if __name__ == "__main__":
    main()
