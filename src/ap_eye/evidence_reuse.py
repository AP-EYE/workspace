"""Offline historical-evidence compatibility, never policy adoption or a BOLA verdict.

Consumers supply the context required by their policy, not today's TargetConfig.
No network, credential resolution, migration or automatic rescan occurs here.
"""
from __future__ import annotations

from datetime import datetime
import hmac

from .evidence import (EVIDENCE_VERSION, EXTRACTOR_VERSION, CONTEXT_VERSION, MAPPING_VERSION,
                       RUNTIME_VERSION, canonical, evidence_digest, json_type, read_evidence, valid_timestamp,
                       extended_type, valid_fact)
from .targets import identifier, _pointer, parse_fact_mappings, parse_presence_mappings
from .query_evidence import valid_query_proof

def _context_valid(context: object, evidence_version: int, runtime: str) -> bool:
    if not isinstance(context, dict) or set(context) != {
        "version", "config_version", "mapping_version", "target_revision_source", "redacted",
        "target", "accounts", "apis", "limits"
    }:
        return False
    context_version = {"configured/2": 1, "configured/3": 2, "configured/4": 3,
                       "configured/5": 4, "configured/6": 4, "artex/1": 4, "artex/2": 4}[runtime]
    mapping_version = 1 if evidence_version == 2 else MAPPING_VERSION
    for key, expected in (("version", context_version), ("config_version", 1), ("mapping_version", mapping_version)):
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
        if not isinstance(account, dict) or set(account) != ({"alias", "principal", "role"} | ({"tenant_id", "groups", "assertion_ref"} if evidence_version == 3 else set())):
            return False
        if not isinstance(account["alias"], str) or not account["alias"]:
            return False
        for key in (("principal", "role", "tenant_id", "groups") if evidence_version == 3 else ("principal", "role")):
            claim = account[key]
            if not isinstance(claim, dict) or set(claim) != {"value", "source", "verification"}:
                return False
            if key in ("principal", "role"):
                if claim["value"] is not None and (not isinstance(claim["value"], str) or not claim["value"]):
                    return False
            elif not valid_fact(claim["value"], "identifier_list" if key == "groups" else "identifier"):
                return False
            # This producer has no identity-verification mechanism. Do not accept a forged promotion.
            if claim["verification"] != "unverified" or claim["source"] != ("operator_config" if claim["value"] is not None else "not_recorded"):
                return False
        if evidence_version == 3 and account["assertion_ref"] is not None:
            if not isinstance(account["assertion_ref"], str) or not account["assertion_ref"]:
                return False
    if len({a["alias"] for a in accounts}) != len(accounts):
        return False
    for api in apis:
        if not isinstance(api, dict) or set(api) != ({"key", "api_id", "query", "mapping"} | ({"facts", "fields", "scope"} if evidence_version == 3 else set()) | ({"query_proof"} if context_version == 4 else set())):
            return False
        if any(not isinstance(api[k], str) or not api[k] for k in ("key", "api_id")):
            return False
        if not api["api_id"].startswith("GET /"):
            return False
        if not isinstance(api["query"], list) or any(not isinstance(p, list) or len(p) != 2 or
                not isinstance(p[0], str) or (p[1] is not None if context_version == 3 else
                    not (isinstance(p[1], str) or (context_version == 4 and p[1] is None))) for p in api["query"]):
            return False
        if len(api["query"]) > 20 or len({p[0] for p in api["query"]}) != len(api["query"]):
            return False
        if context_version == 4 and not valid_query_proof(api["query"], api["query_proof"]):
            return False
        mapping = api["mapping"]
        if not isinstance(mapping, dict) or set(mapping) != {"items", "id", "owner", "visibility"}:
            return False
        for key, value in mapping.items():
            if key == "visibility" and value is None:
                continue
            _pointer(value)
        if evidence_version == 3:
            if not isinstance(api["facts"], list) or not isinstance(api["fields"], list):
                return False
            fact_specs = {f["name"]: {"pointer": f["pointer"], "kind": f["kind"]} for f in api["facts"]
                          if isinstance(f, dict) and set(f) == {"name", "pointer", "kind"}}
            field_specs = {f["name"]: f["pointer"] for f in api["fields"]
                           if isinstance(f, dict) and set(f) == {"name", "pointer"}}
            if len(fact_specs) != len(api["facts"]) or len(field_specs) != len(api["fields"]):
                return False
            parse_fact_mappings(fact_specs)
            parse_presence_mappings(field_specs)
            scope = api["scope"]
            if not isinstance(scope, dict) or set(scope) != {"object_type", "representation", "source"} or scope["source"] != "operator_config":
                return False
            if any(scope[k] is not None and (not isinstance(scope[k], str) or not scope[k]) for k in ("object_type", "representation")):
                return False
    if len({a["key"] for a in apis}) != len(apis):
        return False
    limits = context["limits"]
    return (isinstance(limits, dict) and set(limits) == {"max_requests", "max_duration_seconds", "timeout_seconds", "max_response_bytes"}
            and all(type(v) is int and v > 0 for v in limits.values()))


