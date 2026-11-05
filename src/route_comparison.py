"""Host-only setup, metadata collection and reporting for issue #127."""

import argparse
import csv
import hashlib
import json
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from scopeweaver_lab.lab import Docker, save, wait_for
from scopeweaver_lab.routes_lab import RoutesLab


def collect(lab, output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    source = Path(__file__).resolve().parent
    normalized = {}
    for relative, expected in manifest["source_hashes"].items():
        raw = (source / relative).read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("Measured source changed: " + relative)
        normalized[relative] = {"measured_bytes_sha256": expected,
                                "lf_normalized_sha256": hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(),
                                "crlf_lines": raw.count(b"\r\n")}
    save(output / "source-normalization.json", normalized)
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in (output / "runs").glob("*.json")]
    if len(rows) != len(manifest["schedule"]):
        raise ValueError("Collect final metadata only after the entire frozen schedule")
    sql = """SELECT COALESCE(json_agg(x),'[]') FROM
      (SELECT id,ts,task_id,exploration_id,worker,model,latency_ms,input_tokens,output_tokens,
              cache_read,cache_write,reasoning_tokens,status FROM llm_usage ORDER BY id) x;"""
    if manifest.get("protocol") == "fresh-inference-and-native-executor-v2":
        usage = [u for row in rows for u in row.get("isolation", {}).get("llm_usage", [])]
        for row in rows:
            if any(u["task_id"] != row.get("worker", {}).get("task_id") for u in row.get("isolation", {}).get("llm_usage", [])):
                raise ValueError("Unattributed inference found in a per-run database")
    else:
        raw = lab.docker.text("exec", lab.name("database"), "psql", "-U", "postgres", "-d", "scopeweaver", "-At", "-c", sql)
        usage = json.loads(raw)
        task_ids = {r["worker"]["task_id"] for r in rows if r.get("worker")}
        if any(u["task_id"] not in task_ids for u in usage):
            raise ValueError("Unattributed inference found in this fresh measured lab")
    save(output / "llm-usage.json", usage)
    lifecycle_script = """var d=db.getSiblingDB('1000000');print(JSON.stringify({
      runs:d.testing_run.find({},{state:1}).toArray(),
      summaries:d.testing_run_result_summaries.find({},{testingRunId:1,state:1,startTimestamp:1,endTimestamp:1}).toArray()
    }))"""
    lifecycle = json.loads(lab.docker.text("exec", lab.name("mongo"), "mongosh", "--quiet", "--eval", lifecycle_script))
    lifecycle["observed_at"] = datetime.now(timezone.utc).isoformat()
    save(output / "native-lifecycle.json", lifecycle)
    script = "var d=db.getSiblingDB('1000000');print(JSON.stringify(d.yaml_templates.find({_id:{$in:['ADD_USER_ID','FUZZ_USER_ID','REPLACE_AUTH_TOKEN']}},{content:1}).toArray()))"
    templates = json.loads(lab.docker.text("exec", lab.name("mongo"), "mongosh", "--quiet", "--eval", script))
    hashes = {r["_id"]: hashlib.sha256(r["content"].encode()).hexdigest() for r in templates}
    if hashes != manifest["environment"]["templates"]:
        raise ValueError("Native templates drifted during measurement")
    save(output / "completion.json", {"completed_at": datetime.now(timezone.utc).isoformat(), "runs": len(rows),
                                       "native_templates_unchanged": True, "frozen_sources_unchanged": True,
                                       "llm_ledger_rows": len(usage)})


