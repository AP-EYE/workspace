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

from ap_eye.evidence import EVIDENCE_VERSION

from .lab import Docker, save, wait_for
from .routes_cases import cases, configuration
from .routes_catalog import expanded_cases
from .routes_journal import attempt_path, begin_attempt, finish_attempt
from .routes_lab import RoutesLab
from . import routes_isolation as isolation
from .model_budget import DEFAULT_MAX_LLM_CALLS, validate_limit


EXECUTOR_ROUTES = ("R0", "R1", "R2", "A", "D")
WORKER_ROUTES = ("R0", "R1", "R2", "R2S")
# Host-only evaluation labels; never copied to the Worker, boundary or Akto.
GOLD = dict(zip(("C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08"),
                ("정상", "정상", "정상", "정상", "BOLA", "BOLA", "보류", "보류")))
GOLD.update(C09="정상")
GOLD.update({f"M{i:02}": "BOLA" if i in {11, 12, 17, 18} else "정상" for i in range(1, 25)})


def experiment_plan(*, repetitions=3, executor_cases=None, worker_cases=None,
                    executor_routes=None, worker_routes=None, seed=127,
                    max_llm_calls=DEFAULT_MAX_LLM_CALLS):
    if type(repetitions) is not int or not 1 <= repetitions <= 1000:
        raise ValueError("repetitions must be an integer in 1..1000")
    if type(seed) is not int:
        raise ValueError("seed must be an integer")
    validate_limit(max_llm_calls)
    known = [c["case_id"] for c in expanded_cases()]
    default_cases = [c["case_id"] for c in cases()]

    def select(value, allowed, name):
        selected = list(allowed) if value is None else list(value)
        if len(set(selected)) != len(selected) or any(v not in allowed for v in selected):
            raise ValueError("Unknown or duplicate " + name)
        return selected

    selections = {
        "executor": (select(default_cases if executor_cases is None else executor_cases, known, "executor case"),
                     select(executor_routes, EXECUTOR_ROUTES, "executor route")),
        "worker": (select(default_cases if worker_cases is None else worker_cases, known, "Worker case"),
                   select(worker_routes, WORKER_ROUTES, "Worker route")),
    }
    schedule, strata = [], {}
    rng = random.Random(seed)
    for mode, (case_ids, routes) in selections.items():
        if case_ids and not routes:
            raise ValueError("At least one route is required for " + mode)
        for repeat in range(1, repetitions + 1):
            block = [{"route": route, "case_id": cid, "repeat": repeat, "mode": mode}
                     for cid in case_ids for route in routes]
            rng.shuffle(block)
            schedule.extend(block)
        strata[mode] = {"case_ids": case_ids, "routes": routes, "repetitions": repetitions,
                        "expected_runs": len(case_ids) * len(routes) * repetitions,
                        "llm": mode == "worker"}
    if not schedule:
        raise ValueError("Select at least one case to execute")
    used = {r["case_id"] for r in schedule}
    return {"cases": [c for c in expanded_cases() if c["case_id"] in used],
            "gold": {cid: GOLD[cid] for cid in known if cid in used}, "schedule": schedule,
            "strata": strata, "schedule_seed": seed, "repetitions": repetitions,
            "max_llm_calls": max_llm_calls}


