"""Five-stage run: input -> API inventory -> traffic anomaly -> bounded active scan -> evidence/report.

Callers supply the inputs, the target to scan, the analyzers and the output folder; the local demo
(``src/platform_demo/run_demo.py``) is one such caller.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .analyzers import BASELINE_ANALYZER, DEFAULT_ANALYZER, Analyzer, build_input, run_analyzers
from .guard import MAX_SCAN_REQUESTS, SCOPE_METHODS, guarded_read
from .inventory import endpoint_inventory
from .verdict import judge_read


def anomaly_from_baseline(analyzer_input: dict, result: dict) -> dict:
    """Keep the dashboard's anomaly shape; values come from the baseline analyzer result."""
    if result["status"] != "ok":
        raise ValueError(f"Baseline analyzer {result['status']}: {result['error']}")
    return {
        "api_id": result["api_id"], "method": result["detail"]["method"],
        "features": analyzer_input["features"], "baseline_windows": analyzer_input["baseline_windows"],
        "baseline_window_count": result["detail"]["baseline_window_count"],
        "observed_window": analyzer_input["observed_window"], "score": result["score"],
        "threshold": result["threshold"], "anomalous": result["anomalous"],
        "meaning": "A traffic deviation; it does not establish an authorization flaw.",
    }


def analyze_behavior(traffic: dict, analyzers: list[Analyzer] | None = None) -> tuple[dict, list[dict]]:
    """Run the traffic stage; collected events use rules, legacy vectors retain 1-NN."""
    if traffic.get("input_kind") == "http-events-v1":
        results = run_analyzers(analyzers if analyzers is not None else [DEFAULT_ANALYZER], traffic)
        primary = results[0]
        detail = primary["detail"]
        return {"api_id": primary["api_id"], "status": primary["status"],
                "method": detail.get("method"), "actor": detail.get("actor"),
                "window_start": detail.get("start"), "signals": detail.get("signals", {}),
                "score": primary["score"], "threshold": primary["threshold"],
                "anomalous": primary["anomalous"], "error": primary["error"],
                "meaning": detail.get("meaning", "Traffic signal only; not an authorization verdict.")}, results
    analyzer_input = build_input(traffic)
    results = run_analyzers(analyzers if analyzers is not None else [BASELINE_ANALYZER], analyzer_input)
    return anomaly_from_baseline(analyzer_input, results[0]), results


def scan_local_target(server: ThreadingHTTPServer, api_id: str, access_policy: dict) -> dict:
    if api_id != "GET /api/records/{recordId}" or "GET" not in SCOPE_METHODS:
        raise ValueError("Target is outside the approved read-only scope")
    if server.server_address[0] != "127.0.0.1":
        raise ValueError("Only the loopback test target is permitted")
    plans = [(record_id, account) for record_id in (2, 3, 4) for account in ("bob", "alice")]
    if len(plans) > MAX_SCAN_REQUESTS:
        raise ValueError("Request budget exceeded")
    findings = []
    for record_id in (2, 3, 4):
        owner, other = [guarded_read(server, account, record_id) for account in ("bob", "alice")]
        policy = access_policy.get(str(record_id))
        verdict, reason = judge_read(record_id, owner, other, policy)
        findings.append({"record_id": record_id, "verdict": verdict, "reason": reason,
                         "access_policy": policy,
                         "evidence": [{"account": item["account"], "status": item["status"],
                                       "record_id": item["body"]["id"] if item["body"] else None,
                                       "owner": item["body"].get("owner") if item["body"] else None}
                                      for item in (owner, other)]})
    return {
        "api_id": api_id, "findings": findings,
        "authorized_scope": "127.0.0.1의 /api/records/{2,3,4}; GET만 허용; 가상 계정 2개; 최대 6회 요청",
        "engine": "deterministic evidence check; no LLM was invoked",
    }