def monitor(lab, output):
    expected = len(json.loads((output / "manifest.json").read_text(encoding="utf-8"))["schedule"])
    roles = ("model", "worker", "akto-dashboard", "akto-testing", "mongo", "memos")
    destination = output / "resource-samples.jsonl"
    while True:
        active = set(lab.docker.text("ps", "--format", "{{.Names}}", "--filter", "label=ap-eye.scopeweaver-lab=" + lab.state["run_id"]).splitlines())
        names = {f"ape105-{lab.state['run_id']}-{r}": r for r in roles}
        selected = [n for n in names if n in active]
        result = lab.docker.run("stats", "--no-stream", "--format", "{{json .}}", *selected, check=False).stdout.decode()
        samples = [json.loads(line) for line in result.splitlines() if line.strip()]
        public = [{"role": names[r["Name"]], **{k: r[k] for k in ("CPUPerc", "MemUsage", "MemPerc", "PIDs")}} for r in samples]
        with destination.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "samples": public}) + "\n")
        if len(list((output / "runs").glob("*.json"))) >= expected:
            break
        time.sleep(30)
    print("Resource sampling complete")


def audit(row):
    """Join real tool outputs to the trusted per-run evidence and target receipts."""
    final = row["final"]
    isolated = row.get("isolation")
    if isolated and (not isolated["native_executor_absent"] or isolated["post_stop_target_requests"]
                     or row["mode"] == "worker" and not isolated.get("worker_and_model_absent")):
        return False, "cross_run_quiescence"
    if isolated and final.get("akto") and not final["akto"].get("native_process_drained"):
        return False, "native_tool_return_before_drain"
    indexes, receipts = final["target_indexes"], row["target_receipts"]
    receipt_map = dict(zip(indexes, receipts))
    if (len(indexes) != len(receipts) or len(receipt_map) != row["requests"]
            or len(set(indexes)) != len(indexes) or any(r["method"] != "GET" for r in receipt_map.values())):
        return False, "target_receipt_count_or_method"
    if final["run_id"] != row["run_id"] or final["case_id"] != row["case_id"] or final["route"] != row["route"]:
        return False, "run_identity"
    if row["route"] == "D":
        configured = row.get("configured", {})
        findings = configured.get("findings", [])
        ok = (configured.get("requests_sent") == len(receipt_map) and len(findings) == 1
              and findings[0]["verdict"] == row["verdict"] and len(findings[0]["evidence"]) == len(receipt_map)
              and all(r["path"] == findings[0]["path"] for r in receipts))
        return ok, "configured_transport"
    if final["snapshot"]["requests_sent"] != row["requests"] or final["verdict"] != row["verdict"]:
        return False, "terminal_result"
    events = final["events"]
    used = [i for e in events for i in e["target_indexes"]]
    if len(used) != len(set(used)) or set(used) != set(receipt_map):
        return False, "event_receipt_join"
    if row.get("controlled"):
        calls = row["controlled"]["calls"]
        outputs = [(c["tool"], c["selection"], c["result"].get("output"), c["result"].get("is_error")) for c in calls]
    elif row.get("worker_started"):
        activity = row["activity"]
        calls = [r for r in activity if r.get("kind") == "tool_use" and r.get("tool") in {"ap_eye_get_read", "ap_eye_akto_check"}]
        results = [r for r in activity if r.get("kind") == "tool_result" and r.get("tool") in {"ap_eye_get_read", "ap_eye_akto_check"}]
        outputs = []
        for call in calls:
            match = [r for r in results if r["tool_use_id"] == call["tool_use_id"] and r.get("worker") == call.get("worker")
                     and r.get("intent_id") == call.get("intent_id") and r["seq"] > call["seq"]]
            if len(match) != 1:
                return False, "worker_call_result_join"
            outputs.append((call["tool"], json.loads(call["detail"]), match[0]["detail"], match[0].get("is_error")))
        if not row.get("worker_completed"):
            return False, "worker_not_complete"
        last_tool = max((r["seq"] for r in results), default=-1)
        if not any(r.get("kind") == "result" and r.get("worker", "").startswith("work#") and not r.get("is_error")
                   and r["seq"] > last_tool for r in activity):
            return False, "worker_did_not_consume_results"
    else:
        outputs = []  # Akto-only and conclusive R2 have no Worker tool calls.
    joined = set()
    for tool, selection, output, error in outputs:
        if error or not output:
            return False, "tool_error"
        wrapper = json.loads(output)
        if wrapper["status"] != 200:
            return False, "adapter_denial"
        value = json.loads(wrapper["body"])
        if tool == "ap_eye_get_read":
            rid = value["execution"]["request_id"]
            matches = [e for e in events if e["request_id"] == rid and e["selection"] == selection and e["envelope"] == value]
            if len(matches) != 1 or value["execution"]["run_id"] != row["run_id"]:
                return False, "get_result_event_join"
            joined.add(rid)
        elif value.get("run_id") != row["run_id"] or value.get("akto_run_id") != (final.get("akto") or {}).get("akto_run_id"):
            return False, "native_run_join"
    if any(e["source"] == "worker_get" and e["request_id"] not in joined for e in events):
        return False, "unmatched_worker_get"
    return True, "joined"


