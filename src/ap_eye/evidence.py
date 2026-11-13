"""Shared read evidence; no network access, authorization or BOLA verdicts here."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import math
import hashlib
import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .query_evidence import QueryKeys

from .targets import API, Account, TargetConfig, identifier


LEGACY_EVIDENCE_VERSION = 1
EVIDENCE_VERSION = 3
EXTRACTOR_VERSION = "json-pointer/3"
CONTEXT_VERSION = 4
MAPPING_VERSION = 2
RUNTIME_VERSION = "configured/6"

# Fixed codes only: exception messages can contain URLs, bodies or credentials.
_FAILURE_REASONS = {
    "adapter": frozenset({"transport_error", "timeout", "unavailable", "invalid_response"}),
    "guard": frozenset({"approval_required", "method_not_allowed", "target_out_of_scope",
                        "account_not_approved", "request_budget_exceeded", "time_budget_exceeded"}),
}
_NON_TARGET_ERRORS = frozenset(f"{source}_{reason}" for source, reasons in _FAILURE_REASONS.items()
                             for reason in reasons)
_RESPONSE_ERRORS = frozenset({"redirect_blocked", "response_too_large", "invalid_json",
                              "time_budget_exceeded", "transport_error", "object_missing",
                              "ambiguous_object", "response_mapping_failed"}) | _NON_TARGET_ERRORS


def failure_response(account: Account, *, source: str, reason: str) -> dict:
    """Represent an adapter failure or pre-request guard denial, never target 403.

    Resolve account from the approved TargetConfig. This helper records an outcome;
    it does not authorize a request or catch/replace ScanBoundary's exceptions.
    """
    if source not in _FAILURE_REASONS or reason not in _FAILURE_REASONS[source]:
        raise ValueError("Unknown failure source or reason")
    return {"account": account.name, "status": None, "body": None, "error": f"{source}_{reason}"}


def _response_fields(response: Mapping) -> dict:
    """Validate the transport envelope and discard all unrecognized fields."""
    if not isinstance(response, Mapping) or not {"account", "status", "body", "error"} <= response.keys():
        raise ValueError("Incomplete response envelope")
    account, status, error = response["account"], response["status"], response["error"]
    if not isinstance(account, str) or not account:
        raise ValueError("Invalid response account")
    if status is not None and (type(status) is not int or not 100 <= status <= 599):
        raise ValueError("Invalid target HTTP status")
    if error is not None and (not isinstance(error, str) or error not in _RESPONSE_ERRORS):
        raise ValueError("Unknown response error code")
    if status is None and error is None:
        raise ValueError("Missing target status requires an error")
    if error in _NON_TARGET_ERRORS and status is not None:
        raise ValueError("Non-target failures cannot have a target HTTP status")
    return {"account": account, "status": status, "body": None, "error": error}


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
    paginated, filtered or incomplete. Preserve the returned ID's original type;
    compare IDs using targets.identifier, not Python's bool/float equality.
    This internal result still needs serialize_evidence before publication.
    """
    result = _response_fields(response)
    if result["status"] != 200 or result["error"]:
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


def serialize_evidence(response: dict, *, account: Account, redact: Callable[[dict], dict]) -> dict:
    """Publish the legacy v1 five fields, bound to the selected approved account.

    Pass an interpreted response and the existing run's ScanBoundary.redact.
    Never pass this internal response (or a raw body) directly to a model/report.
    Account mismatches and malformed envelopes fail closed without echoing input.
    """
    result = _response_fields(response)
    if result["account"] != account.name:
        raise ValueError("Response account does not match the approved account")
    record_id = owner = None
    if result["status"] == 200 and result["error"] is None:
        body = response["body"]
        if not isinstance(body, dict) or not {"id", "owner"} <= body.keys():
            raise ValueError("Expected an interpreted response body")
        identifier(body["id"])
        record_id, owner = body["id"], identifier(body["owner"])
    public = redact({"account": account.name, "record_id": record_id, "owner": owner})
    # Status and the validated fixed error code cannot contain reflected data.
    return {"account": public["account"], "status": result["status"],
            "record_id": public["record_id"], "owner": public["owner"], "error": result["error"]}


