"""Run a fully local API inventory, anomaly, and read-only scan demonstration."""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from analyzers import BASELINE_ANALYZER, build_input, run_analyzers
from mock_analyzer import MOCK_ANALYZER, NAME as MOCK_NAME, NOTICE as MOCK_NOTICE


ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
OUTPUT = ROOT / "output"
SCOPE_METHODS = {"GET"}
MAX_SCAN_REQUESTS = 6


def load_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def endpoint_inventory(spec: dict, traffic: dict) -> list[dict]:
    inventory = []
    observed = traffic["sample_request"]
    for path, methods in spec["paths"].items():
        escaped_path = re.escape(path).replace(r"\{", "{").replace(r"\}", "}")
        pattern = "^" + re.sub(r"\{[^/{}]+\}", r"[^/]+", escaped_path) + "$"
        for method in methods:
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            matched = observed["method"].upper() == method.upper() and re.fullmatch(pattern, observed["path"]) is not None
            inventory.append({"api_id": f"{method.upper()} {path}", "source": ["openapi"] + (["traffic"] if matched else []), "observed": matched})
    return inventory


# The first analyzer feeds the dashboard anomaly view; the rest are shown side by side.
ANALYZERS = [BASELINE_ANALYZER, MOCK_ANALYZER]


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


def analyze_behavior(traffic: dict) -> tuple[dict, list[dict]]:
    """Run every connected analyzer through the common contract; the first one is the baseline."""
    analyzer_input = build_input(traffic)
    results = run_analyzers(ANALYZERS, analyzer_input)
    return anomaly_from_baseline(analyzer_input, results[0]), results


class LocalTarget(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        match = re.fullmatch(r"/api/records/(\d+)", self.path)
        if not match:
            self.send_error(404)
            return
        token = self.headers.get("Authorization", "")
        if token not in {"Bearer demo-alice", "Bearer demo-bob"}:
            self.send_error(401)
            return
        record_id = int(match.group(1))
        if record_id not in {2, 3, 4}:
            self.send_error(404)
            return
        if record_id == 3 and token != "Bearer demo-bob":
            self.send_error(403)
            return
        # 2 deliberately omits the owner check; 4 has no known visibility policy.
        owner = "bob" if record_id != 4 else None
        body = json.dumps({"id": record_id, "owner": owner, "value": "synthetic-only"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


def read_record(port: int, account: str, record_id: int) -> dict:
    url = f"http://127.0.0.1:{port}/api/records/{record_id}"
    request = Request(url, headers={"Authorization": f"Bearer demo-{account}"}, method="GET")
    try:
        with urlopen(request, timeout=3) as response:
            return {"account": account, "status": response.status, "body": json.loads(response.read())}
    except HTTPError as error:
        return {"account": account, "status": error.code, "body": None}


def guarded_read(server: ThreadingHTTPServer, account: str, record_id: int) -> dict:
    """Check the approved target and account at the request boundary."""
    if server.server_address[0] != "127.0.0.1" or record_id not in {2, 3, 4}:
        print("SCAN_GUARD_DENY reason=target_out_of_scope", flush=True)
        raise ValueError("Request is outside the approved local target")
    if account not in {"bob", "alice"}:
        print("SCAN_GUARD_DENY reason=account_not_approved", flush=True)
        raise ValueError("Unapproved test account")
    return read_record(server.server_port, account, record_id)


def judge_read(record_id: int, owner: dict, other: dict, policy: dict | None) -> tuple[str, str]:
    """Judge only when the requested object and its independent access policy agree."""
    if not policy or policy.get("owner") != "bob":
        return "보류", "객체의 소유·공개·공유 정책이 확인되지 않음"
    owner_body = owner["body"]
    if (owner["status"] != 200 or not isinstance(owner_body, dict)
            or owner_body.get("id") != record_id or owner_body.get("owner") != policy["owner"]):
        return "보류", "소유자 계정의 응답 객체가 요청·정책과 일치하지 않음"
    if other["status"] in {403, 404}:
        return "정상", "소유자는 조회하고 다른 계정의 조회는 차단됨"
    other_body = other["body"]
    if (other["status"] != 200 or not isinstance(other_body, dict)
            or other_body.get("id") != record_id or other_body.get("owner") != policy["owner"]):
        return "보류", "다른 계정의 응답 객체가 요청·정책과 일치하지 않음"
    visibility = policy.get("visibility")
    readers = policy.get("allowed_readers")
    if not isinstance(readers, list) or not all(isinstance(reader, str) for reader in readers):
        return "보류", "허용 계정 정책이 확인되지 않음"
    if visibility == "private" and "alice" not in readers:
        return "BOLA", "비공개 bob 소유 객체를 허용되지 않은 alice도 조회함"
    if visibility == "public" or (visibility == "shared" and "alice" in readers):
        return "정상", "공개·공유 정책에서 alice의 조회를 허용함"
    return "보류", "응답과 공개·공유 정책의 관계를 확인할 수 없음"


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


def write_report(result: dict) -> None:
    OUTPUT.mkdir(exist_ok=True)
    (OUTPUT / "report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
          + (f" · {MOCK_NOTICE}" if item["analyzer"] == MOCK_NAME else "")
          for item in result.get("analyzers", [])],
        "- 이 경고만으로 인가 취약점을 확정하지 않습니다.", "", "## 허가된 로컬 능동 검사", "",
        f"- 범위: {finding['authorized_scope']}",
        *[f"- 객체 {case['record_id']}: {case['verdict']} — {case['reason']} "
          f"(정책: {case['access_policy'] or '미확인'}; bob HTTP {case['evidence'][0]['status']}, "
          f"alice HTTP {case['evidence'][1]['status']})" for case in finding["findings"]],
        "", "## 검증 범위", "",
        "합성 OpenAPI·트래픽과 의도적으로 취약하게 만든 로컬 테스트 API를 사용했습니다.",
    ]
    (OUTPUT / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(on_stage: Callable[[int], None] | None = None) -> dict:
    spec = load_json("openapi.json")
    traffic = load_json("traffic.json")
    access_policy = load_json("access_policy.json")["records"]
    if on_stage:
        on_stage(1)
    inventory = endpoint_inventory(spec, traffic)
    if on_stage:
        on_stage(2)
    anomaly, analyzer_results = analyze_behavior(traffic)
    if not any(item["api_id"] == anomaly["api_id"] and item["observed"] for item in inventory):
        raise ValueError("The observed API is not linked to the inventory")
    if on_stage:
        on_stage(3)
    server = ThreadingHTTPServer(("127.0.0.1", 0), LocalTarget)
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
        "input": {"openapi": "fixtures/openapi.json", "traffic": "fixtures/traffic.json",
                  "access_policy": "fixtures/access_policy.json"},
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
    write_report(result)
    if on_stage:
        on_stage(5)
    print(f"APIs: {len(inventory)} | anomaly: {anomaly['anomalous']} | scan: {', '.join(case['verdict'] for case in finding['findings'])}")
    print(f"Report: {OUTPUT / 'report.md'}")
    return result


if __name__ == "__main__":
    main()