def write_report(result: dict, output: Path, analyzer_notices: dict[str, str] | None = None) -> None:
    notices = analyzer_notices or {}
    output.mkdir(exist_ok=True)
    (output / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    anomaly = result["anomaly"]
    finding = result["active_scan"]
    lines = [
        "# AP-EYE 로컬 데모 보고서", "",
        f"생성 시각: {result['generated_at']}", "",
        "## 아키텍처 5단계", "",
        *[f"{stage['stage']}. {stage['name']}: `{stage['api_id']}`" for stage in result["flow"]],
        "",
        "## API 인벤토리", "",
        *[f"- `{item['api_id']}`: 명세 확인, 트래픽 관측 {'확인' if item['observed'] else '없음'}" for item in result["inventory"]],
        "", "## 트래픽 이상 징후", "",
        f"- 대상: `{anomaly['api_id']}`", f"- 기준선: 합성 정상 구간 {anomaly['baseline_window_count']}개",
        f"- 현재 호출 수와 서로 다른 객체 수: {anomaly['observed_window']}",
        f"- 거리 점수 {anomaly['score']}, 기준 {anomaly['threshold']}: {'이상' if anomaly['anomalous'] else '정상 범위'}",
        *[f"- 분석기 `{item['analyzer']}` {item['version']}: {item['status']}"
          + (f" (점수 {item['score']}, 기준 {item['threshold']})" if item["status"] == "ok" else f" ({item['error']})")
          + (f" · {notices[item['analyzer']]}" if item["analyzer"] in notices else "")
          for item in result.get("analyzers", [])],
        "- 이 경고만으로 인가 취약점을 확정하지 않습니다.", "", "## 허가된 로컬 능동 검사", "",
        f"- 범위: {finding['authorized_scope']}",
        *[f"- 객체 {case['record_id']}: {case['verdict']} — {case['reason']} "
          f"(정책: {case['access_policy'] or '미확인'}; bob HTTP {case['evidence'][0]['status']}, "
          f"alice HTTP {case['evidence'][1]['status']})" for case in finding["findings"]],
        "", "## 검증 범위", "",
        "합성 OpenAPI·트래픽과 의도적으로 취약하게 만든 로컬 테스트 API를 사용했습니다.",
    ]
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(*, spec: dict, traffic: dict, access_policy: dict, target: type[BaseHTTPRequestHandler],
        analyzers: list[Analyzer], output: Path, input_paths: dict[str, str],
        analyzer_notices: dict[str, str] | None = None,
        on_stage: Callable[[int], None] | None = None) -> dict:
    if on_stage:
        on_stage(1)
    inventory = endpoint_inventory(spec, traffic)
    if on_stage:
        on_stage(2)
    anomaly, analyzer_results = analyze_behavior(traffic, analyzers)
    if not any(item["api_id"] == anomaly["api_id"] and item["observed"] for item in inventory):
        raise ValueError("The observed API is not linked to the inventory")
    if on_stage:
        on_stage(3)
    server = ThreadingHTTPServer(("127.0.0.1", 0), target)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        finding = scan_local_target(server, anomaly["api_id"], access_policy)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)
    if on_stage:
        on_stage(4)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": input_paths,
        "inventory": inventory, "anomaly": anomaly, "analyzers": analyzer_results, "active_scan": finding,
        "flow": [
            {"stage": 1, "name": "입력", "api_id": anomaly["api_id"]},
            {"stage": 2, "name": "API 인벤토리", "api_id": anomaly["api_id"]},
            {"stage": 3, "name": "트래픽 이상 징후", "api_id": anomaly["api_id"]},
            {"stage": 4, "name": "허용된 능동 검사", "api_id": anomaly["api_id"]},
            {"stage": 5, "name": "근거·보고서", "api_id": anomaly["api_id"]},
        ],
        "limitations": ["synthetic local data", "no LLM invocation", "no production traffic"],
    }
    write_report(result, output, analyzer_notices)
    if on_stage:
        on_stage(5)
    print(f"APIs: {len(inventory)} | anomaly: {anomaly['anomalous']} | scan: {', '.join(case['verdict'] for case in finding['findings'])}")
    print(f"Report: {output / 'report.md'}")
    return result
