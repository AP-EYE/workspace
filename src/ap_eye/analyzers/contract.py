"""Traffic analyzer contract (architecture: analyzer connector).

Every traffic analyzer receives the same input and returns the same result shape, so an
organization can plug in its own model next to the built-in baseline analyzer. The result
is an anomaly *signal* only. It never establishes an authorization flaw (BOLA).

Vector input (``AnalyzerInput``), for explicit organization ML adapters
    api_id            str            API the windows belong to, e.g. "GET /api/records/{recordId}"
    features          list[str]      feature names, same order as every window
    baseline_windows  list[list[n]]  normal-period windows (one row per window)
    observed_window   list[n]        current window to judge

    unit              "window" | "request" (optional; absent = window). A request-unit vector is ONE completed HTTP
                      request: ``features`` is exactly ``ml_request_adapter.ESTIMATOR_FEATURES`` (the 8 persisted
                      ``ap-eye.ml-request-features/2`` values with -1 -> 0, then the 8 ``*_was_missing`` indicators),
                      ``baseline_windows`` is empty and ``observed_window`` has 16 finite values. Request vectors never
                      carry actor/owner/record/token/path/timestamp values.

Event input (``http-events-v1``), for the built-in rules analyzer. It is deliberately NOT widened: it accepts
no bodies, owner identifiers or request-unit features (those travel only as the derived /2 projection).
    api_id, actor      str            API and stable pseudonymous user ID
    events             list[dict]     normalized request events (timestamp, api_id, actor, record_id, status)
    observed_start     str            window to judge (timezone-aware ISO)
    Vector-based organization analyzers need an event-to-feature adapter.

Result (``AnalyzerResult``)
    analyzer   str                   analyzer name
    version    str                   analyzer version
    api_id     str                   copied from the input
    status     "ok" | "unavailable" | "error"
    score      float | None          anomaly score (higher = more unusual); None unless ok
    threshold  float | None          score above this is anomalous; None unless ok
    anomalous  bool | None           score > threshold; None unless ok
    error      str | None            reason when status is not ok
    detail     dict                  analyzer-specific evidence (may be empty)

Status meaning
    ok           the analyzer ran and score/threshold/anomalous are set
    unavailable  the analyzer is not connected, disabled, or could not be reached
    error        the analyzer ran but failed or returned a result that breaks this contract

``run_analyzer`` never raises: exceptions and contract violations become ``error`` results,
so one broken analyzer cannot stop the rest of the pipeline.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Callable

from ap_eye.measurements import finite

STATUSES = ("ok", "unavailable", "error")
RESULT_KEYS = ("analyzer", "version", "api_id", "status", "score", "threshold", "anomalous", "error", "detail")


class AnalyzerUnavailable(Exception):
    """Raised by an analyzer that is not connected or disabled."""


def build_input(traffic: dict) -> dict:
    """Convert numeric traffic windows into a vector analyzer input."""
    return {
        "api_id": traffic["route"],
        "features": list(traffic["features"]),
        "baseline_windows": [list(row) for row in traffic["baseline_windows"]],
        "observed_window": list(traffic["observed_window"]),
    }


# The event keys http-events-v1 accepts. Stored operations events also carry the request origin
# (ip, ua and their kinds, #234) for the common screening features; the adapter drops those.
# path_query_conflict (1/0/-1, absent when the route is not opted in) is a derived flag only; the
# raw query and path never enter an event (see path_query_conflict.py).
EVENT_KEYS = ("timestamp", "api_id", "actor", "record_id", "status", "path_query_conflict")


def build_event_input(events: list[dict], *, api_id: str, actor: str,
                      observed_start: str) -> dict:
    """Adapt normalized collector events to the default rule analyzer input (contract keys only)."""
    return {"input_kind": "http-events-v1", "api_id": api_id, "actor": actor,
            "events": [{key: event[key] for key in EVENT_KEYS if key in event} for event in events],
            "observed_start": observed_start}


def _check_time(value: Any) -> None:
    if not isinstance(value, str):
        raise ValueError("event times must be timezone-aware ISO strings")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("event times must be timezone-aware ISO strings") from error
    if stamp.utcoffset() is None:
        raise ValueError("event times must include a timezone")


def _validate_event_input(data: dict) -> None:
    if not isinstance(data.get("actor"), str) or not data["actor"]:
        raise ValueError("actor must be a non-empty pseudonymous identifier")
    _check_time(data.get("observed_start"))
    events = data.get("events")
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    for event in events:
        if isinstance(event, dict) and set(event) - set(EVENT_KEYS):
            raise ValueError("event contains unsupported fields")
        if not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k]
                                                   for k in ("api_id", "actor")):
            raise ValueError("event must have api_id and actor")
        _check_time(event.get("timestamp"))
        status = event.get("status")
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("event status must be an HTTP status code")
        record_id = event.get("record_id")
        if record_id is not None and type(record_id) not in (int, str):
            raise ValueError("record_id must be a string, integer or null")
        conflict = event.get("path_query_conflict")
        if conflict is not None and (type(conflict) is not int or conflict not in (-1, 0, 1)):
            raise ValueError("path_query_conflict must be 1, 0, -1 or absent")


def validate_input(data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("analyzer input must be an object")
    if not isinstance(data.get("api_id"), str) or not data["api_id"]:
        raise ValueError("api_id must be a non-empty string")
    if "input_kind" in data:
        if data["input_kind"] != "http-events-v1":
            raise ValueError("unsupported analyzer input_kind")
        _validate_event_input(data)
        return
    features = data.get("features")
    baseline = data.get("baseline_windows")
    observed = data.get("observed_window")
    if not isinstance(features, list) or not features or not all(isinstance(name, str) for name in features):
        raise ValueError("features must be a non-empty list of names")
    if len(set(features)) != len(features):
        raise ValueError("features must not contain duplicates")
    if not isinstance(baseline, list) or not all(isinstance(row, list) and len(row) == len(features) for row in baseline):
        raise ValueError("every baseline window must have one value per feature")
    if not isinstance(observed, list) or len(observed) != len(features):
        raise ValueError("observed_window must have one value per feature")
    for row in [*baseline, observed]:  # finite real numbers only: no bool, NaN/Inf, text or null
        if not all(finite(value) for value in row):
            raise ValueError("vector values must be finite real numbers")
    unit = data.get("unit", "window")
    if unit not in ("window", "request"):
        raise ValueError("unit must be window or request")
    if unit == "request":
        from .ml_request_adapter import ESTIMATOR_FEATURES
        if features != list(ESTIMATOR_FEATURES) or baseline:
            raise ValueError("a request-unit vector needs the /2 estimator features and no baseline windows")


def make_result(name: str, version: str, api_id: str, status: str, *, score: float | None = None,
                threshold: float | None = None, anomalous: bool | None = None, error: str | None = None,
                detail: dict | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    return {"analyzer": name, "version": version, "api_id": api_id, "status": status, "score": score,
            "threshold": threshold, "anomalous": anomalous, "error": error, "detail": detail or {}}


def check_result(result: Any, name: str, version: str, api_id: str) -> str | None:
    """Return a contract violation message, or None when the result is valid."""
    if not isinstance(result, dict):
        return "result is not an object"
    missing = [key for key in RESULT_KEYS if key not in result]
    if missing:
        return f"missing fields: {', '.join(missing)}"
    if (result["analyzer"], result["version"], result["api_id"]) != (name, version, api_id):
        return "analyzer, version or api_id does not match the request"
    if result["status"] not in STATUSES:
        return f"unknown status {result['status']!r}"
    if not isinstance(result["detail"], dict):
        return "detail is not an object"
    if result["status"] == "ok":
        numbers = (result["score"], result["threshold"])
        if not all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) for value in numbers):
            return "ok result needs finite numeric score and threshold"
        if not isinstance(result["anomalous"], bool):
            return "ok result needs boolean anomalous"
    elif not result["error"]:
        return f"{result['status']} result needs an error reason"
    return None


class Analyzer:
    """An analyzer slot: name, version and a function from AnalyzerInput to AnalyzerResult."""

    def __init__(self, name: str, version: str, fn: Callable[[dict], dict]) -> None:
        self.name, self.version, self.fn = name, version, fn


def run_analyzer(analyzer: Analyzer, data: dict) -> dict:
    api_id = data.get("api_id", "") if isinstance(data, dict) else ""
    try:
        validate_input(data)
        result = analyzer.fn(data)
    except AnalyzerUnavailable as reason:
        return make_result(analyzer.name, analyzer.version, api_id, "unavailable", error=str(reason) or "not connected")
    except Exception as failure:  # noqa: BLE001 - any analyzer failure becomes an error result
        return make_result(analyzer.name, analyzer.version, api_id, "error", error=f"{type(failure).__name__}: {failure}")
    problem = check_result(result, analyzer.name, analyzer.version, api_id)
    if problem:
        return make_result(analyzer.name, analyzer.version, api_id, "error", error=f"contract violation: {problem}")
    return result


def run_analyzers(analyzers: list[Analyzer], data: dict) -> list[dict]:
    return [run_analyzer(analyzer, data) for analyzer in analyzers]
