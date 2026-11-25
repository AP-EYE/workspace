"""Export the verified local #214 Worker runs without raw HTTP or credentials.

Usage: python src/ap_eye/research/issue214_export.py <AP-EYE-root> <output-dir>
"""

import hashlib
import json
from pathlib import Path
import sys


RUNS = {
    "crapi": ("crapi", "crapi-af27106628e0cedad2a7928e"),
    "dvapi": ("dvapi", "dvapi-0fd8cd10c313e2a63fed08e7"),
    "vuln-bank": ("vuln-bank", "vuln-bank-b71977ba5f6876c13a979987"),
    "vulnshop": ("vulnshop", "vulnshop-e8a6325862f083dbc033d631"),
}
API = {
    "crapi": "GET /identity/api/v2/vehicle/{carId}/location",
    "dvapi": "GET /api/getNote?username={username}",
    "vuln-bank": "GET /api/v1/payments/merchant_id/{id}",
    "vulnshop": "GET /api/users/{id}",
}
INVENTORY_API = {
    "crapi": "GET /identity/api/v2/vehicle/vehicles",
    "dvapi": "GET /api/profile",
    "vuln-bank": "GET /api/v1/payments",
    "vulnshop": "GET /api/users",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def export(root, output):
    groups = (root / "outputs/issue214-artex-agent-directed-20261122",
              root / "outputs/issue214-artex-agent-campaign-20261122/runs")
    rows, runs, seen = [], [], set()
    for app in RUNS:
        for folder in (groups[0] / RUNS[app][0], groups[1] / RUNS[app][1]):
            proof_path, ledger_path, manifest_path = (folder / name for name in
                ("proof.json", "request-ledger.jsonl", "manifest.json"))
            proof, manifest = read_json(proof_path), read_json(manifest_path)
            if proof["app"] != app or manifest["app"] != app or proof["run_id"] != manifest["run_id"]:
                raise ValueError(f"Run identity mismatch: {folder}")
            if not all(proof.get(key) is True for key in
                       ("gateway_es_1to1", "independent_fixture_ownership", "worker_activity_join", "ledger_pairs_unique", "cleanup_confirmed")):
                raise ValueError(f"Incomplete proof: {folder}")
            events = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
            starts = {e["request_id"]: e for e in events if e["phase"] == "attempt_started"}
            received = {e["request_id"]: e for e in events if e["phase"] == "response_received"}
            if (len(starts) != sum(e["phase"] == "attempt_started" for e in events)
                    or len(received) != sum(e["phase"] == "response_received" for e in events)
                    or len(starts) != len(received) or len(starts) != proof["target_gets"]
                    or set(starts) != set(received)):
                raise ValueError(f"Ledger count mismatch: {folder}")
            if len(proof["requests"]) != proof["target_gets"]:
                raise ValueError(f"Proof count mismatch: {folder}")
            for request in proof["requests"]:
                rid = request["request_id"]
                if (rid in seen or rid not in starts or request["status"] != received[rid]["status"]
                        or request["account"] != starts[rid]["account"]
                        or request["resource_owner"] != starts[rid]["resource_owner"]
                        or request["request_kind"] != starts[rid]["request_kind"]):
                    raise ValueError(f"Duplicate or mismatched request: {rid}")
                if request["gateway_count"] != 1 or request["es_count"] != 1 or not request["transport_join"]:
                    raise ValueError(f"Missing observation: {rid}")
                seen.add(rid)
                attack = request["attack_intent"]
                confirmed = request["confirmed_read_bola"]
                denied = attack and request["status"] in (401, 403, 404)
                behavior = ("bola_confirmed" if confirmed else "bola_attempt_denied" if denied
                            else "bola_attempt_unresolved" if attack else
                            "normal_read" if request["request_kind"] == "object" else "inventory")
                expected_path = INVENTORY_API[app][4:] if request["request_kind"] == "inventory" else None
                if expected_path is not None and starts[rid]["path"] != expected_path:
                    raise ValueError(f"Unexpected inventory path: {rid}")
                rows.append({"app": app, "run_id": proof["run_id"], "request_id": rid,
                    "timestamp_utc_unix": starts[rid]["at"],
                    "api_id": INVENTORY_API[app] if expected_path is not None else API[app],
                    "actor_alias": request["account"], "owner_alias": request["resource_owner"],
                    "request_kind": request["request_kind"], "http_status": request["status"],
                    "attack_intent": attack, "response_private_marker_matched": request["owner_and_private_marker"],
                    "behavior_type": behavior, "confirmed_read_bola": confirmed,
                    "gateway_count": 1, "es_count": 1})
            runs.append({"app": app, "run_id": proof["run_id"],
                         "model": manifest.get("model_alias", "local model alias not recorded in manifest"),
                         "mode": manifest["mode"], "requests": proof["target_gets"],
                         "confirmed_read_bola": proof["confirmed_read_bola"],
                         "proof_sha256": sha256(proof_path), "ledger_sha256": sha256(ledger_path),
                         "manifest_sha256": sha256(manifest_path)})
    output.mkdir(parents=True, exist_ok=True)
    requests = output / "ground-truth-requests.jsonl"
    requests.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    summary = {"schema": "issue214-public-request-truth/1", "runs": runs,
               "request_count": len(rows), "confirmed_read_bola_count": sum(row["confirmed_read_bola"] for row in rows),
               "requests_sha256": sha256(requests),
               "source_scope": "eight verified goal-directed Worker runs; not Planner-created intents"}
    (output / "manifest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    result = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(json.dumps({"request_count": result["request_count"],
                      "confirmed_read_bola_count": result["confirmed_read_bola_count"]}))
