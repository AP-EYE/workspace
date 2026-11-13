"""Offline historical-evidence compatibility, never policy adoption or a BOLA verdict.

Consumers supply the context required by their policy, not today's TargetConfig.
No network, credential resolution, migration or automatic rescan occurs here.
"""
from __future__ import annotations

from datetime import datetime

from .evidence import (EVIDENCE_VERSION, EXTRACTOR_VERSION, CONTEXT_VERSION, MAPPING_VERSION,
                       RUNTIME_VERSION, canonical, evidence_digest, json_type, read_evidence, valid_timestamp)
from .targets import identifier, _pointer

def _context_valid(context: object) -> bool:
    if not isinstance(context, dict) or set(context) != {
        "version", "config_version", "mapping_version", "target_revision_source", "redacted",
        "target", "accounts", "apis", "limits"
    }:
        return False
    for key, expected in (("version", CONTEXT_VERSION), ("config_version", 1), ("mapping_version", MAPPING_VERSION)):
        if type(context[key]) is not int or context[key] != expected:
            return False
    if type(context["redacted"]) is not bool:
        return False
    target = context["target"]
    if not isinstance(target, dict) or set(target) != {"name", "origin", "revision"}:
        return False
    if any(not isinstance(target[k], str) or not target[k] for k in ("name", "origin")):
        return False
    if target["revision"] is not None and (not isinstance(target["revision"], str) or not target["revision"]):
        return False
    if context["target_revision_source"] != ("operator_config" if target["revision"] else "not_recorded"):
        return False
    accounts, apis = context["accounts"], context["apis"]
    if not isinstance(accounts, list) or not accounts or not isinstance(apis, list) or not apis:
        return False
    for account in accounts:
        if not isinstance(account, dict) or set(account) != {"alias", "principal", "role"}:
            return False
        if not isinstance(account["alias"], str) or not account["alias"]:
            return False
        for key in ("principal", "role"):
            claim = account[key]
            if not isinstance(claim, dict) or set(claim) != {"value", "source", "verification"}:
                return False
            if claim["value"] is not None and (not isinstance(claim["value"], str) or not claim["value"]):
                return False
            # This producer has no identity-verification mechanism. Do not accept a forged promotion.
            if claim["verification"] != "unverified" or claim["source"] != ("operator_config" if claim["value"] is not None else "not_recorded"):
                return False
    if len({a["alias"] for a in accounts}) != len(accounts):
        return False
    for api in apis:
        if not isinstance(api, dict) or set(api) != {"key", "api_id", "query", "mapping"}:
            return False
        if any(not isinstance(api[k], str) or not api[k] for k in ("key", "api_id")):
            return False
        if not api["api_id"].startswith("GET /"):
            return False
        if not isinstance(api["query"], list) or any(not isinstance(p, list) or len(p) != 2 or
                any(not isinstance(v, str) for v in p) for p in api["query"]):
            return False
        mapping = api["mapping"]
        if not isinstance(mapping, dict) or set(mapping) != {"items", "id", "owner", "visibility"}:
            return False
        for key, value in mapping.items():
            if key == "visibility" and value is None:
                continue
            _pointer(value)
    if len({a["key"] for a in apis}) != len(apis):
        return False
    limits = context["limits"]
    return (isinstance(limits, dict) and set(limits) == {"max_requests", "max_duration_seconds", "timeout_seconds", "max_response_bytes"}
            and all(type(v) is int and v > 0 for v in limits.values()))


