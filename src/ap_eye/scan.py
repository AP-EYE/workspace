"""Configured read-BOLA scans. CLI execution requires the explicit --approve flag."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path

from .guard import ScanBoundary
from .targets import API, TargetConfig, identifier, load_config
from .verdict import judge_read


def _select(value: object, pointer: str) -> object:
    for token in pointer.split("/")[1:] if pointer else []:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            value = value[token]
        elif isinstance(value, list) and token.isdigit() and str(int(token)) == token:
            value = value[int(token)]
        else:
            raise ValueError("Selector does not identify a value")
    return value


def interpret_response(response: dict, api: API, object_id: str | int) -> dict:
    """Keep only a unique matching object and owner, never raw API content.

    An absent object in a list is HOLD, not proof of denial: the list can be
    paginated, filtered or incomplete. A matching object is sufficient exposure
    evidence even when other pages are not fetched.
    """
    result = {**response, "body": None}
    if response["status"] != 200 or response["error"]:
        return result
    try:
        items = _select(response["body"], api.items_pointer)
        items = [items] if isinstance(items, dict) else items
        if not isinstance(items, list):
            raise ValueError("Expected an object or list")
        matches = []
        for item in items:
            candidate_id = _select(item, api.id_pointer)
            if identifier(candidate_id) == identifier(object_id):
                matches.append({"id": candidate_id, "owner": identifier(_select(item, api.owner_pointer))})
        if len(matches) == 1:
            result["body"] = matches[0]
        else:
            result["error"] = "object_missing" if not matches else "ambiguous_object"
    except (KeyError, IndexError, TypeError, ValueError):
        result["error"] = "response_mapping_failed"
    return result


def scan_target(config: TargetConfig, *, approved: bool = False,
                environ: Mapping[str, str] | None = None) -> dict:
    boundary = ScanBoundary(config, approved=approved, environ=environ)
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
                findings.append({
                    "api_id": api.api_id, "api_key": api.key, "path": api.request_path(obj.object_id),
                    "record_id": obj.object_id, "verdict": verdict, "reason": reason, "access_policy": policy,
                    "evidence": [{"account": row["account"], "status": row["status"],
                                  "record_id": row["body"]["id"] if row["body"] else None,
                                  "owner": row["body"]["owner"] if row["body"] else None,
                                  "error": row["error"]} for row in (owner, other)],
                })
    scope = [f"대상: {config.base_url}",
             "허용 API: " + ", ".join(api.api_id for api in config.apis),
             "계정: " + ", ".join(account.name for account in config.accounts),
             f"한도: GET 최대 {config.max_requests}회, {config.max_duration_seconds}초"]
    return boundary.redact({
        "api_id": config.apis[0].api_id if len(config.apis) == 1 else "configured read APIs",
        "target": config.name, "findings": findings, "authorized_scope": "; ".join(scope),
        "scope_lines": scope, "requests_sent": boundary.requests_sent,
        "engine": "deterministic evidence check; no LLM was invoked",
    })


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
