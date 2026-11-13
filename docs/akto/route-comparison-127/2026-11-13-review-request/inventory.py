"""Post-hoc inventory of saved evidence; not a policy sufficiency score."""

from collections import defaultdict
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent


def main():
    output = HERE / "evidence-inventory.json"
    if output.exists():
        raise ValueError("Use the existing inventory; do not overwrite its provenance")
    records, groups = [], defaultdict(list)
    for phase in ("2026-11-13-memos24", "2026-11-13-expanded", "2026-11-13-controls"):
        directory = BASE / phase
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        cases = {c["case_id"]: c for c in manifest["cases"]}
        for file in sorted((directory / "runs").glob("*.json")):
            row = json.loads(file.read_text(encoding="utf-8"))
            case = cases[row["case_id"]]
            evidence = ([e for f in row["configured"]["findings"] for e in f["evidence"]]
                        if row["route"] == "D" else
                        [e["envelope"]["evidence"] for e in row["final"]["events"]
                         if e["target_indexes"] and e["envelope"].get("evidence")])
            by_account = defaultdict(list)
            for item in evidence:
                by_account[item["account"]].append(item)
            def object_observed(item):
                return (item["status"] == 200 and item["record_id"] == case["object_id"]
                        and item["owner"] is not None and item["error"] is None)
            owner = any(object_observed(e) for e in by_account[case["owner"]])
            reader = any(object_observed(e) or e["status"] in (403, 404)
                         for e in by_account[case["reader"]])
            item = {"source": f"{phase}/runs/{file.name}", "run_id": row["run_id"],
                    "case_id": row["case_id"], "route": row["route"], "mode": row["mode"],
                    "worker_started": row["worker_started"],
                    "self_control": case["owner"] == case["reader"],
                    "observations": len(evidence),
                    "both_named_accounts_returned": all(by_account[a] for a in {case["owner"], case["reader"]}),
                    "legacy_object_and_access_observed": owner and reader,
                    "duplicate_account_reads": len(evidence) - len({e["account"] for e in evidence}),
                    "successful_http_with_missing_object_or_owner": sum(e["status"] == 200 and not object_observed(e) for e in evidence),
                    "extended_keys_recorded": {key: sum(key in e for e in evidence)
                                               for key in ("visibility", "facts", "fields", "observed_at")}}
            records.append(item)
            groups[phase + "/" + row["route"]].append(item)
    summary = {}
    for name, rows in groups.items():
        summary[name] = {"runs": len(rows), "observations": sum(r["observations"] for r in rows),
                         "legacy_object_and_access_observed": sum(r["legacy_object_and_access_observed"] for r in rows),
                         "duplicate_account_reads": sum(r["duplicate_account_reads"] for r in rows),
                         "extended_keys_recorded": {k: sum(r["extended_keys_recorded"][k] for r in rows)
                                                    for k in ("visibility", "facts", "fields", "observed_at")}}
    assert len(records) == 120 and len({r["run_id"] for r in records}) == 120
    result = {"kind": "post_hoc_saved_evidence_inventory", "runs": len(records),
              "summary": summary, "records": records,
              "incorrect_extraction_rate": None, "policy_required_coverage_rate": None,
              "limitations": ["Legacy object/access availability is not policy sufficiency or a verdict.",
                  "Policy-dependent required fields must be agreed with the policy consumer.",
                  "Missing extended keys mean uncollected, not absent from the target response.",
                  "Raw response bodies and an independent field oracle are unavailable for a complete extraction-error rate.",
                  "Operator policy and account assertions are not independently observed policy facts."]}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"runs": 120, "summary": summary}, ensure_ascii=False))


if __name__ == "__main__":
    main()