def report(output):
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    cases = {c["case_id"]: c for c in manifest["cases"]}
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((output / "runs").glob("*.json"))]
    identity = lambda r: (r["mode"], r["repeat"], r["case_id"], r["route"])
    planned = Counter(identity(r) for r in manifest["schedule"])
    observed = Counter(identity(r) for r in rows)
    if observed - planned or len({r["run_id"] for r in rows}) != len(rows):
        raise ValueError("Unexpected or duplicated measurement identity")
    target_indexes = [i for r in rows for i in r["final"]["target_indexes"]]
    if len(set(target_indexes)) != len(target_indexes):
        raise ValueError("Target receipt assigned to multiple runs")
    usage_path = output / "llm-usage.json"
    ledger = json.loads(usage_path.read_text(encoding="utf-8")) if usage_path.exists() else []
    records = []
    for r in rows:
        ok, reason = audit(r)
        task_id = r.get("worker", {}).get("task_id")
        calls = [u for u in ledger if (u.get("run_id") == r["run_id"] if "run_id" in u else u["task_id"] == task_id)] if task_id else []
        case = cases[r["case_id"]]
        raw = r["final"].get("akto") or {}
        expected_path = case["path"]
        if any(x["path"] != expected_path for x in r["target_receipts"]):
            ok, reason = False, "target_path_outside_case"
        akto_invoked = raw.get("akto_run_id") is not None
        record = {"case_id": r["case_id"], "source_case_id": case["source_case"], "mode": r["mode"], "route": r["route"],
                  "repeat": r["repeat"], "정답": manifest["gold"][r["case_id"]],
                  "정답종류": "contract_hold_control" if r["case_id"] in {"C07", "C08"} else "application_label",
                  "요청자": case["reader"], "요청": "GET " + case["path"], "판정(strict)": r["verdict"],
                  "상태": r.get("failure", "completed"), "증거연결": ok, "연결결과": reason,
                  "근거쌍완료": r["pair_complete"], "Worker시작": r["worker_started"], "Worker완료": r["worker_completed"],
                  "준비(초)": r.get("preparation", {}).get("seconds", 0),
                  "종료(초)": r.get("isolation", {}).get("seconds", 0),
                  "강제 종료 직전 활성 모델": r.get("isolation", {}).get("model_active_slots_before_forced_stop", 0),
                  "요청 수": r["requests"], "차단": len(r["final"]["denials"]), "시간(초)": r["elapsed_seconds"],
                  "Akto 원본": raw.get("stage", "NOT_INVOKED"), "Akto 범위제약": bool(r["final"]["denials"]),
                  "Akto 실행": akto_invoked, "Akto 미호출 중 차단": bool(r["final"]["denials"]) and not akto_invoked,
                  "LLM 호출": len(calls), "입력 토큰": sum(x["input_tokens"] for x in calls),
                  "출력 토큰": sum(x["output_tokens"] for x in calls), "LLM 오류 호출": sum(x["status"] != "ok" for x in calls),
                  "LLM 누적 시간(초)": round(sum(x["latency_ms"] for x in calls) / 1000, 3),
                  "기록된 Akto 단계(초)": raw.get("seconds", 0),
                  "task_id": task_id or "", "run_id": r["run_id"]}
        records.append(record)
    with (output / "results.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    groups = defaultdict(list)
    for r in records:
        groups[(r["mode"], r["route"])].append(r)
    stats = []
    for (mode, route), rs in sorted(groups.items()):
        times = [r["시간(초)"] for r in rs]
        stats.append({"mode": mode, "route": route, "runs": len(rs),
                      "verdict_counts": dict(Counter(r["판정(strict)"] for r in rs)),
                      "confirmed_bola": sum(r["정답"] == r["판정(strict)"] == "BOLA" and r["증거연결"] for r in rs),
                      "bola_denominator": sum(r["정답"] == "BOLA" for r in rs),
                      "false_bola": sum(r["정답"] == "정상" and r["판정(strict)"] == "BOLA" for r in rs),
                      "normal_denominator": sum(r["정답"] == "정상" for r in rs),
                      "median_seconds": statistics.median(times), "min_seconds": min(times), "max_seconds": max(times),
                      "requests_total": sum(r["요청 수"] for r in rs), "requests_range": [min(r["요청 수"] for r in rs), max(r["요청 수"] for r in rs)],
                      "blocked_attempts": sum(r["차단"] for r in rs), "trace_failures": sum(not r["증거연결"] for r in rs),
                      "denials_without_native_run": sum(r["차단"] for r in rs if r["Akto 미호출 중 차단"]),
                      "native_runs": sum(r["Akto 실행"] for r in rs),
                      "execution_failures": sum(r["상태"] != "completed" for r in rs),
                      "incomplete_pairs": sum(not r["근거쌍완료"] for r in rs),
                      "incomplete_workers": sum(r["Worker시작"] and not r["Worker완료"] for r in rs),
                      "native_failures": sum(r["Akto 원본"] == "FAILED" for r in rs),
                      "native_stages": dict(Counter(r["Akto 원본"] for r in rs)),
                      "verdict_consistency": all(len({r["판정(strict)"] for r in rs if r["case_id"] == cid}) == 1
                                                 for cid in {r["case_id"] for r in rs}),
                      "llm_calls": sum(r["LLM 호출"] for r in rs), "input_tokens": sum(r["입력 토큰"] for r in rs),
                      "output_tokens": sum(r["출력 토큰"] for r in rs), "llm_error_calls": sum(r["LLM 오류 호출"] for r in rs),
                      "llm_calls_range": [min(r["LLM 호출"] for r in rs), max(r["LLM 호출"] for r in rs)],
                      "median_preparation_seconds": statistics.median(r["준비(초)"] for r in rs),
                      "median_teardown_seconds": statistics.median(r["종료(초)"] for r in rs),
                      "forced_model_stops_with_active_slot": sum(bool(r["강제 종료 직전 활성 모델"]) for r in rs),
                      "llm_latency_seconds": round(sum(r["LLM 누적 시간(초)"] for r in rs), 3)})
    save(output / "summary.json", {"expected_runs": len(manifest["schedule"]), "observed_runs": len(rows),
                                   "complete_schedule": observed == planned, "llm_ledger_collected": usage_path.exists(),
                                   "groups": stats})
    print(json.dumps(stats, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["bootstrap", "validate", "collect", "monitor", "report"])
    parser.add_argument("--lab", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--templates", type=Path, default=Path("../docs/akto/route-comparison-127/stock-templates.json"))
    args = parser.parse_args()
    if args.action == "report":
        report(args.output)
        return
    lab = RoutesLab(Docker(True), args.lab)
    if args.action == "bootstrap":
        code = "from scopeweaver_lab.service import request;s,b,h=request(8080,'GET','/');assert s==200"
        wait_for(lambda: lab.docker.execute(lab.name("akto-link"), code, check=False).returncode == 0, "Akto dashboard", seconds=90)
        lab.bootstrap_akto(args.templates)
    elif args.action == "validate":
        from scopeweaver_lab.routes_validate import validate
        validate(lab, args.output)
    else:
        {"collect": collect, "monitor": monitor}[args.action](lab, args.output)


if __name__ == "__main__":
    main()
