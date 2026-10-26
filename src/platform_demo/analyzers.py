"""Traffic analyzer contract (architecture: analyzer connector).

Every traffic analyzer receives the same input and returns the same result shape, so an
organization can plug in its own model next to the built-in baseline analyzer. The result
is an anomaly *signal* only. It never establishes an authorization flaw (BOLA).

Input (``AnalyzerInput``)
    api_id            str            API the windows belong to, e.g. "GET /api/records/{recordId}"
    features          list[str]      feature names, same order as every window
    baseline_windows  list[list[n]]  normal-period windows (one row per window)
    observed_window   list[n]        current window to judge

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
from typing import Any, Callable

STATUSES = ("ok", "unavailable", "error")
RESULT_KEYS = ("analyzer", "version", "api_id", "status", "score", "threshold", "anomalous", "error", "detail")


class AnalyzerUnavailable(Exception):
    """Raised by an analyzer that is not connected or disabled."""


def build_input(traffic: dict) -> dict:
    """Convert the traffic fixture into the common analyzer input."""
    return {
        "api_id": traffic["route"],
        "features": list(traffic["features"]),
        "baseline_windows": [list(row) for row in traffic["baseline_windows"]],
        "observed_window": list(traffic["observed_window"]),
    }


def validate_input(data: dict) -> None:
    features = data.get("features")
    baseline = data.get("baseline_windows")
    observed = data.get("observed_window")
    if not isinstance(data.get("api_id"), str) or not data["api_id"]:
        raise ValueError("api_id must be a non-empty string")
    if not isinstance(features, list) or not features or not all(isinstance(name, str) for name in features):
        raise ValueError("features must be a non-empty list of names")
    if not isinstance(baseline, list) or not all(isinstance(row, list) and len(row) == len(features) for row in baseline):
        raise ValueError("every baseline window must have one value per feature")
    if not isinstance(observed, list) or len(observed) != len(features):
        raise ValueError("observed_window must have one value per feature")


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


# ---------------------------------------------------------------------------
# Built-in baseline analyzer: one-nearest-neighbor novelty distance.

BASELINE_NAME = "baseline-1nn"
BASELINE_VERSION = "1.0.0"


def _distance(a: list, b: list) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=True)))


def _baseline_1nn(data: dict) -> dict:
    baseline = data["baseline_windows"]
    if len(baseline) < 3:
        raise ValueError("At least three same-width baseline windows are required")
    reference = [min(_distance(row, other) for j, other in enumerate(baseline) if i != j) for i, row in enumerate(baseline)]
    threshold = max(reference) + 1.0
    score = min(_distance(data["observed_window"], row) for row in baseline)
    return make_result(BASELINE_NAME, BASELINE_VERSION, data["api_id"], "ok",
                       score=round(score, 3), threshold=round(threshold, 3), anomalous=score > threshold,
                       detail={"method": "one-nearest-neighbor novelty baseline",
                               "baseline_window_count": len(baseline)})


BASELINE_ANALYZER = Analyzer(BASELINE_NAME, BASELINE_VERSION, _baseline_1nn)
