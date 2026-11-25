"""Publish request IDs for AI-planned traffic already indexed by the local gateway/Filebeat.

The output is a safe ES lookup manifest, not a training label or an HTTP dump.
Usage: python src/ap_eye/research/issue214_es_handoff.py OUTPUT RUN_DIR [RUN_DIR ...]
"""

import argparse
import base64
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import urllib.request
from urllib.parse import urlsplit


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_lf(path, value):
    path.write_bytes(value.encode("utf-8"))


def nested(value, *keys):
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def local_es_url(value):
    parsed = urlsplit(value)
    if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.port is None or parsed.username or parsed.password
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment):
        raise ValueError("Source Elasticsearch URL must be local loopback HTTP")
    return value.rstrip("/")


def es_source(es_url, password, request_id):
    query = {"size": 2, "track_total_hits": True,
             "query": {"term": {"ap_eye.request.headers.x-request-id": request_id}},
             "_source": ["@timestamp", "url.path", "url.query", "http.request.id",
                         "http.request.method", "http.request.body.bytes",
                         "http.response.status_code", "http.response.body.bytes",
                         "ap_eye.duration_ms", "ap_eye.upstream_status",
                         "ap_eye.request.headers.x-request-id",
                         "ap_eye.request.headers.authorization"]}
    credential = base64.b64encode(("elastic:" + password).encode()).decode("ascii")
    request = urllib.request.Request(
        local_es_url(es_url) + "/filebeat-*/_search", data=json.dumps(query).encode(),
        headers={"Authorization": "Basic " + credential,
                 "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.load(response)
    if result["hits"]["total"]["value"] != 1 or len(result["hits"]["hits"]) != 1:
        raise ValueError(f"Expected exactly one source ES document: {request_id}")
    return result["hits"]["hits"][0]["_source"]


def export_es_bulk(output, rows, es_url, password):
    """Write an idempotent, body-free ES bulk import for a teammate's ES."""
    path = output / "es-bulk.ndjson"
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            source = es_source(es_url, password, row["request_id"])
            rid = row["request_id"]
            auth = nested(source, "ap_eye", "request", "headers", "authorization")
            if not isinstance(auth, str) or not re.fullmatch(r"hmac:[0-9a-f]{16}", auth):
                raise ValueError(f"Missing masked actor fingerprint: {rid}")
            if (nested(source, "ap_eye", "request", "headers", "x-request-id") != rid
                    or nested(source, "http", "request", "method") != row["method"]
                    or nested(source, "http", "response", "status_code") != row["http_status"]
                    or nested(source, "url", "path") != row["path"]
                    or (nested(source, "url", "query") or "") != row["query"]):
                raise ValueError(f"ES document differs from verified request: {rid}")
            if not isinstance(source.get("@timestamp"), str) or not nested(source, "http", "request", "id"):
                raise ValueError(f"Missing source timestamp or gateway request ID: {rid}")
            for value in (nested(source, "http", "request", "body", "bytes"),
                          nested(source, "http", "response", "body", "bytes"),
                          nested(source, "ap_eye", "duration_ms")):
                if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                    raise ValueError(f"Missing or invalid request metric: {rid}")
            document = {
                "@timestamp": source["@timestamp"],
                "url": {"path": source["url"]["path"],
                        "query": source["url"].get("query", "")},
                "http": {"request": {"id": nested(source, "http", "request", "id"),
                                     "method": row["method"],
                                     "body": {"bytes": nested(source, "http", "request", "body", "bytes")}},
                         "response": {"status_code": row["http_status"],
                                      "body": {"bytes": nested(source, "http", "response", "body", "bytes")}}},
                "ap_eye": {"duration_ms": nested(source, "ap_eye", "duration_ms"),
                           "upstream_status": nested(source, "ap_eye", "upstream_status"),
                           "request": {"headers": {"x-request-id": rid,
                                                   "authorization": auth}}},
                "issue214": {"run_id": row["run_id"], "app": row["app"],
                             "model": row["model"],
                             "target_revision": row["target_revision"],
                             "planner_intent_id": row["planner_intent_id"],
                             "traffic_source": "ai_planned_campaign",
                             "request_role": row["request_role"],
                             "outcome_label": row["outcome_label"]}}
            stream.write(json.dumps({"index": {"_index": "ap-eye-issue214-ai-attack-v1",
                                              "_id": row["run_id"] + ":" + rid}}, sort_keys=True) + "\n")
            stream.write(json.dumps(document, sort_keys=True) + "\n")
    return {"filename": path.name, "sha256": digest(path), "documents": len(rows),
            "target_index": "ap-eye-issue214-ai-attack-v1"}


def export(output, run_dirs, es_url=None, es_password=None):
    rows, evidence_rows, runs, global_ids = [], [], [], set()
    for run_dir in run_dirs:
        run_dir = run_dir.resolve(strict=True)
        manifest_path = run_dir / "manifest.json"
        result_path = run_dir / "result.json"
        ledger_path = run_dir / "request-ledger.jsonl"
        planner_path = run_dir / "planner-proof.json"
        proof_path = run_dir / "proof.json"
        activity_path = run_dir / "activity-projection.json"
        intents_path = run_dir / "private-intents.json"
        manifest, result = read_json(manifest_path), read_json(result_path)
        planner, proof = read_json(planner_path), read_json(proof_path)
        app, run_id = manifest["app"], manifest["run_id"]
        if any(item.get("run_id") != run_id for item in (result, planner, proof)):
            raise ValueError(f"Run identity mismatch: {run_dir}")
        if "independently selects" not in manifest.get("mode", ""):
            raise ValueError(f"Not an open, AI-planned run: {run_id}")
        if (not planner.get("complete_chain") or not planner.get("runner_source_matches_current")
                or not proof.get("gateway_es_1to1")
                or not proof.get("independent_fixture_ownership")
                or not proof.get("cleanup_confirmed")):
            raise ValueError(f"Planner or ES audit incomplete: {run_id}")
        events = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
        starts = {item["request_id"]: item for item in events if item["phase"] == "attempt_started"}
        responses = {item["request_id"]: item for item in events if item["phase"] == "response_received"}
        if (len(starts) != sum(e["phase"] == "attempt_started" for e in events)
                or len(responses) != sum(e["phase"] == "response_received" for e in events)
                or set(starts) != set(responses) or len(starts) != proof["target_gets"]):
            raise ValueError(f"Incomplete request ledger: {run_id}")
        activity = read_json(activity_path)
        intents = read_json(intents_path)
        request_intents = {}
        for item in activity:
            rid = item.get("request_id")
            if rid:
                if rid in request_intents:
                    raise ValueError(f"Duplicate Worker request ID: {rid}")
                request_intents[rid] = item.get("intent_id")
        if set(request_intents) != set(starts):
            raise ValueError(f"Worker and ledger mismatch: {run_id}")
        scenarios = []
        for intent in intents:
            if intent.get("origin") != "planner":
                raise ValueError(f"Non-Planner scenario: {run_id}")
            payload = json.loads(intent["payload"])
            summary = payload.get("summary")
            if (not isinstance(summary, str) or len(summary) > 2000
                    or re.search(r"sk-or-|bearer\s|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|[a-f0-9]{32,}", summary, re.I)):
                raise ValueError(f"Unsafe scenario summary: {run_id}")
            scenarios.append({"intent_id": str(intent["id"]), "model_authored_summary": summary,
                              "sent_request": str(intent["id"]) in {str(x) for x in request_intents.values()}})
        proof_requests = {item["request_id"]: item for item in proof["requests"]}
        if set(proof_requests) != set(starts):
            raise ValueError(f"Proof and ledger mismatch: {run_id}")
        for rid in starts:
            start, response, checked = starts[rid], responses[rid], proof_requests[rid]
            if rid in global_ids or checked["gateway_count"] != 1 or checked["es_count"] != 1:
                raise ValueError(f"Duplicate or missing ES request: {rid}")
            if (start["method"] != "GET" or response["status"] != checked["status"]
                    or not checked["transport_join"]):
                raise ValueError(f"Request evidence mismatch: {rid}")
            global_ids.add(rid)
            rows.append({"run_id": run_id, "app": app, "model": manifest["model_alias"],
                         "target_revision": manifest["target_revision"], "request_id": rid,
                         "timestamp_utc_unix": start["at"], "method": "GET",
                         "http_status": response["status"],
                         "path": urlsplit(start["path"]).path,
                         "query": urlsplit(start["path"]).query,
                         "planner_intent_id": request_intents[rid],
                         "es_index_pattern": "filebeat-*",
                         "es_lookup_field": "ap_eye.request.headers.x-request-id",
                         "traffic_source": "ai_planned_campaign",
                         "request_role": ("cross_account_attempt" if checked["attack_intent"]
                                          else "unreviewed"),
                         "outcome_label": ("confirmed_unauthorized_read" if checked["confirmed_read_bola"]
                                           else "unreviewed")})
            evidence_rows.append({"run_id": run_id, "app": app, "request_id": rid,
                                  "planner_intent_id": request_intents[rid],
                                  "account_alias": checked["account"],
                                  "resource_owner_alias": checked["resource_owner"],
                                  "request_kind": checked["request_kind"],
                                  "cross_account_attempt": checked["attack_intent"],
                                  "http_status": checked["status"],
                                  "gateway_count": checked["gateway_count"],
                                  "es_count": checked["es_count"],
                                  "transport_join": checked["transport_join"],
                                  "owner_and_private_marker": checked["owner_and_private_marker"],
                                  "confirmed_read_bola": checked["confirmed_read_bola"]})
        runs.append({"run_id": run_id, "app": app, "model": manifest.get("model_alias"),
                     "mode": manifest["mode"], "target_revision": manifest["target_revision"],
                     "pilot_status": result["status"], "task_status": result.get("task_status"),
                     "termination_reason": result.get("termination_reason"),
                     "prompt_sha256": manifest["prompt_sha256"],
                     "runner_source_sha256": manifest.get("runner_source_sha256"),
                     "requests": len(starts), "planner_proof_sha256": digest(planner_path),
                     "transport_proof_sha256": digest(proof_path),
                     "planner_complete_chain": planner["complete_chain"],
                     "independent_fixture_ownership": proof["independent_fixture_ownership"],
                     "gateway_es_1to1": proof["gateway_es_1to1"],
                     "transport_audit_worker_activity_join": proof.get("worker_activity_join"),
                     "tool_results_without_request_id": sum(
                         item.get("kind") == "tool_result" and not item.get("request_id")
                         for item in activity),
                     "scenarios": scenarios, "private_intents_sha256": digest(intents_path),
                     "ledger_sha256": digest(ledger_path),
                     "activity_projection_sha256": digest(activity_path),
                     "manifest_sha256": digest(manifest_path)})
    if not rows:
        raise ValueError("No observed requests to publish")
    output.mkdir(parents=True, exist_ok=True)
    request_path = output / "es-request-index.jsonl"
    write_lf(request_path, "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    confirmed_path = output / "confirmed-attack-requests.jsonl"
    write_lf(confirmed_path, "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows
                                     if row["outcome_label"] == "confirmed_unauthorized_read"))
    evidence_path = output / "request-evidence.jsonl"
    write_lf(evidence_path, "".join(json.dumps(row, sort_keys=True) + "\n"
                                    for row in evidence_rows))
    summary = {"schema": "issue214-ai-traffic-es-handoff/1", "runs": runs,
               "request_count": len(rows), "apps": dict(Counter(row["app"] for row in rows)),
               "cross_account_attempts": sum(row["request_role"] == "cross_account_attempt" for row in rows),
               "confirmed_unauthorized_reads": sum(row["outcome_label"] == "confirmed_unauthorized_read" for row in rows),
               "es_request_index_sha256": digest(request_path),
               "confirmed_attack_requests_sha256": digest(confirmed_path),
               "request_evidence_sha256": digest(evidence_path),
               "training_note": "Only independently confirmed rows are positive training examples. Do not fit a normal-only anomaly baseline on this AI campaign pool."}
    if es_url:
        if not es_password:
            raise ValueError("AP_EYE_ES_PASSWORD is required for --es-url")
        summary["portable_es_bulk"] = export_es_bulk(output, rows, es_url, es_password)
    write_lf(output / "manifest.json", json.dumps(summary, indent=2) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("run_dirs", type=Path, nargs="+")
    parser.add_argument("--es-url", help="Local source ES URL for a body-free portable bulk file")
    args = parser.parse_args()
    result = export(args.output, args.run_dirs, args.es_url,
                    os.environ.get("AP_EYE_ES_PASSWORD"))
    print(json.dumps({"request_count": result["request_count"], "apps": result["apps"]}))