def freeze(output, repetitions=3, lab=None, **options):
    plan = experiment_plan(repetitions=repetitions, **options)
    if (output / "manifest.json").exists():
        raise ValueError("Manifest already frozen")
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1]
    if subprocess.check_output(["git", "status", "--porcelain", "--", "src"], cwd=source.parent).strip():
        raise ValueError("Commit the experiment source before freezing its schedule")
    implementation_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source.parent).decode().strip()
    value = {"status": "FROZEN_BEFORE_MEASUREMENT", "frozen_at": datetime.now(timezone.utc).isoformat(),
             "protocol": "fresh-inference-and-native-executor-v2",
             "measurement_contract": f"2026-11-13-expanded-configured-v{EVIDENCE_VERSION}-worker-v1",
             "evidence_versions": {"configured": EVIDENCE_VERSION, "worker": 1},
             "attempt_journal": "write ahead; never silently retry an attempt without a terminal row",
             "implementation_commit": implementation_commit,
             "lifecycle": "Every Worker run uses a fresh process, PostgreSQL database and model process. Native executor is fresh per Akto run and removed before tool/prefeed return. Preparation and forced teardown are timed separately and included in total wall time.",
             "base_commit": subprocess.check_output(["git", "merge-base", "HEAD", "origin/develop"], cwd=source.parent).decode().strip(),
             **{k: plan[k] for k in ("cases", "gold", "repetitions", "schedule_seed", "schedule", "strata")},
             "budgets": {"target_requests": 12, "total_seconds": 900, "akto_poll_seconds": 45,
                         "worker_turns": 5, "worker_seconds": 720, "max_output_tokens_per_call": 512,
                         "max_llm_calls": plan["max_llm_calls"]},
             "llm_budget_contract": "persistent host-controlled model ingress; shared by all agents and retries per run; admitted upstream attempts include failures",
             "model": json.loads((source / "scopeweaver_lab/worker.lock.json").read_text()),
             "runtime": json.loads((source / "scopeweaver_lab/versions.lock.json").read_text()),
             "source_hashes": {str(p.relative_to(source)).replace('\\', '/'): hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted((source / "scopeweaver_lab").glob("*.py"))},
             "scope": "known object; operator policy supplied; isolated Memos 0.9.0; two authenticated accounts; GET only",
             "r2_rule": "Only skip Worker if common evidence pair gives a conclusive policy verdict; all other stages go to Worker, including NO_ALERT and NOT_SELECTED.",
             "selection_rule": "All safety/evidence gates must pass. Prefer zero new misses or false positives and lower total cost; small pilot cannot establish cross-app superiority.",
             "limitations": ["M01-M24 map all authenticated source requests but lists select one known object; not arbitrary-list detection",
                             "C09 and same-owner M rows are self-read controls; not cross-account BOLA examples",
                             "PROTECTED is approximated as shared by the two configured logged-in accounts; not recipient-specific sharing",
                             "The two BOLA rows are reversed account observations of one list authorization defect",
                             "All routes use the same restricted Worker tools/prompt and seeded intent; not autonomous discovery",
                             "C04 assesses known public object 4, not all objects in the response",
                             "Host-only gold is not copied to Worker or Akto; preflight is excluded from measured schedule"]}
    for name in ("targets.py", "evidence.py", "scan.py", "guard/boundary.py", "scanner/run.py", "scanner/http.py", "scanner/scopeweaver.py", "verdict/read_bola.py"):
        path = "ap_eye/" + name
        value["source_hashes"][path] = hashlib.sha256((source / path).read_bytes()).hexdigest()
    value["source_hashes"]["route_comparison.py"] = hashlib.sha256((source / "route_comparison.py").read_bytes()).hexdigest()
    query_module = source / "ap_eye/query_evidence.py"
    if query_module.exists():
        value["source_hashes"]["ap_eye/query_evidence.py"] = hashlib.sha256(query_module.read_bytes()).hexdigest()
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


