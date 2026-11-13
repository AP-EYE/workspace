"""Reproducible host-side integration check; only public artifacts are exported."""

import hashlib
import json
import time
from datetime import datetime, timezone

from ap_eye.evidence import read_evidence
from ap_eye.targets import identifier

from .lab import ROOT, save, wait_for
from .policy import LABEL
from .worker_audit import audit_controlled, audit_worker, require
from .worker_limits import RUN_SECONDS


def probe(lab, action, *args, data=None):
    result = lab.docker.run("exec", "-i", lab.name("worker"), "python", "-B", "-m",
                            "scopeweaver_lab.worker_probe", action, *args,
                            data=json.dumps(data).encode() if data is not None else None)
    return json.loads(result.stdout)


def common_evidence_rows(scan):
    """Compare validated shared observations across v1 and configured v2/v3.

    The #103 artifact stays unchanged. New fields remain in the exported report;
    only owner normalization follows the original v1 comparison contract.
    """
    rows = []
    version = scan['execution']['evidence_version']
    for finding in scan['findings']:
        for stored in finding['evidence']:
            row = read_evidence(stored, evidence_version=version)
            if version in (2, 3) and row['status'] == 200 and row['error'] is None:
                require(all(row['extraction'][key] == 'value' for key in ('record_id', 'owner')),
                        'Fallback comparison requires observed, unredacted ID and owner')
            rows.append({key: (identifier(row[key]) if key == 'owner' and row[key] is not None else row[key])
                         for key in ('account', 'status', 'record_id', 'owner', 'error')})
    return rows


def check_runtime(lab):
    lab.check_worker()
    for role in ("worker", "boundary", "model-link", "database-link"):
        manifest = lab.state["runtime_hashes"][role]
        code = ("import hashlib,json; from pathlib import Path; print(json.dumps({p:hashlib.sha256((Path('/runtime')/p).read_bytes()).hexdigest() for p in "
                + repr(list(manifest)) + "}))")
        actual = json.loads(lab.docker.execute(lab.name(role), code).stdout)
        require(actual == manifest, "Loaded runtime content changed")
    for path, digest in lab.state["runtime_hashes"]["worker"].items():
        if path == "scopeweaver":
            continue
        source = ROOT / ("examples/memos-local.json" if path == "memos-local.json" else path)
        require(hashlib.sha256(source.read_bytes()).hexdigest() == digest, "Source changed since up; use a fresh lab")


def isolation(lab):
    network = f"ape105-{lab.state['run_id']}-canary"
    lab.docker.run("network", "create", "--internal", "--label", f"{LABEL}={lab.state['run_id']}", network)
    lab.state["networks"].append(network)
    lab.remember()
    lab.python_role("canary", network=network)
    wait_for(lambda: lab.docker.read(lab.name("canary"), "/work/canary.json"), "Canary")
    info = lab.docker.inspect(lab.name("canary"))["NetworkSettings"]["Networks"][network]
    address = info["IPAddress"]
    lab.docker.execute(lab.name("canary"), "import urllib.request; assert urllib.request.urlopen(" +
                       repr(f"http://{address}:18080/positive-control") + ",timeout=2).status==200")
    lab.python_role("negative-control", network=network)
    require(lab.docker.text("wait", lab.name("negative-control")) == "78", "Missing isolation was not rejected")
    value = probe(lab, "isolation", data={"canary": address, "gateway": info.get("Gateway")})
    require(lab.docker.read(lab.name("boundary"), "/work/target-receipts.json") == [], "Target accessed before approval")
    canary = lab.docker.read(lab.name("canary"), "/work/canary-receipts.json")
    require(canary == [{"method": "GET", "path": "/positive-control"}], "Forbidden egress reached the canary")
    return {"missing_isolation_rejected": True, "canary_positive_control": True, "checks": value,
            "forbidden_egress_receipts": 0}