def json_type(value: object) -> str | None:
    """JSON scalar type, without bool/int coercion or non-finite numbers."""
    if value is None:
        return "null"
    if type(value) is str:
        return "string"
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is float and math.isfinite(value):
        return "number"
    return None


def valid_timestamp(value: object) -> bool:
    if not isinstance(value, str) or len(value) > 40:
        return False
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is not None
    except ValueError:
        return False


def _extract(item: object, pointer: str | None, *, is_identifier: bool = False) -> dict:
    if pointer is None:
        return {"state": "not_configured", "value": None}
    try:
        value = _select(item, pointer)
    except (KeyError, IndexError):
        return {"state": "missing", "value": None}
    except (TypeError, ValueError):
        return {"state": "invalid_type", "value": None}
    if value is None:
        return {"state": "null", "value": None}
    try:
        if is_identifier:
            identifier(value)
        elif json_type(value) is None or (isinstance(value, str) and len(value) > 256):
            raise ValueError()
    except ValueError:
        return {"state": "invalid_type", "value": None}
    return {"state": "value", "value": value}


def interpret_response_v2(response: dict, api: API, object_id: str | int, *, observed_at: str) -> dict:
    """Extract only selected scalars. Time is supplied at the request outcome, not on replay.

    The body remains compatible with judge_read; v2 preserves the observed owner
    type as well as the ID and visibility types. Unsupported or absent visibility
    does not invalidate the existing owner/ID-only verdict path.
    """
    result = _response_fields(response)
    identifier(object_id)
    if not valid_timestamp(observed_at):
        raise ValueError("A timezone-aware observation time is required")
    result["observed_at"] = observed_at
    result["extracted"] = {key: {"state": "not_observed", "value": None}
                           for key in ("record_id", "owner", "visibility")}
    if result["status"] != 200 or result["error"]:
        return result
    try:
        items = _select(response["body"], api.items_pointer)
        items = [items] if isinstance(items, dict) else items
        if not isinstance(items, list):
            raise ValueError()
        matches = []
        for item in items:
            candidate = _extract(item, api.id_pointer, is_identifier=True)
            # A malformed list entry can hide another match: do not claim uniqueness.
            if candidate["state"] != "value":
                result["extracted"]["record_id"] = candidate
                raise ValueError()
            if identifier(candidate["value"]) == identifier(object_id):
                matches.append((item, candidate))
        if len(matches) != 1:
            result["error"] = "object_missing" if not matches else "ambiguous_object"
            return result
        item, candidate = matches[0]
        owner = _extract(item, api.owner_pointer, is_identifier=True)
        result["extracted"] = {"record_id": candidate, "owner": owner,
                               "visibility": _extract(item, api.visibility_pointer)}
        if owner["state"] == "value":
            result["body"] = {"id": candidate["value"], "owner": owner["value"]}
        else:
            result["error"] = "response_mapping_failed"
    except (KeyError, IndexError, TypeError, ValueError):
        result["error"] = "response_mapping_failed"
    return result


_EXTRACTION_STATES = frozenset({"value", "null", "missing", "invalid_type", "not_configured",
                                "not_observed", "redacted", "legacy_uncollected"})


def serialize_evidence_v2(response: dict, *, account: Account, redact: Callable,
                          redact_value: Callable | None = None) -> dict:
    """Serialize v2 extraction only; never reconstruct missing fields from policy/config."""
    redact_value = redact if redact_value is None else redact_value
    result = _response_fields(response)
    if result["account"] != account.name:
        raise ValueError("Response account does not match the approved account")
    if not valid_timestamp(response.get("observed_at")):
        raise ValueError("Missing observation time")
    fields = response.get("extracted")
    if not isinstance(fields, dict) or set(fields) != {"record_id", "owner", "visibility"}:
        raise ValueError("Expected v2 extraction")
    row = {"account": redact(account.name), "status": result["status"], "error": result["error"],
           "observed_at": response["observed_at"], "extraction": {}}
    for key, field in fields.items():
        if not isinstance(field, dict) or set(field) != {"state", "value"}:
            raise ValueError("Invalid extraction field")
        state, value = field["state"], field["value"]
        if not isinstance(state, str) or state not in _EXTRACTION_STATES - {"redacted", "legacy_uncollected"}:
            raise ValueError("Invalid extraction state")
        if state == "value":
            if key != "visibility":
                identifier(value)
            elif json_type(value) in (None, "null") or (isinstance(value, str) and len(value) > 256):
                raise ValueError("Invalid visibility scalar")
            # Withhold changed scalars instead of letting a redaction marker become a policy value.
            if redact_value(str(value)) != str(value):
                state, value = "redacted", None
        elif value is not None:
            raise ValueError("Unavailable extraction cannot carry a value")
        row["extraction"][key] = state
        row[key] = ({"type": json_type(value), "value": value} if state in {"value", "null"}
                    else None) if key == "visibility" else value
    return read_evidence(row, evidence_version=2)


