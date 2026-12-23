"""Explainable HTTP-behaviour rules (#76), separate from BOLA verdicts."""

from __future__ import annotations

from datetime import datetime, timedelta
from copy import deepcopy
from functools import lru_cache
from math import isfinite
from operator import add, mul, sub, truediv
from statistics import median

from ap_eye.measurements import finite, parse_utc
from .path_query_conflict import FIELD as PATH_QUERY_FIELD, load_routes as load_path_query_routes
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


def _needs_complete_record_ids(config: dict, used_metrics: set[str]) -> bool:
    if {"distinct_ids", "distinct_ratio"} & used_metrics:
        return True
    return any(
        name in used_metrics and spec.get("field") == "record_id" and \
        "status" not in spec and  # status-conditional distinct checks only its own events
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
    if not finite(values[name]):
        raise UndefinedDerivedMetric("missing or non-finite window variable")
    return values[name]


def _window_values(window: dict, config: dict) -> dict:
    """Resolve the observed metrics present on the window; rule metrics stay lazy."""
    return {name: window[name] for name in METRICS | config["event_variables"].keys() if name in window}


def _evaluate_when(node: dict, values: dict, config: dict,
                   observed_refs: set[str], ids_complete: bool) -> bool:
    """Interpret a prevalidated boolean tree without Python eval or code injection."""
    def numeric(operand: dict) -> float:
        if "metric" in operand:
            result = _metric_value(operand["metric"], values, config, ids_complete=ids_complete)
            observed_refs.add(operand["metric"])
            return result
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
                result = _evaluate_when(arg, values, config, observed_refs, ids_complete)
            except UndefinedDerivedMetric:
                unknown = True
                continue
            if result == decisive:
                return decisive
        if unknown:
            raise UndefinedDerivedMetric("boolean result needs an undefined branch")
        return not decisive
    if op == "not":
        return not _evaluate_when(args[0], values, config, observed_refs, ids_complete)
    left, right = (numeric(arg) for arg in args)
    return _COMPARE[op](left, right)


def _time(value: str) -> datetime:
    return parse_utc(value, missing_timezone="timestamps must include a timezone")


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
    if field == PATH_QUERY_FIELD:  # absent = route not opted in: not a measurement
        values = [value for value in values if value is not None]
    if aggregate == "distinct":
        if "status" in spec:
            return len({str(item["record_id"]) for _, item in matching
                        if item["status"] == spec["status"] and item.get("record_id") is not None})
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
                     min_valid_start: str | None = None, last_requests: int | None = None,
                     lookback_start: str | None = None,
                     path_query_routes: dict | None = None, _event_time=_time) -> dict:
    """Summarize *one* API/actor/time window from replayed events; do not store raw IDs.

    ``path_query_routes`` is the validated {api_id: param} opt-in table in force for this evaluation
    (None: read the current file once). It decides what a missing ``path_query_conflict`` means:
    opted-in API -> unknown (-1), never clear; any other API -> not applicable, and a stored flag
    from an earlier opt-in is ignored, so only the current configuration counts.
    """
    if not api_id or not actor or duration_seconds <= 0:
        raise ValueError("api_id, actor and a positive duration are required")
    begin = _time(start)
    end = begin + timedelta(seconds=duration_seconds)
    lower = begin if lookback_start is None else _time(lookback_start)
    matching = []
    rules_config = validate_rules(config) if config is not None else None
    for item in events:
        if item["api_id"] != api_id or item["actor"] != actor:
            continue
        stamp = _event_time(item["timestamp"])
        if lower <= stamp < end:
            status = item["status"]
            if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
                raise ValueError("status must be an HTTP status code")
            matching.append((stamp, item))
    matching.sort(key=lambda pair: pair[0])
    if rules_config is not None and any(spec.get("field") == PATH_QUERY_FIELD
                                        for spec in rules_config["event_variables"].values()):
        routes = load_path_query_routes() if path_query_routes is None else path_query_routes
        if api_id in routes:
            matching = [(stamp, item if item.get(PATH_QUERY_FIELD) is not None
                         else {**item, PATH_QUERY_FIELD: -1}) for stamp, item in matching]
        else:
            matching = [(stamp, {key: value for key, value in item.items() if key != PATH_QUERY_FIELD})
                        for stamp, item in matching]
    if last_requests is not None:
        matching = matching[-last_requests:]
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
            if min_valid_start is not None and lower < _time(min_valid_start):
                return None
            if (_needs_complete_record_ids(rules_config, {name}) and
                    any(item.get("record_id") is None for _, item in matching)):
                return None
            if "status" in spec and any(item.get("record_id") is None and item["status"] == spec["status"]
                                        for _, item in matching):
                return None  # an unidentified denied request could be another object: uncertain
            value = _event_variable(matching, spec)
            if spec.get("field") == PATH_QUERY_FIELD and any(
                    item.get(PATH_QUERY_FIELD) == -1 for _, item in matching):
                # An undecidable request on an opted-in route is not a clear one. A counted
                # conflict stays positive evidence; any other result needs every request decided.
                if not (spec["aggregate"] == "count_if" and spec["compare"] == "eq"
                        and spec["value"] == 1 and value):
                    return None
            return value
        window.update({name: custom_value(name, spec)
                       for name, spec in rules_config["event_variables"].items()})
    return window

