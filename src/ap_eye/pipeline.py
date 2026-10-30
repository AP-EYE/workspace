"""Five-stage run: input -> API inventory -> traffic anomaly -> bounded active scan -> evidence/report.

Callers supply the inputs, the target to scan, the analyzers and the output folder; the local demo
(``src/platform_demo/run_demo.py``) is one such caller.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .analyzers import BASELINE_ANALYZER, DEFAULT_ANALYZER, Analyzer, build_input, run_analyzers
from .inventory import endpoint_inventory
from .scan import scan_target
from .targets import TargetConfig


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


def write_report(result: dict, output: Path, analyzer_notices: dict[str, str] | None = None) -> None:
    notices = analyzer_notices or {}
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    anomaly = result["anomaly"]
    finding = result["active_scan"]
    external = result.get("mode") == "configured_scan"
    if external:
        lines = ["# AP-EYE 로컬 대상 검사 보고서", "", f"생성 시각: {result['generated_at']}", "",
                 "## 허가된 읽기 검사", "", f"- 범위: {finding['authorized_scope']}",
                 f"- 실제 요청 수: {finding['requests_sent']}", ""]
        for case in finding["findings"]:
            lines.extend([f"### {case['api_key']} / 객체 {case['record_id']}", "",
                          f"- GET {case['path']}", f"- {case['verdict']}: {case['reason']}",
                          f"- 정책: {case['access_policy'] or '미확인'}",
                          *[f"- {e['account']}: HTTP {e['status']}, 객체 {e['record_id']}, "
                            f"소유자 {e['owner']}, 오류 {e['error'] or '없음'}" for e in case["evidence"]], ""])
        lines.extend(["## 검증 범위", "", "운영자가 제공한 계정 신원과 접근 정책을 기준으로 로컬 테스트 앱을 조회했습니다.",
                      "트래픽 수집·이상 분석, Akto·ARTEX·LLM 실행 및 일반적인 탐지 성능 평가는 포함하지 않습니다."])
        (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return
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
          f"(정책: {case['access_policy'] or '미확인'}; {case['evidence'][0]['account']} HTTP {case['evidence'][0]['status']}, "
          f"{case['evidence'][1]['account']} HTTP {case['evidence'][1]['status']})" for case in finding["findings"]],
        "", "## 검증 범위", "",
        "합성 OpenAPI·트래픽과 의도적으로 취약하게 만든 로컬 테스트 API를 사용했습니다.",
    ]
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(*, spec: dict, traffic: dict, target_config: TargetConfig,
        analyzers: list[Analyzer], output: Path, input_paths: dict[str, str],
        analyzer_notices: dict[str, str] | None = None,
        approved: bool = False, environ: Mapping[str, str] | None = None,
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
    if any(api.api_id not in {row["api_id"] for row in inventory} for api in target_config.apis):
        raise ValueError("Configured scan API is not linked to the inventory")
    finding = scan_target(target_config, approved=approved, environ=environ)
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