def verify(lab):
    require(lab.state and lab.state.get("status") == "ready_unapproved", "Use a fresh unapproved Worker lab")
    check_runtime(lab)
    boundary = lab.name("boundary")
    # Initialize ScopeWeaver auth through the controller, without starting a task.
    checks = {"isolation": isolation(lab)}
    for case in ("unapproved", "unavailable", "time-budget", "controlled"):
        print("Checking " + case, flush=True)
        lab.scenario(case)
        registration = probe(lab, "register", case)
        rows = probe(lab, "controlled", case)
        final = lab.stop_scenario(case)
        events = lab.docker.read(boundary, f"/work/{case}-events.json")
        audit_controlled(case, rows, events, final)
        checks[case] = {"results": rows, "adapter_events": events, "final": final}
    print("Starting actual local-model Worker; controlled cases passed", flush=True)
    ready = lab.scenario("worker")
    registration = probe(lab, "register", "worker")
    task = probe(lab, "start")
    deadline, next_progress = time.monotonic() + RUN_SECONDS, time.monotonic()
    try:
        while time.monotonic() < deadline:
            observed = probe(lab, "activity")
            save(lab.directory / "worker-activity.json", observed)
            rows = observed["activity"]
            terminal = [row for row in rows if row.get("worker", "").startswith("work#") and row["kind"] == "result"]
            if terminal:
                break
            if time.monotonic() >= next_progress:
                tool_count = sum(row["kind"] == "tool_result" and row.get("tool") == "ap_eye_get_read" for row in rows)
                print(f"Worker activity {len(rows)}; GET tool results {tool_count}/2", flush=True)
                next_progress = time.monotonic() + 30
            time.sleep(2)
        else:
            raise ValueError("Actual Worker did not finish within the bounded observation window")
    finally:
        # Pause native engine, then revoke/drain the adapter before observing totals.
        try:
            probe(lab, "pause")
        finally:
            final = lab.stop_scenario("worker")
            events = lab.docker.read(boundary, "/work/worker-events.json")
            receipts = lab.docker.read(boundary, "/work/target-receipts.json")
            # Preserve independent observations even if timeout/audit fails;
            # worker_lab.check will remove the disposable containers afterward.
            save(lab.directory / "worker-observations.json",
                 {"adapter_events": events, "target_receipts": receipts, "final": final})
    observed = probe(lab, "activity")
    save(lab.directory / "worker-activity.json", observed)
    joined = audit_worker(observed["activity"], events, receipts, ready["run_id"])
    require(final["requests_sent"] == 2 and final["target_indexes"] == [3, 4] and len(receipts) == 4,
            "Unexpected target requests in Worker or denied cases")
    checks["worker"] = {"task_id": task["id"], "trace": joined, "adapter_events": events,
                        "final": final, "settings": task["integration_settings"],
                        "task_paused_by_controller": observed["task"]["paused"]}
    print("PASS: two actual Worker calls/results joined to adapter and target receipts", flush=True)
    for role in ("worker", "model"):
        lab.docker.run("stop", "-t", "10", lab.name(role))
    fallback_final = lab.scenario("fallback")
    fallback = lab.docker.read(boundary, "/work/fallback-report.json")
    baseline_path = ROOT.parent / "docs/target-connection/2026-11-02-memos-issue103/report.json"
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))["active_scan"]
    expected = common_evidence_rows(baseline)
    actual = common_evidence_rows(fallback)
    require(actual == expected and len(actual) == 10 and fallback["execution"]["llm_used"] is False,
            "Model-free configured scan differs from #103 evidence")
    require(fallback_final["requests_sent"] == 10 and fallback_final["target_indexes"] == list(range(5, 15)), "Fallback request count mismatch")
    receipts = lab.docker.read(boundary, "/work/target-receipts.json")
    require(len(receipts) == 14 and all(row["method"] == "GET" for row in receipts), "Total target count mismatch")
    require(lab.docker.read(lab.name("canary"), "/work/canary-receipts.json") == [{"method": "GET", "path": "/positive-control"}], "Unexpected late egress")
    checks["fallback"] = {"worker_stopped": True, "model_stopped": True, "common_evidence_matches_issue103": True,
                          "rows": 10, "report": fallback, "final": fallback_final}
    evidence = {"tested_at": datetime.now(timezone.utc).isoformat(), "scopeweaver": lab.state["scopeweaver"],
                "model": lab.state["model_pin"], "model_runtime": lab.state["model_runtime"],
                "runtime_images": lab.state["images"], "worker_isolation": lab.state["worker_inspection"],
                "registration": registration, "checks": checks, "target_receipts": receipts,
                "runtime_hashes": lab.state["runtime_hashes"], "worker_integration": "verified",
                "autonomous_detection_performance": "not_evaluated", "whole_issue94": "not_completed"}
    save(lab.directory / "validation.json", evidence)
    lab.state["status"] = "verified"
    lab.remember()
    print("PASS: 14 total GETs (2 controlled + 2 Worker + 10 model-free fallback); denials add zero", flush=True)