def observed_variables(window: dict, config: dict) -> dict:
    """Expose observed metrics on the common evaluation window, not alert decisions."""
    return {name: {'value': window[name],
                   'window_seconds': config['window_seconds']}
            for name in config['event_variables']}


def evaluate(observed: dict, rules_config: dict, *, scoped: dict | None = None) -> dict:
    """Evaluate fixed numeric conditions on a single observed window; no calibration."""
    common = {"api_id": observed["api_id"], "actor": observed["actor"],
              "duration_seconds": observed["duration_seconds"], "start": observed["start"],
              "meaning": "traffic anomaly, not an authorization verdict"}
    if not any(rule["enabled"] and rule["alert"] for rule in rules_config["rules"].values()):
        return {**common, "status": "disabled", "alert": None,
                "reason": "no alert rules are enabled", "signals": {}}
    if _time(observed["end"]) - _time(observed["start"]) != timedelta(seconds=observed["duration_seconds"]):
        raise ValueError("observed window duration is inconsistent")
    requests = observed["requests"]
    if requests < 1:
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": "needs at least one request", "signals": {}}
    signals = {}
    alert = False
    undecided_reason = None
    for name, rule in rules_config["rules"].items():
        if not rule["enabled"]:
            signals[name] = {"matched": False, "observed": {}}
            continue
        candidates = (scoped or {}).get(name, [(observed, False)])
        signal = {"matched": False, "observed": {}}
        uncertain = False
        for rule_window, missing_history in candidates:
            try:
                if missing_history or rule_window['requests'] < 1:
                    raise UndefinedDerivedMetric("incomplete or empty rule scope")
                ids_complete = rule_window['identified_requests'] == rule_window['requests']
                observed_values = _window_values(rule_window, rules_config)
                if "when" in rule:
                    observed_refs: set[str] = set()
                    matched = _evaluate_when(rule["when"], observed_values, rules_config,
                                             observed_refs, ids_complete)
                    observed_metrics = {metric: observed_values[metric] for metric in observed_refs}
                else:
                    observed_metrics = {condition["metric"]: _metric_value(
                        condition["metric"], observed_values, rules_config,
                        ids_complete=ids_complete) for condition in rule["all"]}
                    matched = all(_COMPARE[condition["op"]](
                        observed_metrics[condition["metric"]], condition["value"])
                        for condition in rule["all"])
            except UndefinedDerivedMetric:
                uncertain = True
                continue
            signal = {"matched": matched, "observed": observed_metrics}
            if 'scope' in rule:
                signal['evidence'] = {'requests': rule_window['requests'],
                                      'start': rule_window.get('selected_start', rule_window['start']),
                                      'end': rule_window.get('selected_end', rule_window['end'])}
            if matched:
                break
        if not signal['matched'] and uncertain:
            signal = {"matched": None, "observed": {}}
            undecided_reason = "rule scope lacks complete history or required metrics"
        if 'scope' in rule:
            signal['scope'] = deepcopy(rule['scope'])
        signals[name] = signal
        alert = alert or (signal['matched'] is True and rule['alert'])
    if undecided_reason and not alert:
        return {**common, "status": "insufficient_data", "alert": None,
                "reason": undecided_reason, "signals": signals}
    return {**common, "status": "ok", "alert": alert, "reason": None, "signals": signals}