def assess_reuse(scan: dict, *, expected_context: dict, api_key: str, object_id: str | int,
                 owner_account: str, reader_account: str, required_types: dict[str, list[str]] | None = None,
                 required_by_subject: dict[str, dict[str, list[str]]] | None = None,
                 required_account_attributes: dict[str, dict[str, list[str]]] | None = None,
                 require_roles: bool = True, require_verified_identity: bool = True,
                 temporal_scope: str = "historical") -> dict:
    """Check ONE owner/reader finding against an explicit historical-policy requirement.

    Legacy required_types applies to both successful 200 rows. New callers use
    required_by_subject to distinguish owner policy facts from reader access facts.
    403/404 reader rows are denial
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
        if (required_types is None) == (required_by_subject is None):
            return hold("invalid_requirements")
        if required_by_subject is None:
            required_by_subject = {"owner": required_types, "reader": required_types}
        if not isinstance(required_by_subject, dict) or set(required_by_subject) != {"owner", "reader"}:
            return hold("invalid_subject_requirements")
        for fields in required_by_subject.values():
            if not isinstance(fields, dict) or not {"record_id", "owner"} <= fields.keys():
                return hold("invalid_required_fields")
            for key, types in fields.items():
                if key in {"record_id", "owner"}:
                    allowed = {"string", "integer"}
                elif key == "visibility":
                    allowed = {"string", "integer", "boolean", "number", "null"}
                elif isinstance(key, str) and key.startswith(("facts.", "fields.")) and key.split(".", 1)[1]:
                    allowed = {"string", "integer", "boolean", "number", "null", "array"}
                    if key.startswith("fields."):
                        allowed.add("object")
                else:
                    return hold("unsupported_required_field")
                if not isinstance(types, list) or not types or any(not isinstance(t, str) or t not in allowed for t in types):
                    return hold("invalid_required_types")
        attributes = {} if required_account_attributes is None else required_account_attributes
        if not isinstance(attributes, dict) or attributes.keys() - {"owner", "reader"}:
            return hold("invalid_account_requirements")
        for fields in attributes.values():
            if not isinstance(fields, dict) or fields.keys() - {"tenant_id", "groups", "role"}:
                return hold("invalid_account_requirements")
            for key, types in fields.items():
                allowed = {"array"} if key == "groups" else ({"string"} if key == "role" else {"string", "integer"})
                if not isinstance(types, list) or not types or any(not isinstance(t, str) or t not in allowed for t in types):
                    return hold("invalid_account_requirements")
        execution = scan["execution"]
        version = execution["evidence_version"]
        if type(version) is not int or version not in (2, EVIDENCE_VERSION):
            return hold("legacy_or_unsupported_evidence_version")
        runtime = execution["runtime_version"]
        extractor = "json-pointer/2" if version == 2 else EXTRACTOR_VERSION
        if execution["extractor_version"] != extractor or runtime not in (("configured/2",) if version == 2 else ("configured/3", "configured/4", "configured/5", RUNTIME_VERSION, "artex/1", "artex/2")):
            return hold("unsupported_producer_version")
        configured = (runtime.startswith('configured/') and execution["scanner"] == "configured"
                      and execution["adapter_version"] is None and execution["llm_used"] is False)
        artex = (runtime in ('artex/1', 'artex/2') and execution['scanner'] == 'artex'
                 and execution['adapter_version'] == 'ops/1' and type(execution['llm_used']) is bool)
        if not (configured or artex):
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
        if not _context_valid(context, version, runtime) or not _context_valid(expected_context, version, runtime):
            return hold("missing_or_unsupported_context")
        if context["redacted"] or "[REDACTED]" in canonical({"execution": execution, "context": context}):
            return hold("redacted_context")
        if not context["target"]["revision"]:
            return hold("target_revision_not_recorded")
        # This is a context-4 guarantee shared by every supporting producer,
        # not just today's runtime. Two unavailable proofs cannot establish
        # equality of the protected values hidden behind null placeholders.
        if context["version"] == 4 and any(
                a["query_proof"]["state"] == "unavailable" for c in (context, expected_context)
                for a in c["apis"] if a["key"] == api_key):
            return hold("query_comparison_key_unavailable")
        if not hmac.compare_digest(canonical(context).encode("utf-8"), canonical(expected_context).encode("utf-8")):
            return hold("context_mismatch")
        if scan["evidence_digest"] != evidence_digest(scan):
            return hold("evidence_digest_mismatch")
        accounts = {a["alias"]: a for a in context["accounts"]}
        for subject, alias in (("owner", owner_account), ("reader", reader_account)):
            claim = accounts[alias]
            if claim["principal"]["value"] is None:
                return hold("principal_not_recorded")
            if require_roles and claim["role"]["value"] is None:
                return hold("role_not_recorded")
            for key, types in attributes.get(subject, {}).items():
                if key not in claim or claim[key]["value"] is None:
                    return hold("account_attribute_not_recorded")
                if extended_type(claim[key]["value"]) not in types:
                    return hold("account_attribute_type_mismatch")
            if require_verified_identity:
                return hold("identity_not_verified")
        if accounts[owner_account]["principal"]["value"] == accounts[reader_account]["principal"]["value"]:
            return hold("identities_not_distinct")
        api = next(a for a in context["apis"] if a["key"] == api_key)
        if runtime == "configured/4" and api["query"]:
            return hold("query_values_not_preserved")
        if "visibility" in required_by_subject["owner"] and api["mapping"]["visibility"] is None:
            return hold("visibility_not_configured")
        findings = [f for f in scan["findings"] if f["api_key"] == api_key
                    and canonical(f["record_id"]) == canonical(object_id) and f["owner_account"] == owner_account
                    and {r["account"] for r in f["evidence"]} == {owner_account, reader_account}]
        if len(findings) != 1 or findings[0]["api_id"] != api["api_id"]:
            return hold("finding_scope_mismatch")
        rows = [read_evidence(r, evidence_version=version) for r in findings[0]["evidence"]]
        if len(rows) != 2:
            return hold("ambiguous_account_evidence")
        times = []
        for row in rows:
            if version == 3:
                for key in ("facts", "fields"):
                    if {f["name"] for f in row[key]} != {f["name"] for f in api[key]}:
                        return hold("extended_mapping_mismatch")
                fact_map = {f["name"]: f for f in api["facts"]}
                for fact in row["facts"]:
                    if fact["state"] in {"value", "null"} and not valid_fact(fact["value"], fact_map[fact["name"]]["kind"]):
                        return hold("fact_mapping_type_mismatch")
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
            subject = "owner" if row["account"] == owner_account else "reader"
            for key, types in required_by_subject[subject].items():
                if key.startswith(("facts.", "fields.")):
                    collection, name = key.split(".", 1)
                    if version < 3:
                        return hold("extended_field_not_collected")
                    field = next((f for f in row[collection] if f["name"] == name), None)
                    if field is None:
                        return hold("extended_field_not_configured")
                    if field["state"] not in {"value", "null"}:
                        return hold("required_value_unavailable")
                    actual_type = field["type"]
                else:
                    if row["extraction"][key] not in {"value", "null"}:
                        return hold("required_value_unavailable")
                    value = row[key]["value"] if key == "visibility" else row[key]
                    actual_type = json_type(value)
                if actual_type not in types:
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
