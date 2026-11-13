"""Shared read evidence; no network access, authorization or BOLA verdicts here."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import math
import hashlib
import json

from .targets import API, Account, TargetConfig, identifier


LEGACY_EVIDENCE_VERSION = 1
EVIDENCE_VERSION = 2
EXTRACTOR_VERSION = "json-pointer/2"
CONTEXT_VERSION = 1
MAPPING_VERSION = 1
RUNTIME_VERSION = "configured/2"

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


def serialize_evidence_v2(response: dict, *, account: Account, redact: Callable[[dict], dict]) -> dict:
    """Serialize v2 extraction only; never reconstruct missing fields from policy/config."""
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
            if redact(str(value)) != str(value):
                state, value = "redacted", None
        elif value is not None:
            raise ValueError("Unavailable extraction cannot carry a value")
        row["extraction"][key] = state
        row[key] = ({"type": json_type(value), "value": value} if state in {"value", "null"}
                    else None) if key == "visibility" else value
    return read_evidence(row, evidence_version=EVIDENCE_VERSION)


def read_evidence(row: dict, *, evidence_version: int) -> dict:
    """Validate persisted rows. v1 is displayable, never upgraded into collected v2 facts."""
    if not isinstance(row, dict) or type(evidence_version) is not int:
        raise ValueError("Invalid evidence")
    common = {"account", "status", "record_id", "owner", "error"}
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
    if evidence_version != EVIDENCE_VERSION or set(row) != common | {"visibility", "observed_at", "extraction"}:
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


def capture_context(config: TargetConfig, *, redact: Callable) -> dict:
    """A detached, secret-free snapshot. It does not assert authenticated identity."""
    def assertion(value):
        return {"value": value, "source": "operator_config" if value is not None else "not_recorded",
                "verification": "unverified"}

    content = {
        "target": {"name": config.name, "origin": config.base_url, "revision": config.target_revision},
        "accounts": [{"alias": a.name, "principal": assertion(a.principal), "role": assertion(a.role)}
                     for a in config.accounts],
        "apis": [{"key": a.key, "api_id": a.api_id, "query": [list(pair) for pair in a.query],
                  "mapping": {"items": a.items_pointer, "id": a.id_pointer, "owner": a.owner_pointer,
                              "visibility": a.visibility_pointer}} for a in config.apis],
    }
    # Redact data, never schema/version/source codes (short cookies can overlap them).
    data = {"target": redact(content["target"]),
            "accounts": [{"alias": redact(a["alias"]), **{
                key: {**a[key], "value": redact(a[key]["value"])} for key in ("principal", "role")}}
                         for a in content["accounts"]],
            "apis": redact(content["apis"])}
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