def assess_reuse(scan: dict, *, expected_context: dict, api_key: str, object_id: str | int,
                 owner_account: str, reader_account: str, required_types: dict[str, list[str]],
                 require_roles: bool = True, require_verified_identity: bool = True,
                 temporal_scope: str = "historical") -> dict:
    """Check ONE owner/reader finding against an explicit historical-policy requirement.

    required_types applies to successful 200 rows; 403/404 reader rows are denial
    observations, so they need no invented object/visibility. Compatibility is not
    permission, policy coverage, a denial verdict, or an authenticated-identity check.
    The default requires verified identity, which this configured producer cannot provide.
    """
    def hold(reason, *, action="additional_evidence_or_approved_rescan"):
        return {"compatible": False, "verdict": "보류", "action": action, "reasons": [reason],
                "temporal_scope": "historical", "observed_at": []}

    try:
        identifier(object_id)
        if (type(require_roles) is not bool or type(require_verified_identity) is not bool
                or temporal_scope not in ("historical", "current")
                or any(not isinstance(v, str) or not v for v in (api_key, owner_account, reader_account))
                or owner_account == reader_account):
            return hold("invalid_requirements")
        if temporal_scope == "current":
            return hold("current_state_requires_new_observation", action="new_scan_requires_approval")
        if not isinstance(required_types, dict) or not {"record_id", "owner"} <= required_types.keys():
            return hold("invalid_required_fields")
        if required_types.keys() - {"record_id", "owner", "visibility"}:
            return hold("unsupported_required_field")
        for key, types in required_types.items():
            allowed = {"string", "integer"} if key != "visibility" else {"string", "integer", "boolean", "number", "null"}
            if not isinstance(types, list) or not types or any(not isinstance(t, str) or t not in allowed for t in types):
                return hold("invalid_required_types")
        execution = scan["execution"]
        if type(execution["evidence_version"]) is not int or execution["evidence_version"] != EVIDENCE_VERSION:
            return hold("legacy_or_unsupported_evidence_version")
        if execution["extractor_version"] != EXTRACTOR_VERSION or execution["runtime_version"] != RUNTIME_VERSION:
            return hold("unsupported_producer_version")
        if execution["scanner"] != "configured" or execution["adapter_version"] is not None or execution["llm_used"] is not False:
            return hold("unsupported_producer")
        if not isinstance(execution["run_id"], str) or not execution["run_id"]:
            return hold("missing_execution_reference")
        approval = execution["approval"]
        if not isinstance(approval, dict) or set(approval) != {"reference", "source", "approved_at", "approved_by"}:
            return hold("missing_approval_reference")
        if (not isinstance(approval["reference"], str) or not approval["reference"]
                or approval["source"] not in ("direct", "cli", "ops") or not valid_timestamp(approval["approved_at"])
                or (approval["source"] == "ops" and (not isinstance(approval["approved_by"], str) or not approval["approved_by"]))):
            return hold("invalid_approval_context")
        for key in ("started_at", "completed_at"):
            if not valid_timestamp(execution[key]):
                return hold("missing_execution_time")
        start, end = (datetime.fromisoformat(execution[k].replace("Z", "+00:00")) for k in ("started_at", "completed_at"))
        if start > end or datetime.fromisoformat(approval["approved_at"].replace("Z", "+00:00")) > start:
            return hold("invalid_execution_time")
        context = scan["context"]
        if not _context_valid(context) or not _context_valid(expected_context):
            return hold("missing_or_unsupported_context")
        if context["redacted"] or "[REDACTED]" in canonical({"execution": execution, "context": context}):
            return hold("redacted_context")
        if not context["target"]["revision"]:
            return hold("target_revision_not_recorded")
        if canonical(context) != canonical(expected_context):
            return hold("context_mismatch")
        if scan["evidence_digest"] != evidence_digest(scan):
            return hold("evidence_digest_mismatch")
        accounts = {a["alias"]: a for a in context["accounts"]}
        for alias in (owner_account, reader_account):
            claim = accounts[alias]
            if claim["principal"]["value"] is None:
                return hold("principal_not_recorded")
            if require_roles and claim["role"]["value"] is None:
                return hold("role_not_recorded")
            if require_verified_identity:
                return hold("identity_not_verified")
        if accounts[owner_account]["principal"]["value"] == accounts[reader_account]["principal"]["value"]:
            return hold("identities_not_distinct")
        api = next(a for a in context["apis"] if a["key"] == api_key)
        if "visibility" in required_types and api["mapping"]["visibility"] is None:
            return hold("visibility_not_configured")
        findings = [f for f in scan["findings"] if f["api_key"] == api_key
                    and canonical(f["record_id"]) == canonical(object_id) and f["owner_account"] == owner_account
                    and {r["account"] for r in f["evidence"]} == {owner_account, reader_account}]
        if len(findings) != 1 or findings[0]["api_id"] != api["api_id"]:
            return hold("finding_scope_mismatch")
        rows = [read_evidence(r, evidence_version=EVIDENCE_VERSION) for r in findings[0]["evidence"]]
        if len(rows) != 2:
            return hold("ambiguous_account_evidence")
        times = []
        for row in rows:
            observed = datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))
            if not start <= observed <= end:
                return hold("observation_outside_execution")
            times.append(row["observed_at"])
            if row["error"] is not None:
                return hold("response_error")
            if row["account"] == reader_account and row["status"] in (403, 404):
                continue
            if row["status"] != 200:
                return hold("insufficient_response_status")
            for key, types in required_types.items():
                if row["extraction"][key] not in {"value", "null"}:
                    return hold("required_value_unavailable")
                value = row[key]["value"] if key == "visibility" else row[key]
                if json_type(value) not in types:
                    return hold("required_type_mismatch")
            # Existing identifier normalization is explicit; requested object type was checked above.
            if identifier(row["record_id"]) != identifier(object_id):
                return hold("observed_object_mismatch")
            if identifier(row["owner"]) != accounts[owner_account]["principal"]["value"]:
                return hold("observed_owner_mismatch")
        return {"compatible": True, "verdict": None, "action": "reinterpret_historical",
                "reasons": [], "temporal_scope": "historical", "observed_at": times}
    except (KeyError, TypeError, ValueError, StopIteration, AttributeError, OverflowError, RecursionError):
        return hold("incomplete_or_malformed_evidence")