def read_evidence(row: dict, *, evidence_version: int) -> dict:
    """Validate each persisted version without inventing facts from newer schemas."""
    if not isinstance(row, dict) or type(evidence_version) is not int:
        raise ValueError("Invalid evidence")
    common = {"account", "status", "record_id", "owner", "error"}
    if evidence_version == 3:
        if set(row) != common | {"visibility", "observed_at", "extraction", "facts", "fields"}:
            raise ValueError("Invalid v3 evidence fields")
        core = read_evidence({k: v for k, v in row.items() if k not in {"facts", "fields"}}, evidence_version=2)
        for key, maximum in (("facts", 16), ("fields", 32)):
            entries = row[key]
            if not isinstance(entries, list) or len(entries) > maximum:
                raise ValueError("Invalid extended evidence")
            names = []
            for entry in entries:
                expected = {"name", "state", "type", "value"} if key == "facts" else {"name", "state", "type"}
                if not isinstance(entry, dict) or set(entry) != expected:
                    raise ValueError("Invalid extended field")
                if not isinstance(entry["name"], str) or not 1 <= len(entry["name"]) <= 1024:
                    raise ValueError("Invalid extended field name")
                names.append(entry["name"])
                state = entry["state"]
                states = {"value", "null", "missing", "invalid_type", "not_observed", "redacted", "limit_exceeded"}
                if not isinstance(state, str) or state not in states:
                    raise ValueError("Invalid extended field state")
                if core["status"] != 200 or core["error"] is not None:
                    if state != "not_observed":
                        raise ValueError("Unobserved extension cannot carry facts")
                if state in {"value", "null"}:
                    if key == "facts":
                        kind = extended_type(entry["value"])
                        if kind is None or kind != entry["type"] or not valid_fact(entry["value"], "identifier_list" if kind == "array" else "scalar"):
                            raise ValueError("Invalid typed fact")
                        if (state == "null") != (entry["value"] is None):
                            raise ValueError("Invalid null fact")
                    elif not isinstance(entry["type"], str) or entry["type"] not in {"string", "integer", "number", "boolean", "null", "array", "object"}:
                        raise ValueError("Invalid observed field type")
                    if (state == "null") != (entry["type"] == "null"):
                        raise ValueError("Invalid field type/state pair")
                elif entry["type"] is not None or (key == "facts" and entry["value"] is not None):
                    raise ValueError("Unavailable field cannot carry values or types")
            if len(set(names)) != len(names):
                raise ValueError("Duplicate extended field")
        # Copy through JSON so caller mutation cannot alias any stored list values.
        return {**core, "facts": json.loads(canonical(row["facts"])), "fields": json.loads(canonical(row["fields"]))}
    if evidence_version == LEGACY_EVIDENCE_VERSION:
        if set(row) != common:
            raise ValueError("Invalid legacy evidence")
        _response_fields({**row, "body": None})
        if row["status"] == 200 and row["error"] is None:
            # v1 masking may have expanded the old input length limit.
            if type(row["record_id"]) not in (str, int) or row["record_id"] == "" or not isinstance(row["owner"], str) or not row["owner"]:
                raise ValueError("Invalid legacy identifiers")
        elif row["record_id"] is not None or row["owner"] is not None:
            raise ValueError("Unobserved legacy identifiers")
        return {**row, "visibility": None, "observed_at": None,
                "extraction": {key: "legacy_uncollected" for key in ("record_id", "owner", "visibility")}}
    if evidence_version != 2 or set(row) != common | {"visibility", "observed_at", "extraction"}:
        raise ValueError("Unsupported evidence format")
    _response_fields({**row, "body": None})
    if not valid_timestamp(row["observed_at"]):
        raise ValueError("Invalid observation time")
    states = row["extraction"]
    if not isinstance(states, dict) or set(states) != {"record_id", "owner", "visibility"}:
        raise ValueError("Invalid extraction states")
    for key, state in states.items():
        if not isinstance(state, str) or state not in _EXTRACTION_STATES - {"legacy_uncollected"}:
            raise ValueError("Invalid extraction state")
        value = row[key]
        if key == "visibility" and state in {"value", "null"}:
            if not isinstance(value, dict) or set(value) != {"type", "value"}:
                raise ValueError("Invalid typed visibility")
            if value["type"] != json_type(value["value"]) or value["type"] is None:
                raise ValueError("Visibility type mismatch")
            value = value["value"]
            if (state == "null") != (value is None) or (isinstance(value, str) and len(value) > 256):
                raise ValueError("Invalid visibility value")
        elif state == "value":
            identifier(value)
        elif value is not None:
            raise ValueError("Unavailable extraction cannot carry a value")
        if (row["status"] != 200 or row["error"] not in (None, "response_mapping_failed")) and state != "not_observed":
            raise ValueError("Unobserved response cannot carry extracted fields")
    if row["status"] == 200 and row["error"] is None and any(states[k] not in {"value", "redacted"} for k in ("record_id", "owner")):
        raise ValueError("Successful evidence requires ID and owner")
    return {**row, "extraction": dict(states),
            "visibility": dict(row["visibility"]) if row["visibility"] is not None else None}


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def extended_type(value: object) -> str | None:
    if type(value) is list:
        return "array"
    if type(value) is dict:
        return "object"
    return json_type(value)


