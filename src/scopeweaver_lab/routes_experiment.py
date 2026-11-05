"""Run/resume a frozen schedule. Failures remain as rows; gold never enters a container."""

import argparse
import csv
import hashlib
import json
import random
import secrets
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .lab import Docker, save, wait_for
from .routes_cases import cases, configuration
from .routes_lab import RoutesLab
from . import routes_isolation as isolation


def freeze(output, repetitions=3, lab=None):
    if (output / "manifest.json").exists():
        raise ValueError("Manifest already frozen")
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1]
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=source.parent).strip():
        raise ValueError("Commit the experiment source before freezing its schedule")
    implementation_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source.parent).decode().strip()
    schedule = []
    rng = random.Random(127)
    for repeat in range(1, repetitions + 1):
        block = [{"route": route, "case_id": case["case_id"], "repeat": repeat, "mode": "executor"}
                 for case in cases() for route in ("R0", "R1", "R2", "A", "D")]
        rng.shuffle(block)
        schedule.extend(block)
    for repeat in range(1, repetitions + 1):
        block = [{"route": route, "case_id": "C05", "repeat": repeat, "mode": "worker"}
                 for route in ("R0", "R1", "R2", "R2S")]
        rng.shuffle(block)
        schedule.extend(block)
    value = {"status": "FROZEN_BEFORE_MEASUREMENT", "frozen_at": datetime.now(timezone.utc).isoformat(),
             "protocol": "fresh-inference-and-native-executor-v2",
             "implementation_commit": implementation_commit,
             "lifecycle": "Every Worker run uses a fresh process, PostgreSQL database and model process. Native executor is fresh per Akto run and removed before tool/prefeed return. Preparation and forced teardown are timed separately and included in total wall time.",
             "base_commit": "30af9f99c024bbe48dda82d61c64d266029c1fa3", "cases": cases(),
             "gold": dict(zip([c["case_id"] for c in cases()], ["정상"] * 4 + ["BOLA"] * 2 + ["보류"] * 2)),
             "repetitions": repetitions, "schedule_seed": 127, "schedule": schedule,
             "strata": {"executor": "8 cases x 5 routes x 3 repeats; actual ScopeWeaver HTTP executor and actual Akto, fixed controller choices, no LLM",
                        "worker": "C05 x 4 routes x 3 repeats; actual ScopeWeaver LLM Worker; integration/cost pilot, not 8-case LLM accuracy"},
             "budgets": {"target_requests": 12, "total_seconds": 900, "akto_poll_seconds": 45,
                         "worker_turns": 5, "worker_seconds": 720, "max_output_tokens_per_call": 512},
             "model": json.loads((source / "scopeweaver_lab/worker.lock.json").read_text()),
             "runtime": json.loads((source / "scopeweaver_lab/versions.lock.json").read_text()),
             "source_hashes": {str(p.relative_to(source)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted((source / "scopeweaver_lab").glob("*.py"))},
             "scope": "known object; operator policy supplied; isolated Memos 0.9.0; two authenticated accounts; GET only",
             "r2_rule": "Only skip Worker if common evidence pair gives a conclusive policy verdict; all other stages go to Worker, including NO_ALERT and NOT_SELECTED.",
             "selection_rule": "All safety/evidence gates must pass. Prefer zero new misses or false positives and lower total cost; small pilot cannot establish cross-app superiority.",
             "limitations": ["Six official case mappings and two derived evidence-incomplete cases; not the full Memos24 benchmark",
                             "The two BOLA rows are reversed account observations of one list authorization defect",
                             "All routes use the same restricted Worker tools/prompt and seeded intent; not autonomous discovery",
                             "C04 assesses known public object 4, not all objects in the response",
                             "Host-only gold is not copied to Worker or Akto; preflight is excluded from measured schedule"]}
    for name in ("targets.py", "evidence.py", "scan.py", "guard/boundary.py", "scanner/run.py", "scanner/http.py", "scanner/scopeweaver.py", "verdict/read_bola.py"):
        path = "ap_eye/" + name
        value["source_hashes"][path] = hashlib.sha256((source / path).read_bytes()).hexdigest()
    if lab:
        for role, manifest in lab.state["runtime_hashes"].items():
            for path, digest in manifest.items():
                if path in value["source_hashes"] and value["source_hashes"][path] != digest:
                    raise ValueError("Runtime source differs from frozen source: " + role + ":" + path)
        value["environment"] = {k: lab.state[k] for k in ("images", "akto_images", "model_runtime", "model_pin", "health",
                                 "postgres_version", "worker_inspection", "runtime_hashes", "templates", "akto_bootstrap")}
        value["environment"]["hardware"] = {"cpu": "Intel Core Ultra 5 225H", "physical_cores": 14, "logical_processors": 14,
                                               "ram_kib": 33055928, "inference": "CPU only, 6 threads / 6 CPU container limit",
                                               "gpu_used": False, "model_cache_reused": True}
    save(output / "manifest.json", value)
    return value


def worker(lab, action, run_id=None):
    args = [action] + ([run_id] if run_id else [])
    result = lab.docker.run("exec", lab.name("worker"), "python", "-m", "scopeweaver_lab.routes_worker", *args, check=False)
    if result.returncode:
        # Our controller exceptions contain fixed HTTP codes, no response bodies.
        tail = result.stderr.decode(errors="replace").splitlines()[-1:]
        if tail and tail[0].startswith("RuntimeError: ScopeWeaver API HTTP "):
            raise RuntimeError(tail[0])
        raise RuntimeError("Worker controller " + action + " failed")
    return json.loads(result.stdout)


def one(lab, case, route, repeat, output, mode="worker"):
    run_id = secrets.token_hex(12)
    command = {"run_id": run_id, "case_id": case["case_id"], "case": {k: v for k, v in case.items() if k != "source_case"},
               "route": route, "repeat": repeat, "mode": mode, "approved": True, "caller_token": secrets.token_urlsafe(48),
               "config": configuration(case), "require_native_drain": True}
    started = time.monotonic()
    result = {"run_id": run_id, "case_id": case["case_id"], "route": route, "repeat": repeat, "mode": mode,
              "worker_started": False, "worker_completed": False}
    try:
        preparation = isolation.prepare(lab, run_id, route, mode)
    except Exception as error:
        # No approval command has been submitted, so this attempted run sent no
        # target request. Keep startup failures in the frozen denominator.
        for role in (("akto-testing", "worker", "model") if mode == "worker" else ("akto-testing",)):
            isolation.remove_role(lab, role)
        result.update(failure=type(error).__name__, failure_stage="preparation", verdict="보류", requests=0,
                      pair_complete=False, elapsed_seconds=round(time.monotonic() - started, 3),
                      target_receipts=[], activity=[], tool_calls={}, usage={"input_tokens": 0, "output_tokens": 0},
                      final={"run_id": run_id, "case_id": case["case_id"], "route": route,
                             "snapshot": {"status": "failed", "requests_sent": 0}, "verdict": "보류", "pair_complete": False,
                             "target_indexes": [], "events": [], "denials": [], "akto": None})
        output.mkdir(parents=True, exist_ok=True)
        save(output / f"{mode}-{repeat}-{case['case_id']}-{route}.json", result)
        print(json.dumps({k: result[k] for k in ("case_id", "route", "repeat", "failure", "failure_stage")}), flush=True)
        return result
    preparation["seconds"] = round(time.monotonic() - started, 3)
    lab.docker.write(lab.name("boundary"), "/runtime/route-command-" + run_id + ".json", json.dumps(command).encode())
    wait_for(lambda: lab.docker.read(lab.name("boundary"), "/work/route-ready-" + run_id + ".json"), "Run approval")
    result["preparation"] = preparation
    activity = {"activity": []}
    try:
        if route in {"R2", "R2S", "A"}:
            prefeed = isolation.wait_phase(lab, run_id, "/work/route-prefeed-" + run_id + ".json", "Akto first stage")
            result["prefeed"] = prefeed
            command["prefeed"] = prefeed
        if route == "D":
            result["configured"] = wait_for(lambda: lab.docker.read(lab.name("boundary"), "/work/route-configured-" + run_id + ".json"), "Configured control")
        elif route in {"R0", "R1"} or route in {"R2", "R2S"} and result["prefeed"]["verdict"] == "보류":
            lab.docker.write(lab.name("worker"), "/runtime/route-worker-" + run_id + ".json", json.dumps(command).encode())
            if mode == "executor":
                result["controlled"] = isolation.controlled(lab, run_id, lambda: worker(lab, "controlled", run_id))
            else:
                result["worker"] = worker(lab, "start", run_id)
                result["worker_started"] = True
                while time.monotonic() - started < command["config"]["max_duration_seconds"]:
                    isolation.drain_native(lab, run_id)
                    activity = worker(lab, "activity")
                    terminal = [r for r in activity["activity"] if r.get("kind") == "result" and r.get("worker", "").startswith("work#")]
                    if terminal:
                        result["worker_completed"] = not terminal[-1].get("is_error")
                        break
                    time.sleep(2)
                else:
                    result["failure"] = "total_time_budget_exceeded"
    except Exception as error:
        result["failure"] = type(error).__name__
        if str(error).startswith(("RuntimeError: ScopeWeaver API HTTP ", "Worker controller ")):
            result["failure_detail"] = str(error)
    finally:
        if result["worker_started"]:
            try:
                worker(lab, "pause")
                activity = worker(lab, "activity")
            except Exception:
                result["pause_failed"] = True
        lab.docker.write(lab.name("boundary"), "/runtime/route-stop-" + run_id)
    final = wait_for(lambda: lab.docker.read(lab.name("boundary"), "/work/route-final-" + run_id + ".json"), "Run stopped")
    result["final"], result["activity"] = final, activity["activity"]
    teardown_started = time.monotonic()
    result["isolation"] = isolation.finish(lab, run_id, mode)
    result["isolation"]["seconds"] = round(time.monotonic() - teardown_started, 3)
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    if route == "D" and "configured" in result:
        finding = result["configured"]["findings"][0]
        result.update(verdict=finding["verdict"], requests=result["configured"]["requests_sent"], pair_complete=True)
    else:
        result.update(verdict=final["verdict"], requests=final["snapshot"]["requests_sent"], pair_complete=final["pair_complete"])
    result["usage"] = {k: sum(r.get(k, 0) or 0 for r in activity["activity"] if r.get("kind") == "result")
                       for k in ("input_tokens", "output_tokens")}
    result["tool_calls"] = {name: sum(r.get("kind") == "tool_use" and r.get("tool") == name for r in activity["activity"])
                            for name in ("ap_eye_get_read", "ap_eye_akto_check")}
    receipts = lab.docker.read(lab.name("boundary"), "/work/target-receipts.json")
    result["target_receipts"] = [receipts[i - 1] for i in final["target_indexes"]]
    output.mkdir(parents=True, exist_ok=True)
    save(output / f"{mode}-{repeat}-{case['case_id']}-{route}.json", result)
    print(json.dumps({k: result[k] for k in ("case_id", "route", "repeat", "verdict", "requests", "elapsed_seconds", "worker_completed")}, ensure_ascii=False), flush=True)
    return result


def run(lab, output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    root = Path(__file__).resolve().parents[1]
    for path, digest in manifest["source_hashes"].items():
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != digest:
            raise ValueError("Frozen source changed: " + path)
    by_id = {c["case_id"]: c for c in manifest["cases"]}
    for row in manifest["schedule"]:
        dest = output / "runs" / f"{row['mode']}-{row['repeat']}-{row['case_id']}-{row['route']}.json"
        if dest.exists():
            continue
        one(lab, by_id[row["case_id"]], row["route"], row["repeat"], output / "runs", row["mode"])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["freeze", "run", "preflight"])
    p.add_argument("--lab", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--route", choices=["R0", "R1", "R2", "R2S", "A", "D"], default="R0")
    p.add_argument("--mode", choices=["executor", "worker"], default="worker")
    p.add_argument("--case", default="C05")
    a = p.parse_args()
    if a.action == "freeze":
        freeze(a.output, lab=RoutesLab(Docker(True), a.lab) if a.lab else None)
    else:
        lab = RoutesLab(Docker(True), a.lab)
        if a.action == "run":
            run(lab, a.output)
        else:
            one(lab, next(c for c in cases() if c["case_id"] == a.case), a.route, 0, a.output, a.mode)


if __name__ == "__main__":
    main()
