"""Recompute the frozen November 13 comparison without rewriting raw runs."""

import collections
import hashlib
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[3]
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from route_comparison import audit
from scopeweaver_lab.routes_accounting import model_accounting


def load(name, count):
    directory = BASE / name
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    completion = json.loads((directory / "completion.json").read_text(encoding="utf-8"))
    summary = json.loads((directory / "summary.json").read_text(encoding="utf-8"))
    files = sorted((directory / "runs").glob("*.json"))
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in files]
    identity = lambda r: (r["mode"], r["repeat"], r["case_id"], r["route"])
    assert collections.Counter(map(identity, rows)) == collections.Counter(map(identity, manifest["schedule"]))
    assert len(rows) == count and completion["complete_schedule"]
    for key in ("native_templates_unchanged", "frozen_sources_unchanged", "model_weights_unchanged", "target_receipt_ledger_matched"):
        assert completion[key]
    return rows, {"directory": name, "measurement_commit": manifest["implementation_commit"],
                  "manifest_sha256": hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest(),
                  "completion": completion,
                  "reported_trace_failures": sum(g["trace_failures"] for g in summary["groups"]),
                  "raw_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}


def describe(rows):
    costs = [model_accounting(r) for r in rows]
    times = [r["elapsed_seconds"] for r in rows]
    subtotal = lambda key: sum(c[key] for c in costs if c[key] is not None)
    return {"records": len(rows), "verdicts": dict(collections.Counter(r["verdict"] for r in rows)),
            "execution_failures": sum(bool(r.get("failure")) for r in rows),
            "trace_failures": sum(not audit(r)[0] for r in rows),
            "worker_started": sum(bool(r.get("worker_started")) for r in rows),
            "worker_completed": sum(bool(r.get("worker_completed")) for r in rows),
            "prefeed_skipped": sum(r["mode"] == "worker" and not r.get("worker_started") for r in rows),
            "target_gets": sum(r["requests"] for r in rows),
            "gets_min": min(r["requests"] for r in rows), "gets_max": max(r["requests"] for r in rows),
            "wall_median_seconds": statistics.median(times), "wall_min_seconds": min(times), "wall_max_seconds": max(times),
            "preparation_median_seconds": statistics.median(r["preparation"]["seconds"] for r in rows),
            "teardown_median_seconds": statistics.median(r["isolation"]["seconds"] for r in rows),
            "post_stop_target_requests": sum(r["isolation"]["post_stop_target_requests"] for r in rows),
            "blocked_attempts": sum(len(r["final"].get("denials", [])) for r in rows),
            "blocked_request_reached_target": sum(bool(d["target_request_sent"])
                for r in rows for d in r["final"].get("denials", [])),
            "upstream_attempts": subtotal("upstream_attempts"), "ledger_rows": subtotal("ledger_rows"),
            "model_error_ledger_rows": sum(u.get("status") != "ok" for r in rows
                for u in r.get("isolation", {}).get("llm_usage", [])),
            "active_model_at_forced_stop_records": sum(bool(c["active_slots_at_forced_stop"]) for c in costs),
            "observed_input_tokens": subtotal("observed_input_tokens"), "observed_output_tokens": subtotal("observed_output_tokens"),
            "incomplete_token_accounting_records": sum(not c["complete_token_accounting"] for c in costs),
            "total_input_tokens": subtotal("observed_input_tokens") if all(c["complete_token_accounting"] for c in costs) else None,
            "total_output_tokens": subtotal("observed_output_tokens") if all(c["complete_token_accounting"] for c in costs) else None,
            "total_cost": None, "external_paid_api_used": False}


def main():
    destination = BASE / "2026-11-13-analysis.json"
    if destination.exists():
        raise ValueError("Do not overwrite a published analysis; compare a new output explicitly")
    mapping, map_source = load("2026-11-13-memos24", 24)
    expanded, main_source = load("2026-11-13-expanded", 90)
    controls, control_source = load("2026-11-13-controls", 6)
    all_rows = mapping + expanded + controls
    assert len({r["run_id"] for r in all_rows}) == len(all_rows)
    receipt_indexes = [i for r in all_rows for i in r["final"]["target_indexes"]]
    assert len(set(receipt_indexes)) == len(receipt_indexes)
    groups = {route: describe([r for r in expanded if r["route"] == route]) for route in ("D", "A", "R0", "R1", "R2")}
    matched = {cid: {route: describe([r for r in expanded + controls if r["case_id"] == cid and r["route"] == route])
                     for route in ("D", "A", "R0", "R1", "R2", "R2S")} for cid in ("C05", "C07")}
    value = {"scope": "24 configured mappings + 90 balanced route records + 6 separate R2S controls",
             "sources": [map_source, main_source, control_source],
             "total": describe(all_rows), "main_groups": groups,
             "case_matched_controls": matched, "memos24": describe(mapping),
             "main_case_verdicts": {cid: {route: dict(collections.Counter(r["verdict"] for r in expanded
                 if r["case_id"] == cid and r["route"] == route)) for route in groups}
                 for cid in ("C01", "C02", "C03", "C05", "C07", "C09")},
             "limitations": ["Shared host and sequential phases; wall times are descriptive, not causal engine speed rankings",
                 "Worker collects bounded known-object evidence; common deterministic judge makes the verdict",
                 "Memos list mappings select one object; four BOLA mappings are not four independent defects",
                 "Observed tokens are subtotals when any inference accounting is incomplete",
                 "Human configuration effort, electricity and hardware costs were not metered"]}
    destination.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"total": value["total"], "main_groups": groups}, ensure_ascii=False))


if __name__ == "__main__":
    main()
