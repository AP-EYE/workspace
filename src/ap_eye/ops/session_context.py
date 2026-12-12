"""Resolve a queued analysis to its ES session after ingestion has committed."""
from ap_eye.collector.session import es_search, group_session
from ap_eye.model.stage2 import prepare_session_input
from ap_eye.screening.ownership import ANY_CONFIG, load_ownership_from_env

_FROM_ENV = object()


def enrich(prepared: dict, request_id: str, *, ownership=_FROM_ENV, evidence_config=ANY_CONFIG) -> dict:
    events = group_session(es_search(strict=True), request_id, through_anchor=True)
    if not any(event.get("anchor") and event.get("request_id") == request_id for event in events):
        raise LookupError("session anchor not yet available")
    resolved = load_ownership_from_env() if ownership is _FROM_ENV else ownership
    return prepare_session_input(
        {"status": "ok", "decision": prepared["first_stage_state"]},
        evidence=prepared["evidence"], events=events, ownership=resolved, evidence_config=evidence_config)