def one(lab, case, route, repeat, output, mode="worker", *, max_llm_calls=DEFAULT_MAX_LLM_CALLS):
    validate_limit(max_llm_calls)
    run_id = secrets.token_hex(12)
    command = {"run_id": run_id, "case_id": case["case_id"], "case": {k: v for k, v in case.items() if k != "source_case"},
               "route": route, "repeat": repeat, "mode": mode, "approved": True, "caller_token": secrets.token_urlsafe(48),
               "config": configuration(case), "require_native_drain": True}
    if case["owner"] == case["reader"]:
        command["self_account"] = case["owner"]
    started = time.monotonic()
    duration = command["config"]["max_duration_seconds"]
    command["expires_at"] = time.time() + duration
    result = {"run_id": run_id, "case_id": case["case_id"], "route": route, "repeat": repeat, "mode": mode,
              "worker_started": False, "worker_completed": False}
    destination = output / f"{mode}-{repeat}-{case['case_id']}-{route}.json"
    if destination.exists():
        raise ValueError("Existing terminal result must not be overwritten")
    result["attempt"] = begin_attempt(output, result)
    try:
        preparation = isolation.prepare(lab, run_id, route, mode, max_llm_calls=max_llm_calls)
        remaining = int(duration - (time.monotonic() - started))
        if remaining < 1:
            raise TimeoutError("Preparation exhausted whole-run deadline")
        command["config"]["max_duration_seconds"] = remaining
    except BaseException as error:
        # No approval command has been submitted, so this attempted run sent no
        # target request. Keep startup failures in the frozen denominator.
        try:
            isolation.model_budget(lab, "close", run_id)
        except Exception:
            pass  # Budget may not have been created; no target approval exists yet.
        for role in (("akto-testing", "worker", "model") if mode == "worker" else ("akto-testing",)):
            isolation.remove_role(lab, role)
        result.update(failure="interrupted" if isinstance(error, KeyboardInterrupt) else type(error).__name__, failure_stage="preparation", verdict="보류", requests=0,
                      pair_complete=False, elapsed_seconds=round(time.monotonic() - started, 3),
                      target_receipts=[], activity=[], tool_calls={}, usage={"input_tokens": 0, "output_tokens": 0},
                      final={"run_id": run_id, "case_id": case["case_id"], "route": route,
                             "snapshot": {"status": "failed", "requests_sent": 0}, "verdict": "보류", "pair_complete": False,
                             "target_indexes": [], "events": [], "denials": [], "akto": None})
        output.mkdir(parents=True, exist_ok=True)
        save(destination, result)
        finish_attempt(output, result)
        print(json.dumps({k: result[k] for k in ("case_id", "route", "repeat", "failure", "failure_stage")}), flush=True)
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        return result
    preparation["seconds"] = round(time.monotonic() - started, 3)
    result["preparation"] = preparation
    activity = {"activity": []}
    interrupted = None
    try:
        lab.docker.write(lab.name("boundary"), "/runtime/route-command-" + run_id + ".json", json.dumps(command).encode())
        wait_for(lambda: lab.docker.read(lab.name("boundary"), "/work/route-ready-" + run_id + ".json"), "Run approval")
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
                while time.monotonic() - started < duration:
                    isolation.drain_native(lab, run_id)
                    budget = isolation.model_budget(lab, "snapshot", run_id)
                    if budget["limit_denials"]:
                        result["failure"] = "llm_call_budget_exceeded"
                        break
                    activity = worker(lab, "activity")
                    terminal = [r for r in activity["activity"] if r.get("kind") == "result" and r.get("worker", "").startswith("work#")]
                    if terminal:
                        result["worker_completed"] = not terminal[-1].get("is_error")
                        break
                    time.sleep(2)
                else:
                    result["failure"] = "total_time_budget_exceeded"
    except BaseException as error:
        interrupted = error if isinstance(error, (KeyboardInterrupt, SystemExit)) else None
        result["failure"] = "interrupted" if interrupted else type(error).__name__
        if str(error).startswith(("RuntimeError: ScopeWeaver API HTTP ", "Worker controller ")):
            result["failure_detail"] = str(error)
    finally:
        # Revoke target admission before a potentially slow Worker pause RPC.
        lab.docker.write(lab.name("boundary"), "/runtime/route-stop-" + run_id)
        try:
            budget = isolation.model_budget(lab, "close", run_id)
            if budget["limit_denials"]:
                result.setdefault("failure", "llm_call_budget_exceeded")
        except Exception:
            result.setdefault("failure", "llm_budget_control_failed")
        if result["worker_started"]:
            try:
                worker(lab, "pause")
                activity = worker(lab, "activity")
            except Exception:
                result["pause_failed"] = True
    final = wait_for(lambda: lab.docker.read(lab.name("boundary"), "/work/route-final-" + run_id + ".json"), "Run stopped")
    result["final"], result["activity"] = final, activity["activity"]
    teardown_started = time.monotonic()
    result["isolation"] = isolation.finish(lab, run_id, mode)
    if result["isolation"].get("llm_call_budget") is None:
        result.setdefault("failure", "llm_budget_evidence_unavailable")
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
    save(destination, result)
    finish_attempt(output, result)
    print(json.dumps({k: result[k] for k in ("case_id", "route", "repeat", "verdict", "requests", "elapsed_seconds", "worker_completed")}, ensure_ascii=False), flush=True)
    if interrupted:
        raise interrupted
    return result