def valid_fact(value: object, kind: str) -> bool:
    if value is None:
        return True  # Preserve actual null; consumers must explicitly allow it.
    if kind == "scalar":
        return json_type(value) is not None and (not isinstance(value, str) or len(value) <= 256)
    try:
        if kind == "identifier":
            identifier(value)
            return True
        if kind == "identifier_list" and isinstance(value, list) and len(value) <= 128:
            for item in value:
                identifier(item)
            return True
    except ValueError:
        pass
    return False


def redact_fact(value: object, redact: Callable) -> object:
    if isinstance(value, list):
        return [redact_fact(v, redact) for v in value]
    if value is None:
        return None
    public = redact(str(value))
    return value if public == str(value) else public


def _mapped_field(item: object, pointer: str, *, name: str, kind: str | None) -> dict:
    result = {"name": name, "state": "not_observed", "type": None}
    if kind is not None:
        result["value"] = None
    try:
        value = _select(item, pointer)
    except (KeyError, IndexError):
        return {**result, "state": "missing"}
    except (TypeError, ValueError):
        return {**result, "state": "invalid_type"}
    if kind is not None:
        if (isinstance(value, list) and len(value) > 128) or (isinstance(value, str) and len(value) > 256):
            return {**result, "state": "limit_exceeded"}
        if not valid_fact(value, kind):
            return {**result, "state": "invalid_type"}
        result["value"] = value
    actual_type = extended_type(value)
    if actual_type is None:
        return {**result, "state": "invalid_type"}
    return {**result, "state": "null" if value is None else "value", "type": actual_type}


def interpret_response_v3(response: dict, api: API, object_id: str | int, *, observed_at: str) -> dict:
    result = interpret_response_v2(response, api, object_id, observed_at=observed_at)
    result["facts"] = [{"name": f.name, "state": "not_observed", "type": None, "value": None} for f in api.facts]
    result["fields"] = [{"name": name, "state": "not_observed", "type": None} for name, _ in api.fields]
    if result["status"] == 200 and result["error"] is None:
        items = _select(response["body"], api.items_pointer)
        items = [items] if isinstance(items, dict) else items
        # v2 has already verified uniqueness, IDs and the owner. Never select a different object.
        item = next(item for item in items if identifier(_select(item, api.id_pointer)) == identifier(object_id))
        result["facts"] = [_mapped_field(item, f.pointer, name=f.name, kind=f.kind) for f in api.facts]
        result["fields"] = [_mapped_field(item, pointer, name=name, kind=None) for name, pointer in api.fields]
    return result


