"""Host-only accounting: measured token subtotals never imply complete costs."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .lab import save


def model_accounting(row):
    isolation = row.get("isolation", {})
    budget = isolation.get("llm_call_budget")
    admitted = budget.get("admitted_calls") if budget else None
    ledger = isolation.get("llm_usage")
    known = isinstance(ledger, list)
    active = isolation.get("model_active_slots_before_forced_stop")
    no_inference = admitted == 0 and (not known or not ledger) and active in (None, 0)
    complete = no_inference or (known and admitted == len(ledger) and active == 0
                               and all(r.get("status") == "ok" and all(type(r.get(k)) is int
                                           for k in ("input_tokens", "output_tokens")) for r in ledger))
    subtotal = lambda key: sum(r[key] for r in ledger if type(r.get(key)) is int) if known else 0 if no_inference else None
    return {"upstream_attempts": admitted, "ledger_rows": len(ledger) if known else 0 if no_inference else None,
            "observed_input_tokens": subtotal("input_tokens"), "observed_output_tokens": subtotal("output_tokens"),
            "complete_token_accounting": complete,
            "total_input_tokens": subtotal("input_tokens") if complete else None,
            "total_output_tokens": subtotal("output_tokens") if complete else None,
            "active_slots_at_forced_stop": active,
            "unobserved_tokens": 0 if complete else None,
            "reason": "zero admitted inference" if no_inference else "complete observed ledger" if complete
                      else "interrupted/error/missing inference accounting; subtotal is not total",
            "external_paid_api_used": False, "electricity_cost": None, "hardware_cost": None, "total_cost": None}


def accounting(output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    paths = sorted((output / "runs").glob("*.json"))
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    identity = lambda r: (r["mode"], r["repeat"], r["case_id"], r["route"])
    planned, observed = Counter(map(identity, manifest["schedule"])), Counter(map(identity, rows))
    if observed - planned:
        raise ValueError("Unexpected or duplicated run")
    attempts = {identity(a): a for p in (output / "attempts").glob("*.json")
                if isinstance(a := json.loads(p.read_text(encoding="utf-8")), dict)}
    value = {"planned": sum(planned.values()), "terminal_records": len(rows),
             "recorded_execution_failures": sum(bool(r.get("failure")) for r in rows),
             "worker_incomplete": sum(r.get("worker_started", False) and not r.get("worker_completed", False) for r in rows),
             "worker_started": sum(r.get("worker_started", False) for r in rows),
             "worker_skipped_by_prefeed": sum(r["mode"] == "worker" and not r.get("worker_started")
                 and bool(r.get("prefeed")) and r["prefeed"].get("verdict") != "보류" for r in rows),
             "missing": [{**dict(zip(("mode", "repeat", "case_id", "route"), key)),
                          "attempt_state": attempts.get(key, {}).get("state", "not_started"),
                          "run_id": attempts.get(key, {}).get("run_id"),
                          "failure": attempts.get(key, {}).get("failure")}
                         for key, count in (planned - observed).items() for _ in range(count)],
             "complete_schedule": planned == observed,
             "rows": [{"run_id": r["run_id"], **{k: r[k] for k in ("mode", "case_id", "route", "repeat")},
                       "failure": r.get("failure"), **model_accounting(r)} for r in rows],
             "accounting_source_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
             "limitations": ["llm_usage totals are observed subtotals when interrupted or missing",
                             "No electricity or hardware price meter; monetary totals remain null",
                             "A terminal record is not necessarily a completed Worker or a conclusive verdict"]}
    save(output / "accounting.json", value)
    return value


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    result = accounting(parser.parse_args().output)
    print(json.dumps({k: result[k] for k in ("planned", "terminal_records", "recorded_execution_failures", "worker_started", "worker_incomplete", "complete_schedule")}))