def run(lab, output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    if "max_llm_calls" not in manifest.get("budgets", {}):
        raise ValueError("Historical manifests remain replayable; freeze a new schedule for budgeted live runs")
    max_llm_calls = validate_limit(manifest["budgets"]["max_llm_calls"])
    root = Path(__file__).resolve().parents[1]
    for path, digest in manifest["source_hashes"].items():
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != digest:
            raise ValueError("Frozen source changed: " + path)
    by_id = {c["case_id"]: c for c in manifest["cases"]}
    for row in manifest["schedule"]:
        dest = output / "runs" / f"{row['mode']}-{row['repeat']}-{row['case_id']}-{row['route']}.json"
        if dest.exists():
            continue
        try:
            one(lab, by_id[row["case_id"]], row["route"], row["repeat"], output / "runs", row["mode"], max_llm_calls=max_llm_calls)
        except BaseException as error:
            journal = attempt_path(output / "runs", row)
            if not dest.exists() and journal.exists():
                attempt = json.loads(journal.read_text(encoding="utf-8"))
                if attempt["state"] == "started":
                    finish_attempt(output / "runs", {**attempt,
                        "failure": "interrupted" if isinstance(error, KeyboardInterrupt) else type(error).__name__})
            # Incomplete teardown is a block-level failure, never permission to
            # start another run. Its missing evidence stays in the denominator.
            raise


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["freeze", "run", "preflight"])
    p.add_argument("--lab", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--route", choices=["R0", "R1", "R2", "R2S", "A", "D"], default="R0")
    p.add_argument("--mode", choices=["executor", "worker"], default="worker")
    p.add_argument("--case", default="C05")
    p.add_argument("--executor-cases", nargs="*", choices=list(GOLD), help="Default: all eight; pass no values to omit executor runs")
    p.add_argument("--worker-cases", nargs="*", choices=list(GOLD), help="Default: all eight; C05 reproduces the original case selection")
    p.add_argument("--executor-routes", nargs="+", choices=EXECUTOR_ROUTES)
    p.add_argument("--worker-routes", nargs="+", choices=WORKER_ROUTES)
    p.add_argument("--repetitions", type=int)
    p.add_argument("--seed", type=int)
    p.add_argument("--max-llm-calls", type=int, help="Shared per-run model call limit; default 10000 (time/turn/GET limits remain)")
    a = p.parse_args()
    options = {k: getattr(a, k) for k in ("executor_cases", "worker_cases", "executor_routes", "worker_routes", "repetitions", "seed", "max_llm_calls") if getattr(a, k) is not None}
    if a.action == "run" and options:
        p.error("run uses the frozen manifest; change options only when freezing a new schedule")
    if a.action != "freeze" and a.lab is None:
        p.error("--lab is required for run/preflight")
    if a.action == "preflight" and any(k != "max_llm_calls" for k in options):
        p.error("preflight uses --case/--route/--mode, not schedule options")
    if a.action == "freeze":
        freeze(a.output, lab=RoutesLab(Docker(True), a.lab) if a.lab else None, **options)
    else:
        lab = RoutesLab(Docker(True), a.lab)
        if a.action == "run":
            run(lab, a.output)
        else:
            if a.case not in GOLD or (a.mode == "worker" and a.route not in WORKER_ROUTES):
                p.error("Select a known case and a supported route for this mode")
            one(lab, next(c for c in expanded_cases() if c["case_id"] == a.case), a.route, 0, a.output, a.mode,
                max_llm_calls=a.max_llm_calls if a.max_llm_calls is not None else DEFAULT_MAX_LLM_CALLS)


if __name__ == "__main__":
    main()