def evaluate_events(events: list[dict], *, api_id: str, actor: str, start: str,
                    seconds: int, config: dict, min_valid_start: str | None = None,
                    path_query_routes: dict | None = None) -> tuple[dict, dict, list[dict]]:
    """Evaluate independent rule scopes at a fixed bucket end and return consumed events."""
    if path_query_routes is None and any(spec.get("field") == PATH_QUERY_FIELD
                                         for spec in config["event_variables"].values()):
        path_query_routes = load_path_query_routes()  # one snapshot for every scope below
    # Overlapping last_requests scopes revisit the same timestamps. Keep at most one
    # maximum-size scope of parsed times and drop the cache after this evaluation.
    event_time = lru_cache(maxsize=5000)(_time)
    observed = aggregate_window(events, api_id, actor, start, seconds, config=config,
                                min_valid_start=min_valid_start, path_query_routes=path_query_routes,
                                _event_time=event_time)
    bucket_start = _time(start)
    end = bucket_start + timedelta(seconds=seconds)
    scoped = {}
    used = [item for item in events if item['api_id'] == api_id and item['actor'] == actor
            and bucket_start <= event_time(item['timestamp']) < end]
    for name, rule in config['rules'].items():
        if not rule['enabled']:
            continue
        if 'scope' not in rule:
            # Unscoped rules read the observed bucket. A bucket that begins before the stored retention boundary
            # may be missing its oldest events, so no fixed metric (count, ratio, gap) can be trusted: hold it.
            if min_valid_start and bucket_start < _time(min_valid_start):
                scoped[name] = [(observed, True)]
            continue
        scope = rule['scope']
        if scope['type'] == 'time_window':
            begin = end - timedelta(seconds=scope['seconds'])
            window = aggregate_window(events, api_id, actor, begin.isoformat(), scope['seconds'], config=config,
                                      path_query_routes=path_query_routes, _event_time=event_time)
            scoped[name] = [(window, bool(min_valid_start and begin < _time(min_valid_start)))]
            used.extend(item for item in events if item['api_id'] == api_id and item['actor'] == actor
                        and begin <= event_time(item['timestamp']) < end)
        else:
            eligible = [item for item in events if item['api_id'] == api_id and item['actor'] == actor
                        and event_time(item['timestamp']) < end
                        and (not min_valid_start or event_time(item['timestamp']) >= _time(min_valid_start))]
            ordered = sorted(eligible, key=lambda item: (event_time(item['timestamp']), str(item.get('record_id')),
                                                       item['status']))
            scoped[name] = []
            for index, item in enumerate(ordered):
                stamp = event_time(item['timestamp'])
                if not bucket_start <= stamp < end:
                    continue
                # Incomplete prefixes all mean "missing history". Keep the longest one:
                # it covers the same events and preserves uncertainty before a full window.
                if index + 1 < len(ordered) and index + 2 < scope['count']:
                    continue
                selected = ordered[max(0, index + 1 - scope['count']):index + 1]
                window = aggregate_window(selected, api_id, actor, start, seconds, config=config,
                                          last_requests=scope['count'], lookback_start='0001-01-01T00:00:00+00:00',
                                          path_query_routes=path_query_routes, _event_time=event_time)
                window['selected_start'] = selected[0]['timestamp']
                window['selected_end'] = selected[-1]['timestamp']
                scoped[name].append((window, len(selected) < scope['count']))
                used.extend(selected)
    result = evaluate(observed, config, scoped=scoped)
    # Repeated equal-valued requests retain their multiplicity; shared scope evidence is counted once.
    used_ids = {id(item) for item in used}
    return observed, result, [item for item in events if id(item) in used_ids]


def run_replay(events: list[dict], *, api_id: str, actor: str,
               observed_start: str, duration_seconds: int | None = None, config: dict | None = None,
               path_query_routes: dict | None = None) -> dict:
    """Evaluate one observed window against fixed rules; no network requests, no baseline."""
    rules_config = deepcopy(validate_rules(config)) if config is not None else load_rules()
    if duration_seconds is None:
        duration_seconds = rules_config["window_seconds"]
    observed, result, _ = evaluate_events(events, api_id=api_id, actor=actor, start=observed_start,
                                          seconds=duration_seconds, config=rules_config,
                                          path_query_routes=path_query_routes)
    return {**result,
            "observed": {"requests": observed["requests"], "distinct_ids": observed["distinct_ids"]},
            "observed_variables": observed_variables(observed, rules_config)}
