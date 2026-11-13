"""Versioned product artifacts; never overwrite the pinned run-1 or product-v2 results."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from ap_eye.evidence import EVIDENCE_VERSION, read_evidence
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.scanner.scopeweaver import unwrap_result
from ap_eye.tests.test_evidence_v2 import synthetic_scan, requirements, v2_config
from ap_eye.tests.test_evidence_v3 import extended_scan, requirements_v3, responses, v3_config
from ap_eye.targets import parse_config
from .model import guarded, load_cases, projected

ROOT = Path(__file__).resolve().parents[2]
DESIGN = "79863835648d9da5d8635026d8f2949f3fd4bc63"
DEVELOP = "3b169e76c1be4eb0068f4a5917097c26360466c1"


def run() -> dict:
    baseline = synthetic_scan()
    request = requirements(baseline)
    scenarios = []

    def add(name, scan, expected, *, wanted=None):
        wanted = requirements(scan) if wanted is None else wanted
        restored = json.loads(json.dumps(scan))
        before = deepcopy(restored)
        result = assess_reuse(restored, **wanted)
        scenarios.append({"id": name, "expected_compatible": expected, "result": result,
                          "passed": result["compatible"] is expected and restored == before})

    add("exact_historical", baseline, True)
    changed_policy = deepcopy(baseline)
    changed_policy["findings"][0]["access_policy"]["allowed_readers"].append("7")
    add("policy_only_change", changed_policy, True)
    for value, kind in ((False, "boolean"), (True, "boolean"), (None, "null"), (1, "integer"), (1.0, "number")):
        scan = synthetic_scan(visibility=value)
        wanted = requirements(scan)
        wanted["required_types"]["visibility"] = [kind]
        add("typed_" + kind + "_" + str(value), scan, True, wanted=wanted)
        add("wrong_type_" + kind + "_" + str(value), scan, False)
    for status in (403, 404, 401, 500):
        add("reader_status_" + str(status), synthetic_scan(reader_status=status), status in (403, 404))
    for field in ("items", "id", "owner", "visibility"):
        wanted = deepcopy(request)
        wanted["expected_context"]["apis"][0]["mapping"][field] = "/new"
        add("mapping_" + field, baseline, False, wanted=wanted)
    for field, value in (("principal", "99"), ("role", "admin")):
        wanted = deepcopy(request)
        wanted["expected_context"]["accounts"][1][field]["value"] = value
        add("changed_" + field, baseline, False, wanted=wanted)
    for field, value in (("api_id", "GET /notes"), ("query", [["view", None]])):
        wanted = deepcopy(request)
        wanted["expected_context"]["apis"][0][field] = value
        add("changed_" + field, baseline, False, wanted=wanted)
    add("verified_identity_required", baseline, False, wanted={**request, "require_verified_identity": True})
    add("current_state_requested", baseline, False, wanted={**request, "temporal_scope": "current"})
    add("object_type_changed", baseline, False, wanted={**request, "object_id": "9"})
    add("object_sharing_not_collected", baseline, False, wanted={**request, "required_types": {
        **request["required_types"], "shared_with": ["array"]}})
    for field in ("evidence_version", "extractor_version", "runtime_version", "approval", "started_at", "run_id"):
        scan = deepcopy(baseline)
        del scan["execution"][field]
        add("missing_" + field, scan, False)
    old = deepcopy(baseline)
    old["execution"] = {"evidence_version": 1, "scanner": "get_adapter", "adapter_version": "1", "llm_used": True}
    old_row = {"account": "writer", "status": 200, "record_id": 9, "owner": "42", "error": None}
    old["findings"][0]["evidence"] = [old_row, {**old_row, "account": "reader"}]
    add("legacy_worker_v1", old, False)
    legacy_display = read_evidence(old_row, evidence_version=1)
    decoder = lambda row: unwrap_result({"output": json.dumps({"status": 200, "body": json.dumps({"evidence": row})})},
                                        expected_account="writer")
    consumer = {"v1_accepted": decoder(old_row)["transport_error"] is None,
                "current_rejected_by_v1_decoder": decoder(baseline["findings"][0]["evidence"][0])["transport_error"] == "adapter_invalid_response",
                "legacy_display_visibility_state": legacy_display["extraction"]["visibility"]}
    _, cases = load_cases()
    replay = []
    for case in cases:
        before = deepcopy(case)
        result = guarded(case)
        replay.append({"id": case["spec"]["id"], "old_guarded_prototype": result,
                       "latest_typed_projection": projected(case, typed_values=True),
                       "passed": result["verdict"] == case["spec"]["expected"]
                       and result["action"] == case["spec"]["action"] and before == case})
    parser = []
    for name, change, accepted in (
        ("visibility_mapping", lambda d: None, True),
        ("unknown_policy_exception", lambda d: d["apis"][0]["objects"][0]["policy"].update(admin_exception="unknown"), False),
        ("config_v2", lambda d: d.update(version=2), False),
    ):
        data = v2_config()
        change(data)
        try:
            parse_config(data)
            actual = True
        except ValueError:
            actual = False
        parser.append({"id": name, "accepted": actual, "passed": actual is accepted})
    collisions = [
        {"id": "E01", "check": "string_visibility_preserved", "passed": synthetic_scan(visibility="PUBLIC")["findings"][0]["evidence"] != baseline["findings"][0]["evidence"]},
        {"id": "E02", "check": "boolean_visibility_preserved", "passed": synthetic_scan(visibility=False)["findings"][0]["evidence"] != synthetic_scan(visibility=True)["findings"][0]["evidence"]},
        {"id": "E03", "check": "sharing_list_not_collected_hold", "passed": next(r["passed"] for r in scenarios if r["id"] == "object_sharing_not_collected")},
        {"id": "E04", "check": "new_owner_mapping_hold", "passed": next(r["passed"] for r in scenarios if r["id"] == "mapping_owner")},
        {"id": "E05", "check": "new_visibility_mapping_hold", "passed": next(r["passed"] for r in scenarios if r["id"] == "mapping_visibility")},
        {"id": "E06", "check": "changed_principal_hold", "passed": next(r["passed"] for r in scenarios if r["id"] == "changed_principal")},
    ]
    extended = extended_scan()
    extended_request = requirements_v3(extended)
    add("extended_owner_facts_reader_access", extended, True, wanted=extended_request)
    wanted = deepcopy(extended_request)
    wanted["required_by_subject"]["reader"]["visibility"] = ["string"]
    add("reader_visibility_explicitly_required", extended, False, wanted=wanted)
    for value, expected, label in (([], True, "empty"), (None, False, "null"),
                                   ({"id": 7}, False, "object"), ([[7]], False, "nested"),
                                   ([7] * 129, False, "over_limit")):
        bodies = responses()
        bodies["writer"]["sharedWith"] = value
        scan = extended_scan(bodies=bodies)
        add("shared_list_" + label, scan, expected, wanted=requirements_v3(scan))
    for alias, field in (("writer", "sharedWith"), ("writer", "tenantId"), ("reader", "content")):
        bodies = responses()
        del bodies[alias][field]
        scan = extended_scan(bodies=bodies)
        add("extended_missing_" + alias + "_" + field, scan, False, wanted=requirements_v3(scan))
    for status in (403, 404, 401):
        scan = extended_scan(reader_status=status)
        add("extended_status_" + str(status), scan, status in (403, 404), wanted=requirements_v3(scan))
    for name, change in (("fact_pointer", lambda c: c["apis"][0]["facts"][0].update(pointer="/new")),
                         ("representation", lambda c: c["apis"][0]["scope"].update(representation="summary")),
                         ("account_tenant", lambda c: c["accounts"][1]["tenant_id"].update(value="tenant-b")),
                         ("assertion_ref", lambda c: c["accounts"][1].update(assertion_ref="changed"))):
        wanted = deepcopy(extended_request)
        change(wanted["expected_context"])
        add("extended_changed_" + name, extended, False, wanted=wanted)
    data = v3_config()
    del data["accounts"][1]["groups"]
    scan = extended_scan(data=data)
    add("account_groups_not_recorded", scan, False, wanted=requirements_v3(scan))
    add("extended_identity_not_verified", extended, False, wanted={**extended_request, "require_verified_identity": True})
    old_fixture = json.loads((ROOT / "docs/research/2026-11-13-policy-contract/runs/product-v2/fixture-v2.json").read_text(encoding="utf-8"))
    add("stored_v2_still_reusable", old_fixture["scan"], True, wanted=old_fixture["requirements"])
    wanted = deepcopy(old_fixture["requirements"])
    core = wanted.pop("required_types")
    wanted["required_by_subject"] = {"owner": {**core, "facts.shared_with": ["array"]}, "reader": core}
    add("stored_v2_new_facts_uncollected", old_fixture["scan"], False, wanted=wanted)
    files = ["src/ap_eye/" + p for p in ("evidence.py", "evidence_reuse.py", "targets.py", "scan.py",
             "scanner/run.py", "scanner/scopeweaver.py", "ops/operations.py", "ops/server.py", "query_evidence.py", "verdict/read_bola.py", "tests/test_evidence_v2.py", "tests/test_evidence_v3.py", "tests/test_query_evidence.py", "tests/test_ops_integration.py", "tests/test_configured_scan.py", "guard/boundary.py")]
    files += ["src/policy_contract_lab/" + p for p in ("product_check.py", "model.py", "cases.json")]
    files += ["src/ap_eye/ops/web/operations.js", "src/platform_demo/test_ops_scan.mjs"]
    files += ["src/scopeweaver_lab/lab.py", "src/scopeweaver_lab/worker_verify.py",
              "src/examples/memos-local.json", "src/ap_eye/tests/test_worker_integration.py",
              "src/ap_eye/tests/run_memos_integration.py"]
    hashes = {p: hashlib.sha256((ROOT / p).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in files}
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "design_head": DESIGN, "develop_base": DEVELOP,
            "checkout_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "source_sha256_lf": hashes, "python": sys.version.split()[0],
            "scope": "synthetic product function/JSON checks; no sockets, actual Worker, model or detection accuracy measurement",
            "old_prototype_replay": replay, "product_reuse_cases": scenarios,
            "old_collision_followups": collisions, "parser_checks": parser, "legacy_consumer": consumer,
            "evidence_version": EVIDENCE_VERSION,
            "fixture": {"scan": extended, "requirements": extended_request, "expected": assess_reuse(extended, **extended_request)},
            "passed": all(r["passed"] for r in replay + scenarios + collisions + parser)
                      and consumer["v1_accepted"] and consumer["current_rejected_by_v1_decoder"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--check-fixture", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Use a new output directory; previous results are immutable")
    with patch("socket.socket", side_effect=AssertionError("Offline contract check cannot open sockets")):
        result = run()
        if args.check_fixture:
            fixture = json.loads(args.check_fixture.read_text(encoding="utf-8"))
            actual = assess_reuse(fixture["scan"], **fixture["requirements"])
            result["external_fixture_matches"] = actual == fixture["expected"]
            result["passed"] &= result["external_fixture_matches"]
    args.output.mkdir(parents=True)
    fixture = result.pop("fixture")
    for name, value in (("results.json", result), (f"fixture-v{EVIDENCE_VERSION}.json", fixture)):
        (args.output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": result["passed"], "old_prototype_replay": len(result["old_prototype_replay"]),
                      "product_reuse_cases": len(result["product_reuse_cases"]), "output": str(args.output)}, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
