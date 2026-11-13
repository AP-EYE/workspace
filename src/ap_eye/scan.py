"""Configured read-BOLA scans. CLI execution requires the explicit --approve flag."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from .evidence import EVIDENCE_VERSION, interpret_response, serialize_evidence
from .guard import ScanBoundary
from .targets import TargetConfig, load_config
from .verdict import judge_read


def scan_target(config: TargetConfig, *, approved: bool = False,
                environ: Mapping[str, str] | None = None, boundary: ScanBoundary | None = None) -> dict:
    boundary = boundary or ScanBoundary(config, approved=approved, environ=environ)
    findings = []
    for api in config.apis:
        for obj in api.objects:
            owner = interpret_response(boundary.read(api.key, obj.object_id, obj.owner_account), api, obj.object_id)
            policy = obj.policy.as_dict() if obj.policy else None
            for reader in obj.reader_accounts:
                other = interpret_response(boundary.read(api.key, obj.object_id, reader), api, obj.object_id)
                verdict, reason = judge_read(obj.object_id, owner, other, policy,
                                             owner_account=obj.owner_account, other_account=reader,
                                             owner_principal=config.account(obj.owner_account).principal,
                                             other_principal=config.account(reader).principal)
                finding = boundary.redact({
                    "api_id": api.api_id, "api_key": api.key, "path": api.request_path(obj.object_id),
                    "record_id": obj.object_id, "reason": reason, "access_policy": policy,
                })
                finding["verdict"] = verdict  # Fixed verdicts must retain their contract values.
                finding["evidence"] = [serialize_evidence(row, account=config.account(name), redact=boundary.redact)
                                       for row, name in ((owner, obj.owner_account), (other, reader))]
                findings.append(finding)
    scope = [f"대상: {config.base_url}",
             "허용 API: " + ", ".join(api.api_id for api in config.apis),
             "계정: " + ", ".join(account.name for account in config.accounts),
             f"한도: GET 최대 {config.max_requests}회, {config.max_duration_seconds}초"]
    result = boundary.redact({
        "api_id": config.apis[0].api_id if len(config.apis) == 1 else "configured read APIs",
        "target": config.name, "authorized_scope": "; ".join(scope),
        "scope_lines": scope, "requests_sent": boundary.requests_sent,
        "engine": "deterministic evidence check; no LLM was invoked",
    })
    # Findings are already public; do not redact their markers a second time.
    # Execution metadata is fixed by this path, not taken from target responses.
    result["findings"] = findings
    result["execution"] = {"evidence_version": EVIDENCE_VERSION, "scanner": "configured",
                           "adapter_version": None, "llm_used": False}
    return result


def run_configured(config: TargetConfig, output: Path, *, approved: bool = False,
                   environ: Mapping[str, str] | None = None) -> dict:
    from .pipeline import write_report

    active_scan = scan_target(config, approved=approved, environ=environ)
    result = {
        "mode": "configured_scan", "run_enabled": False,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input": {"target": config.name},
        "inventory": [{"api_id": api_id, "observed": False}
                      for api_id in dict.fromkeys(api.api_id for api in config.apis)],
        "anomaly": None, "analyzers": [], "active_scan": active_scan,
        "flow": [{"stage": i, "name": name, "api_id": active_scan["api_id"]}
                 for i, name in enumerate(("대상 설정", "허용 범위", "계정별 요청", "판정", "근거·보고서"), 1)],
        "limitations": ["local test target only", "operator-provided identity and access policy",
                        "no traffic collection or anomaly analysis", "no LLM invocation"],
    }
    write_report(result, output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path(".runtime/scan"))
    parser.add_argument("--approve", action="store_true", help="Approve exactly the configured GET scope")
    parser.add_argument("--serve", action="store_true", help="Show completed results in the read-only dashboard")
    parser.add_argument("--port", type=int, default=52174)
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        result = run_configured(config, args.output, approved=args.approve)
    except (ValueError, OSError) as error:
        parser.exit(2, f"Scan failed: {error}\n")
    print(f"Requests: {result['active_scan']['requests_sent']} | "
          + ", ".join(row["verdict"] for row in result["active_scan"]["findings"]))
    print(f"Report: {args.output / 'report.md'}")
    if args.serve:
        from .dashboard.server import serve
        serve(None, args.port, initial_state=result)


if __name__ == "__main__":
    main()
