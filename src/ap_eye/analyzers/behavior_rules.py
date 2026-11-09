"""Explainable HTTP-behaviour rules (#76), separate from BOLA verdicts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from copy import deepcopy
from math import ceil, isfinite
from operator import add, mul, sub, truediv
from statistics import median

from .rule_config import FIXED_EVENT_METRICS, METRICS, load_rules, validate_rules


class UndefinedDerivedMetric(ValueError):
    """A valid expression has no finite value for this particular window."""


_ARITHMETIC = {"add": add, "sub": sub, "mul": mul, "div": truediv}


def _safe_arithmetic(op: str, left: float, right: float) -> float:
    try:
        result = _ARITHMETIC[op](left, right)
        if not isfinite(result):
            raise UndefinedDerivedMetric("non-finite arithmetic result")
        return result
    except (ZeroDivisionError, OverflowError) as error:
        raise UndefinedDerivedMetric("undefined arithmetic result") from error


def _references(node: dict, kind: str):
    if kind in node:
        yield node[kind]
    for arg in node.get("args", []):
        yield from _references(arg, kind)


def _used_metrics_and_limits(config: dict) -> tuple[set[str], set[str]]:
    """Only active rules determine which data is required for an evaluation."""
    metrics, limits = set(), set()
    for rule in config["rules"].values():
        if not rule["enabled"]:
            continue
        if "when" in rule:
            metrics.update(_references(rule["when"], "metric"))
            limits.update(_references(rule["when"], "limit"))
        else:
            for condition in rule["all"]:
                metrics.add(condition["metric"])
                if "limit" in condition:
                    limits.add(condition["limit"])
    metrics.update(config["limits"][name]["metric"] for name in limits)
    pending = list(metrics)
    while pending:
        name = pending.pop()
        if name in config["derived_metrics"]:
            for source in _references(config["derived_metrics"][name], "metric"):
                if source not in metrics:
                    metrics.add(source)
                    pending.append(source)
    return metrics, limits


def _needs_complete_record_ids(config: dict, used_metrics: set[str]) -> bool:
    if {"distinct_ids", "distinct_ratio"} & used_metrics:
        return True
    return any(
        name in used_metrics and spec.get("field") == "record_id" and
        (spec["aggregate"] == "distinct" or
         (spec["aggregate"] == "count_if" and
          not (spec["compare"] == "eq" and spec["value"] is None)))
        for name, spec in config["event_variables"].items()
    )


def _metric_value(name: str, values: dict, config: dict, *, ids_complete: bool = True) -> float:
    """Resolve one metric on demand so skipped boolean branches stay skipped."""
    def expression(node: dict) -> float:
        if "metric" in node:
            return _metric_value(node["metric"], values, config, ids_complete=ids_complete)
        if "const" in node:
            return node["const"]
        left, right = (expression(arg) for arg in node["args"])
        return _safe_arithmetic(node["op"], left, right)

    if not ids_complete and _needs_complete_record_ids(config, {name}):
        raise UndefinedDerivedMetric("incomplete object IDs")
    if name not in values:
        if name not in config["derived_metrics"]:
            raise UndefinedDerivedMetric("missing window variable")
        values[name] = expression(config["derived_metrics"][name])
    if type(values[name]) not in (int, float) or not isfinite(values[name]):
        raise UndefinedDerivedMetric("missing or non-finite window variable")
    return values[name]


def _window_values(window: dict, config: dict, *, calibrating: bool = False) -> dict:
    """Resolve limits only on baseline windows; observed rule metrics stay lazy."""
    try:
        values = {name: window[name] for name in METRICS | config["event_variables"].keys() if name in window}
    except KeyError as error:
        raise UndefinedDerivedMetric("missing window variable") from error

    if calibrating:
        _, needed_limits = _used_metrics_and_limits(config)
        for name in needed_limits:
            _metric_value(config["limits"][name]["metric"], values, config,
                          ids_complete=window.get("identified_requests") == window["requests"])
    return values


def _evaluate_when(node: dict, values: dict, limits: dict, config: dict,
                   observed_refs: set[str], ids_complete: bool) -> bool:
    """Interpret a prevalidated boolean tree without Python eval or code injection."""
    def numeric(operand: dict) -> float:
        if "metric" in operand:
            result = _metric_value(operand["metric"], values, config, ids_complete=ids_complete)
            observed_refs.add(operand["metric"])
            return result
        if "limit" in operand:
            if operand["limit"] not in limits:
                raise UndefinedDerivedMetric("normal baseline unavailable")
            return limits[operand["limit"]]
        if "const" in operand:
            return operand["const"]
        left, right = (numeric(arg) for arg in operand["args"])
        return _safe_arithmetic(operand["op"], left, right)

    op, args = node["op"], node["args"]
    if op in ("and", "or"):
        decisive = op == "or"
        unknown = False
        for arg in args:
            try:
                result = _evaluate_when(arg, values, limits, config, observed_refs, ids_complete)
            except UndefinedDerivedMetric:
                unknown = True
                continue
            if result == decisive:
                return decisive
        if unknown:
            raise UndefinedDerivedMetric("boolean result needs an undefined branch")
        return not decisive
    if op == "not":
        return not _evaluate_when(args[0], values, limits, config, observed_refs, ids_complete)
    left, right = (numeric(arg) for arg in args)
    return _COMPARE[op](left, right)


def _time(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("timestamps must include a timezone")
    return result.astimezone(timezone.utc)


_COMPARE = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
            "gt": lambda a, b: a > b, "gte": lambda a, b: a >= b,
            "lt": lambda a, b: a < b, "lte": lambda a, b: a <= b}


def _event_variable(matching: list[tuple[datetime, dict]], spec: dict) -> float:
    """Reduce a typed normalized field to a numeric window variable."""
    aggregate = spec["aggregate"]
    if aggregate == "count":
        return len(matching)
    field = spec["field"]
    if aggregate == "span_seconds":
        return (matching[-1][0] - matching[0][0]).total_seconds() if len(matching) > 1 else None
    if field == "timestamp":
        values = [stamp for stamp, _ in matching]
    else:
        values = [item.get(field) for _, item in matching]
    if aggregate == "distinct":
        return len({str(value) if field == "record_id" else value
                    for value in values if value is not None})
    if aggregate == "count_if":
        target = _time(spec["value"]) if field == "timestamp" else spec["value"]
        if field == "record_id" and target is not None:
            target = str(target)
            values = [str(value) if value is not None else None for value in values]
        return sum(_COMPARE[spec["compare"]](value, target) for value in values)
    if not values:
        return None
    return {"sum": sum, "avg": lambda data: sum(data) / len(data),
            "min": min, "max": max}[aggregate](values)


def aggregate_window(events: list[dict], api_id: str, actor: str, start: str,
                     duration_seconds: int = 300, *, config: dict | None = None,
                     min_valid_start: str | None = None) -> dict:
    """Summarize *one* API/actor/time window from replayed events; do not store raw IDs."""
    if not api_id or not actor or duration_seconds <= 0:
        raise ValueError("api_id, actor and a positive duration are required")
    begin = _time(start)
    end = begin + timedelta(seconds=duration_seconds)
    matching = []
    rules_config = validate_rules(config) if config is not None else None
    longest = max((spec.get("window_seconds", duration_seconds)
                   for spec in rules_config["event_variables"].values()), default=duration_seconds) if rules_config else duration_seconds
    oldest = end - timedelta(seconds=max(duration_seconds, longest))
    scoped = []
    for item in events:
        if item["api_id"] != api_id or item["actor"] != actor:
            continue
        stamp = _time(item["timestamp"])
        if oldest <= stamp < end:
            status = item["status"]
            if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
                raise ValueError("status must be an HTTP status code")
            scoped.append((stamp, item))
            if begin <= stamp:
                matching.append((stamp, item))
    matching.sort(key=lambda pair: pair[0])
    ids = [str(item["record_id"]) for _, item in matching if item.get("record_id") is not None]
    count = len(matching)
    gaps = [(matching[i][0] - matching[i - 1][0]).total_seconds() for i in range(1, count)]
    window = {"api_id": api_id, "actor": actor, "start": begin.isoformat(),
            "end": end.isoformat(), "duration_seconds": duration_seconds,
            "requests": count, "identified_requests": len(ids),
            "distinct_ids": len(set(ids)), "distinct_ratio": len(set(ids)) / count if count else None,
            "median_gap_seconds": median(gaps) if gaps else None,
            "error_ratio": sum(item["status"] in (403, 404) for _, item in matching) / count if count else None}
    if rules_config is not None:
        window.update({name: _event_variable(matching, spec)
                       for name, spec in FIXED_EVENT_METRICS.items()})
        def custom_value(name: str, spec: dict) -> float | None:
            horizon = spec.get("window_seconds", duration_seconds)
            first = end - timedelta(seconds=horizon)
            if min_valid_start and first < _time(min_valid_start):
                return None
            selected = (matching if horizon == duration_seconds else
                        sorted(((stamp, item) for stamp, item in scoped if first <= stamp),
                               key=lambda pair: pair[0]))
            if (_needs_complete_record_ids(rules_config, {name}) and
                    any(item.get("record_id") is None for _, item in selected)):
                return None
            return _event_variable(selected, spec)
        window.update({name: custom_value(name, spec)
                       for name, spec in rules_config["event_variables"].items()})
    return window

def observed_variables(window: dict, config: dict) -> dict:
    """Expose observed metrics with their individual horizons, not alert decisions."""
    return {name: {'value': window[name],
                   'window_seconds': spec.get('window_seconds', config['window_seconds'])}
            for name, spec in config['event_variables'].items()}


def _quantile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, ceil(fraction * len(ordered)) - 1)]


def calibrate(normal_windows: list[dict], *, api_id: str, actor: str,
              duration_seconds: int = 300, min_windows: int | None = None,
              config: dict | None = None) -> dict:
    """Use *separate normal windows* for empirical upper/lower limits (prototype, no accuracy claim)."""
    rules_config = deepcopy(validate_rules(config)) if config is not None else load_rules()
    if min_windows is None:
        min_windows = rules_config["min_normal_windows"]
    if not api_id or not actor or duration_seconds <= 0 or min_windows < 1:
        raise ValueError("invalid calibration scope")
    scope = {"api_id": api_id, "actor": actor, "duration_seconds": duration_seconds}
    for window in normal_windows:
        if any(window.get(key) != value for key, value in scope.items()):
            raise ValueError("normal windows must have the same API, actor and duration")
    if len(normal_windows) < min_windows:
        return {**scope, "status": "insufficient_baseline", "reason": "too few normal windows",
                "baseline_count": len(normal_windows), "min_windows": min_windows, "limits": None,
                "rules_config": rules_config}
    used_metrics, needed_limits = _used_metrics_and_limits(rules_config)
    base_metrics = (used_metrics & METRICS) | {"requests"}
    for window in normal_windows:
        try:
            if (window["requests"] < 1 or
                    (_needs_complete_record_ids(rules_config, used_metrics) and
                     window["identified_requests"] != window["requests"])):
                return {**scope, "status": "insufficient_baseline", "reason": "normal windows lack required data",
                        "baseline_count": len(normal_windows), "min_windows": min_windows, "limits": None,
                        "rules_config": rules_config}
            if not all(isinstance(window.get(m), (int, float)) and not isinstance(window.get(m), bool)
                       and isfinite(window[m]) for m in base_metrics):
                return {**scope, "status": "insufficient_baseline", "reason": "normal windows lack required metrics",
                        "baseline_count": len(normal_windows), "min_windows": min_windows, "limits": None,
                        "rules_config": rules_config}
            if _time(window["end"]) - _time(window["start"]) != timedelta(seconds=duration_seconds):
                raise ValueError("normal-window duration is inconsistent")
        except (KeyError, TypeError) as error:
            raise ValueError("invalid normal window") from error
    intervals = sorted((_time(w["start"]), _time(w["end"])) for w in normal_windows)
    if any(previous[1] > current[0] for previous, current in zip(intervals, intervals[1:])):
        raise ValueError("normal windows must not overlap")
    try:
        normal_values = [_window_values(window, rules_config, calibrating=True) for window in normal_windows]
    except UndefinedDerivedMetric:
        return {**scope, "status": "insufficient_baseline", "reason": "undefined derived metric in normal windows",
                "baseline_count": len(normal_windows), "min_windows": min_windows, "limits": None,
                "rules_config": rules_config}
    return {**scope, "status": "ok", "baseline_count": len(normal_windows), "min_windows": min_windows,
            "latest_normal_end": max(_time(w["end"]) for w in normal_windows).isoformat(),
            "rules_config": rules_config,
            "limits": {name: _quantile([w[rules_config["limits"][name]["metric"]] for w in normal_values],
                                       rules_config["limits"][name]["quantile"])
                       for name in needed_limits}}


def evaluate(observed: dict, profile: dict) -> dict:
    """Evaluate fixed conditions even when calibrated limits are unavailable."""
    scope = {key: profile[key] for key in ("api_id", "actor", "duration_seconds")}
    if any(observed.get(key) != value for key, value in scope.items()):
        raise ValueError("observed window must match the calibration scope")
    common = {**scope, "start": observed["start"],
              "meaning": "traffic anomaly, not an authorization verdict"}
    if not any(rule["enabled"] and rule["alert"] for rule in profile["rules_config"]["rules"].values()):
        return {**common, "status": "disabled", "alert": None,
                "reason": "no alert rules are enabled", "signals": {}}
    if profile["status"] == "ok" and _time(observed["start"]) < _time(profile["latest_normal_end"]):
        raise ValueError("normal windows must end before the observed window")
    if _time(observed["end"]) - _time(observed["start"]) != timedelta(seconds=profile["duration_seconds"]):
        raise ValueError("observed window duration is inconsistent")
    requests = observed["requests"]
    if requests < 1:
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": "needs at least one request", "signals": {}}
    ids_complete = observed["identified_requests"] == requests
    try:
        observed_values = _window_values(observed, profile["rules_config"])
    except UndefinedDerivedMetric:
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": "undefined derived metric in observed window", "signals": {}}
    limits = profile["limits"] or {}
    signals = {}
    alert = False
    undecided_reason = None
    baseline_undecided = False
    for name, rule in profile["rules_config"]["rules"].items():
        if not rule["enabled"]:
            signals[name] = {"matched": False, "observed": {}, "limits": {}}
            continue
        try:
            if "when" in rule:
                observed_refs: set[str] = set()
                matched = _evaluate_when(rule["when"], observed_values, limits,
                                         profile["rules_config"], observed_refs, ids_complete)
                observed_metrics = {metric: observed_values[metric] for metric in observed_refs}
                used_limits = {limit: limits[limit] for limit in set(_references(rule["when"], "limit"))
                               if limit in limits}
            else:
                observed_metrics = {condition["metric"]: _metric_value(
                    condition["metric"], observed_values, profile["rules_config"],
                    ids_complete=ids_complete) for condition in rule["all"]}
                if any("limit" in condition and condition["limit"] not in limits for condition in rule["all"]):
                    raise UndefinedDerivedMetric("normal baseline unavailable")
                used_limits = {condition["metric"]: limits[condition["limit"]]
                               for condition in rule["all"] if "limit" in condition}
                matched = all(_COMPARE[condition["op"]](
                    observed_metrics[condition["metric"]],
                    limits[condition["limit"]] if "limit" in condition else condition["value"])
                    for condition in rule["all"])
        except UndefinedDerivedMetric as error:
            # An unrelated undefined rule cannot erase a conclusive positive alert.
            signals[name] = {"matched": None, "observed": {}, "limits": {}}
            if str(error) == "normal baseline unavailable":
                baseline_undecided = True
            else:
                undecided_reason = ("undefined rule arithmetic in observed window" if "when" in rule
                                    else "observed window lacks required rule metrics")
            continue
        signals[name] = {"matched": matched, "observed": observed_metrics, "limits": used_limits}
        alert = alert or (matched and rule["alert"])
    if undecided_reason and not alert:
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": undecided_reason, "signals": signals}
    if baseline_undecided and not alert:
        return {**common, "status": "insufficient_baseline", "alert": None,
                "reason": profile["reason"], "signals": signals}
    return {**common, "status": "ok", "alert": alert, "reason": None, "signals": signals}


def run_replay(events: list[dict], *, api_id: str, actor: str, normal_starts: list[str],
               observed_start: str, duration_seconds: int | None = None, config: dict | None = None) -> dict:
    """Evaluate one event batch using prior normal windows; no network requests."""
    rules_config = deepcopy(validate_rules(config)) if config is not None else load_rules()
    if duration_seconds is None:
        duration_seconds = rules_config["window_seconds"]
    normal = [aggregate_window(events, api_id, actor, start, duration_seconds, config=rules_config)
              for start in normal_starts]
    profile = calibrate(normal, api_id=api_id, actor=actor, duration_seconds=duration_seconds, config=rules_config)
    observed = aggregate_window(events, api_id, actor, observed_start, duration_seconds, config=rules_config)
    return {**evaluate(observed, profile),
            "normal_request_counts": [window["requests"] for window in normal],
            "observed": {"requests": observed["requests"], "distinct_ids": observed["distinct_ids"]},
            "observed_variables": observed_variables(observed, rules_config)}
