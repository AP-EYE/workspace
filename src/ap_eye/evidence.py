"""Shared read evidence; no network access, authorization or BOLA verdicts here."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from .targets import API, Account, identifier


EVIDENCE_VERSION = 1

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
    """Publish the five existing fields, bound to the selected approved account.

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