def serialize_evidence_v3(response: dict, *, account: Account, redact: Callable,
                          redact_value: Callable | None = None) -> dict:
    redact_value = redact if redact_value is None else redact_value
    row = serialize_evidence_v2(response, account=account, redact=redact, redact_value=redact_value)
    for key in ("facts", "fields"):
        if key not in response:
            raise ValueError("Expected v3 extraction")
        row[key] = []
        for entry in response[key]:
            public = {**entry, "name": redact(entry["name"])}
            if key == "facts" and entry["state"] == "value" and redact_fact(entry["value"], redact_value) != entry["value"]:
                public.update(state="redacted", type=None, value=None)
            row[key].append(public)
    return read_evidence(row, evidence_version=3)


def capture_context(config: TargetConfig, *, redact: Callable, query_keys: QueryKeys | None = None,
                    query_key_id: str | None = None) -> dict:
    """A detached, secret-free snapshot. It does not assert authenticated identity."""
    # Legacy Worker bundles import v1 helpers without the configured-only module.
    from .query_evidence import QueryKeys
    def assertion(value):
        return {"value": value, "source": "operator_config" if value is not None else "not_recorded",
                "verification": "unverified"}

    content = {
        "target": {"name": config.name, "origin": config.base_url, "revision": config.target_revision},
        "accounts": [{"alias": a.name, "principal": assertion(a.principal), "role": assertion(a.role),
                      "tenant_id": assertion(a.tenant_id), "groups": assertion(list(a.groups) if a.groups is not None else None),
                      "assertion_ref": a.assertion_ref}
                     for a in config.accounts],
        "apis": [{"key": a.key, "api_id": a.api_id,
                  "query": [[key, value if key in a.public_query_keys else None] for key, value in a.query],
                  "query_proof": (query_keys or QueryKeys()).proof(config, a, key_id=query_key_id),
                  "mapping": {"items": a.items_pointer, "id": a.id_pointer, "owner": a.owner_pointer,
                              "visibility": a.visibility_pointer},
                  "facts": [{"name": f.name, "pointer": f.pointer, "kind": f.kind} for f in a.facts],
                  "fields": [{"name": name, "pointer": pointer} for name, pointer in a.fields],
                  "scope": {"object_type": a.object_type, "representation": a.representation,
                            "source": "operator_config"}} for a in config.apis],
    }
    # Redact data, never schema/version/source codes (short cookies can overlap them).
    data = {"target": redact(content["target"]),
            "accounts": [{"alias": redact(a["alias"]), "assertion_ref": redact(a["assertion_ref"]), **{
                key: {**a[key], "value": redact_fact(a[key]["value"], redact)} for key in ("principal", "role", "tenant_id", "groups")}}
                         for a in content["accounts"]],
            "apis": [{**redact({k: v for k, v in a.items() if k not in {"scope", "query_proof"}}),
                      "query_proof": a["query_proof"],
                      "scope": {**redact(a["scope"]), "source": "operator_config"}} for a in content["apis"]]}
    return {"version": CONTEXT_VERSION, "config_version": 1, "mapping_version": MAPPING_VERSION,
            "target_revision_source": "operator_config" if config.target_revision else "not_recorded",
            "redacted": data != content, **data,
            "limits": {"max_requests": config.max_requests, "max_duration_seconds": config.max_duration_seconds,
                       "timeout_seconds": config.timeout_seconds, "max_response_bytes": config.max_response_bytes}}


def evidence_digest(scan: dict) -> str:
    """Change detection for the public evidence bundle; not a signature/authenticity proof.

    Policy and old verdict are excluded so a new policy never replaces the source
    facts. Object and account selection remain bound to the same execution.
    """
    basis = {"execution": scan["execution"], "context": scan["context"],
             "findings": [{key: f[key] for key in ("api_key", "api_id", "record_id", "owner_account", "evidence")}
                          for f in scan["findings"]]}
    return hashlib.sha256(canonical(basis).encode("utf-8")).hexdigest()
