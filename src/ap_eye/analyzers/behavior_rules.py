"""Explainable HTTP-behaviour rule candidates (#76), separate from BOLA verdicts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import ceil, isfinite
from statistics import median


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return result.astimezone(timezone.utc)


def aggregate_window(events: list[dict], api_id: str, actor: str, start: str,
                     duration_seconds: int = 300) -> dict:
    """Summarize *one* API/actor/time window from replayed events; do not store raw IDs."""
    if not api_id or not actor or duration_seconds <= 0:
        raise ValueError("api_id, actor and a positive duration are required")
    begin = _time(start)
    end = begin + timedelta(seconds=duration_seconds)
    matching = []
    for item in events:
        if item["api_id"] != api_id or item["actor"] != actor:
            continue
        stamp = _time(item["timestamp"])
        if begin <= stamp < end:
            status = item["status"]
            if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
                raise ValueError("status must be an HTTP status code")
            matching.append((stamp, item))
    matching.sort(key=lambda pair: pair[0])
    ids = [str(item["record_id"]) for _, item in matching if item.get("record_id") is not None]
    count = len(matching)
    gaps = [(matching[i][0] - matching[i - 1][0]).total_seconds() for i in range(1, count)]
    return {"api_id": api_id, "actor": actor, "start": begin.isoformat(),
            "end": end.isoformat(), "duration_seconds": duration_seconds,
            "requests": count, "identified_requests": len(ids),
            "distinct_ids": len(set(ids)), "distinct_ratio": len(set(ids)) / count if count else None,
            "median_gap_seconds": median(gaps) if gaps else None,
            "error_ratio": sum(item["status"] in (403, 404) for _, item in matching) / count if count else None}


def _quantile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, ceil(fraction * len(ordered)) - 1)]


def calibrate(normal_windows: list[dict], *, api_id: str, actor: str,
              duration_seconds: int = 300, min_windows: int = 8) -> dict:
    """Use *separate normal windows* for empirical upper/lower limits (prototype, no accuracy claim)."""
    if not api_id or not actor or duration_seconds <= 0 or min_windows < 1:
        raise ValueError("invalid calibration scope")
    scope = {"api_id": api_id, "actor": actor, "duration_seconds": duration_seconds}
    for window in normal_windows:
        if any(window.get(key) != value for key, value in scope.items()):
            raise ValueError("normal windows must have the same API, actor and duration")
    if len(normal_windows) < min_windows:
        return {**scope, "status": "insufficient_baseline", "reason": "too few normal windows",
                "baseline_count": len(normal_windows), "min_windows": min_windows, "limits": None}
    metrics = ("requests", "distinct_ids", "distinct_ratio", "median_gap_seconds", "error_ratio")
    for window in normal_windows:
        try:
            if window["requests"] < 2 or window["identified_requests"] != window["requests"]:
                raise ValueError("normal windows need 2+ identified requests")
            if not all(isinstance(window[m], (int, float)) and not isinstance(window[m], bool)
                       and isfinite(window[m]) for m in metrics):
                raise ValueError("normal-window features must be finite")
            if _time(window["end"]) - _time(window["start"]) != timedelta(seconds=duration_seconds):
                raise ValueError("normal-window duration is inconsistent")
        except (KeyError, TypeError) as error:
            raise ValueError("invalid normal window") from error
    intervals = sorted((_time(w["start"]), _time(w["end"])) for w in normal_windows)
    if any(previous[1] > current[0] for previous, current in zip(intervals, intervals[1:])):
        raise ValueError("normal windows must not overlap")
    return {**scope, "status": "ok", "baseline_count": len(normal_windows), "min_windows": min_windows,
            "latest_normal_end": max(_time(w["end"]) for w in normal_windows).isoformat(),
            "limits": {"distinct_ids_high": _quantile([w["distinct_ids"] for w in normal_windows], .95),
                       "distinct_ratio_high": _quantile([w["distinct_ratio"] for w in normal_windows], .95),
                       "requests_high": _quantile([w["requests"] for w in normal_windows], .95),
                       "median_gap_low": _quantile([w["median_gap_seconds"] for w in normal_windows], .05),
                       "error_ratio_high": _quantile([w["error_ratio"] for w in normal_windows], .95)}}


def evaluate(observed: dict, profile: dict) -> dict:
    """Raise only a *behaviour* alert for many-object enumeration; other signals explain it."""
    scope = {key: profile[key] for key in ("api_id", "actor", "duration_seconds")}
    if any(observed.get(key) != value for key, value in scope.items()):
        raise ValueError("observed window must match the calibration scope")
    common = {**scope, "start": observed["start"],
              "meaning": "traffic anomaly, not an authorization verdict"}
    if profile["status"] != "ok":
        return {**common, "status": "insufficient_baseline", "alert": None,
                "reason": profile["reason"], "signals": {}}
    if _time(observed["start"]) < _time(profile["latest_normal_end"]):
        raise ValueError("normal windows must end before the observed window")
    if _time(observed["end"]) - _time(observed["start"]) != timedelta(seconds=profile["duration_seconds"]):
        raise ValueError("observed window duration is inconsistent")
    requests = observed["requests"]
    if (requests < 2 or observed["identified_requests"] != requests
            or observed["median_gap_seconds"] is None):
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": "needs 2+ requests with extractable object IDs", "signals": {}}
    metrics = ("distinct_ids", "distinct_ratio", "median_gap_seconds", "error_ratio")
    if not all(isinstance(observed.get(m), (int, float)) and not isinstance(observed.get(m), bool)
               and isfinite(observed[m]) for m in metrics):
        raise ValueError("observed features must be finite")
    limits = profile["limits"]
    many = observed["distinct_ids"] > limits["distinct_ids_high"] and observed["distinct_ratio"] > limits["distinct_ratio_high"]
    burst = requests > limits["requests_high"] and observed["median_gap_seconds"] < limits["median_gap_low"]
    denials = observed["distinct_ids"] > limits["distinct_ids_high"] and observed["error_ratio"] > limits["error_ratio_high"]
    return {**common, "status": "ok", "alert": many, "reason": None,
            "signals": {
                "many_objects": {"matched": many,
                                 "observed": {"distinct_ids": observed["distinct_ids"], "distinct_ratio": observed["distinct_ratio"]},
                                 "limits": {"distinct_ids": limits["distinct_ids_high"], "distinct_ratio": limits["distinct_ratio_high"]}},
                "burst": {"matched": burst,
                          "observed": {"requests": requests, "median_gap_seconds": observed["median_gap_seconds"]},
                          "limits": {"requests": limits["requests_high"], "median_gap_seconds": limits["median_gap_low"]}},
                "denials": {"matched": denials,
                            "observed": {"distinct_ids": observed["distinct_ids"], "error_ratio": observed["error_ratio"]},
                            "limits": {"distinct_ids": limits["distinct_ids_high"], "error_ratio": limits["error_ratio_high"]}}}}


def run_replay(events: list[dict], *, api_id: str, actor: str, normal_starts: list[str],
               observed_start: str, duration_seconds: int = 300) -> dict:
    """Evaluate one saved window using separate prior normal windows; never fetch an API."""
    normal = [aggregate_window(events, api_id, actor, start, duration_seconds) for start in normal_starts]
    profile = calibrate(normal, api_id=api_id, actor=actor, duration_seconds=duration_seconds)
    observed = aggregate_window(events, api_id, actor, observed_start, duration_seconds)
    return evaluate(observed, profile)
