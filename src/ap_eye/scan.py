"""Configured read-BOLA scans. CLI execution requires the explicit --approve flag."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from urllib.parse import unquote_plus

from .evidence import (EVIDENCE_VERSION, EXTRACTOR_VERSION, RUNTIME_VERSION, capture_context,
                       evidence_digest, interpret_response_v3, serialize_evidence_v3, valid_timestamp)
from .guard import ScanBoundary
from .targets import TargetConfig, load_config
from .verdict import judge_read
from .query_evidence import QueryKeys

_parse_timestamp = datetime.fromisoformat


def scan_target(config: TargetConfig, *, approved: bool = False,
                environ: Mapping[str, str] | None = None, run_id: str | None = None,
                approval_ref: str | None = None, approval_source: str = "direct",
                approved_by: str | None = None, approved_at: str | None = None,
                query_keys: QueryKeys | None = None, boundary: ScanBoundary | None = None) -> dict:
    boundary = boundary or ScanBoundary(config, approved=approved, environ=environ)
    if approval_source == "ops" and approved_at is None:
        raise ValueError("Ops approval acceptance time is required")
    query_keys = QueryKeys.from_environment() if query_keys is None else query_keys
    query_values = {value for api in config.apis for key, value in api.query
                    if value and key not in api.public_query_keys}
    redact = boundary.redact

    def redact_observation(value):
        # Query protection applies to observed values, not independently supplied
        # IDs, origin, mappings or execution references. Never replace '1' in '10'.
        if value in query_values:
            return "[REDACTED]"
        # A selected string can itself contain a URL. Inspect only its query
        # component (including percent encoding), never its host or path.
        query = value.partition("?")[2].split("#", 1)[0]
        decoded_query = unquote_plus(query)
        if query and any(secret in query or secret in decoded_query for secret in query_values):
            return "[REDACTED]"
        return redact(value)
    approved_at = datetime.now(timezone.utc).isoformat() if approved_at is None else approved_at
    run_id = uuid4().hex if run_id is None else run_id
    approval_ref = f"approval:{run_id}" if approval_ref is None else approval_ref
    if (not isinstance(run_id, str) or not 1 <= len(run_id) <= 128
            or not isinstance(approval_ref, str) or not 1 <= len(approval_ref) <= 256
            or approval_source not in {"direct", "cli", "ops"}
            or (approved_by is not None and (not isinstance(approved_by, str) or not approved_by))
            or (approval_source == "ops" and not approved_by)):
        raise ValueError("Invalid execution reference")
    started_at = datetime.now(timezone.utc).isoformat()
    if not valid_timestamp(approved_at) or _parse_timestamp(approved_at.replace("Z", "+00:00")) > _parse_timestamp(started_at):
        raise ValueError("Invalid approval acceptance time")
    execution_context = capture_context(config, redact=redact, query_keys=query_keys)

    def observe(api, obj, account):
        raw = boundary.read(api.key, obj.object_id, account)
        return interpret_response_v3(raw, api, obj.object_id,
                                     observed_at=datetime.now(timezone.utc).isoformat())

    findings = []
    for api in config.apis:
        for obj in api.objects:
            owner = observe(api, obj, obj.owner_account)
            policy = obj.policy.as_dict() if obj.policy else None
            for reader in obj.reader_accounts:
                other = observe(api, obj, reader)
                verdict, reason = judge_read(obj.object_id, owner, other, policy,
                                             owner_account=obj.owner_account, other_account=reader,
                                             owner_principal=config.account(obj.owner_account).principal,
                                             other_principal=config.account(reader).principal)
                finding = redact({
                    "api_id": api.api_id, "api_key": api.key, "path": api.request_path(obj.object_id).split("?", 1)[0],
                    "record_id": obj.object_id, "owner_account": obj.owner_account,
                    "reason": reason, "access_policy": policy,
                })
                finding["verdict"] = verdict  # Fixed verdicts must retain their contract values.
                finding["evidence"] = [serialize_evidence_v3(row, account=config.account(name), redact=redact,
                                                           redact_value=redact_observation)
                                       for row, name in ((owner, obj.owner_account), (other, reader))]
                findings.append(finding)
    scope = [f"대상: {config.base_url}",
             "허용 API: " + ", ".join(api.api_id for api in config.apis),
             "계정: " + ", ".join(account.name for account in config.accounts),
             f"한도: GET 최대 {config.max_requests}회, {config.max_duration_seconds}초"]
    result = redact({
        "api_id": config.apis[0].api_id if len(config.apis) == 1 else "configured read APIs",
        "target": config.name, "authorized_scope": "; ".join(scope),
        "scope_lines": scope, "requests_sent": boundary.requests_sent,
        "engine": "deterministic evidence check; no LLM was invoked",
    })
    # Findings are already public; do not redact their markers a second time.
    # Execution metadata is fixed by this path, not taken from target responses.
    result["findings"] = findings
    result["context"] = execution_context
    result["execution"] = {"evidence_version": EVIDENCE_VERSION, "scanner": "configured",
                           "adapter_version": None, "llm_used": False,
                           "extractor_version": EXTRACTOR_VERSION, "runtime_version": RUNTIME_VERSION,
                           "run_id": redact(run_id), "started_at": started_at,
                           "completed_at": datetime.now(timezone.utc).isoformat(),
                           "approval": {"reference": redact(approval_ref), "source": approval_source,
                                        "approved_at": approved_at, "approved_by": redact(approved_by)}}
    # Existing policy projection/judgment is retained, not the full #149 policy workflow.
    result["judgment"] = {"version": "read-bola/1", "policy_source": "operator_config",
                          "temporal_scope": "scan_observation"}
    result["evidence_digest"] = evidence_digest(result)
    return result


def run_configured(config: TargetConfig, output: Path, *, approved: bool = False,
                   environ: Mapping[str, str] | None = None, approval_source: str = "direct") -> dict:
    from .pipeline import write_report

    active_scan = scan_target(config, approved=approved, environ=environ, approval_source=approval_source)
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
        result = run_configured(config, args.output, approved=args.approve, approval_source="cli")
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
