"""Load and validate declarative traffic rules; never evaluate code from JSON."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime
from math import isfinite
from pathlib import Path

DEFAULT_RULES = Path(__file__).with_name("rules.json")
FIXED_EVENT_METRICS = {
    "fixed_status_401_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 401},
    "fixed_status_403_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 403},
    "fixed_status_404_count": {"aggregate": "count_if", "field": "status", "compare": "eq", "value": 404},
    "fixed_status_5xx_count": {"aggregate": "count_if", "field": "status", "compare": "gte", "value": 500},
    "fixed_missing_object_id_count": {"aggregate": "count_if", "field": "record_id", "compare": "eq", "value": None},
    "fixed_distinct_status_count": {"aggregate": "distinct", "field": "status"},
    "fixed_request_span_seconds": {"aggregate": "span_seconds", "field": "timestamp"},
    "fixed_avg_status": {"aggregate": "avg", "field": "status"},
    "fixed_min_status": {"aggregate": "min", "field": "status"},
    "fixed_max_status": {"aggregate": "max", "field": "status"},
}
METRICS = {"requests", "distinct_ids", "distinct_ratio", "median_gap_seconds", "error_ratio"} | FIXED_EVENT_METRICS.keys()
RESERVED_WINDOW_FIELDS = METRICS | {"api_id", "actor", "start", "end", "duration_seconds", "identified_requests"}
IDENTIFIER = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
ARITHMETIC = {"add", "sub", "mul", "div"}
EVENT_FIELDS = {"timestamp": "time", "api_id": "text", "actor": "text",
                "record_id": "identifier", "status": "number"}


def rule_info(config: dict) -> dict:
    """Snapshot evaluated rule labels and bounded comparison definitions, not raw events."""
    def limit_ids(node: object) -> set[str]:
        if isinstance(node, dict):
            return ({node['limit']} if 'limit' in node else set()).union(
                *(limit_ids(value) for value in node.values()))
        if isinstance(node, list):
            return set().union(*(limit_ids(value) for value in node))
        return set()

    result = {}
    for rule_id, rule in config['rules'].items():
        shape = 'all' if 'all' in rule else 'when'
        conditions = deepcopy(rule[shape])
        result[rule_id] = {'name': rule.get('description', ''), 'enabled': rule['enabled'],
                           'alert': rule['alert'], shape: conditions,
                           'limit_definitions': {key: deepcopy(config['limits'][key])
                                                 for key in sorted(limit_ids(conditions))}}
    return result


def _validate_event_variables(definitions: dict) -> None:
    """Expose only the normalized request-event fields as typed window aggregates."""
    if not isinstance(definitions, dict) or len(definitions) > 64:
        raise ValueError("invalid event variables")
    for name, spec in definitions.items():
        if (not isinstance(name, str) or not IDENTIFIER.fullmatch(name) or name in RESERVED_WINDOW_FIELDS
                or not isinstance(spec, dict)):
            raise ValueError("invalid event variable")
        aggregate = spec.get("aggregate")
        seconds = spec.get("window_seconds")
        if seconds is not None and (type(seconds) is not int or not 1 <= seconds <= 86400):
            raise ValueError(f"invalid variable window for {name}")
        fields = set(spec) - {"window_seconds"}
        if aggregate == "count" and fields == {"aggregate"}:
            continue
        field = spec.get("field")
        if not isinstance(field, str) or field not in EVENT_FIELDS:
            raise ValueError(f"invalid event field for {name}")
        kind = EVENT_FIELDS[field]
        if aggregate == "distinct" and fields == {"aggregate", "field"}:
            continue
        if (aggregate == "span_seconds" and kind == "time"
                and fields == {"aggregate", "field"}):
            continue
        if (aggregate in ("sum", "avg", "min", "max") and kind == "number"
                and fields == {"aggregate", "field"}):
            continue
        if aggregate == "count_if" and fields == {"aggregate", "field", "compare", "value"}:
            op, value = spec["compare"], spec["value"]
            if not isinstance(op, str) or op not in ({"eq", "ne", "gt", "gte", "lt", "lte"}
                                                     if kind == "number" else {"eq", "ne"}):
                raise ValueError(f"invalid event comparison for {name}")
            if kind == "number" and (type(value) not in (int, float) or not isfinite(value)):
                raise ValueError(f"invalid event comparison value for {name}")
            if kind == "text" and not isinstance(value, str):
                raise ValueError(f"invalid event comparison value for {name}")
            if kind == "identifier" and value is not None and type(value) not in (str, int):
                raise ValueError(f"invalid event comparison value for {name}")
            if kind == "time":
                if not isinstance(value, str):
                    raise ValueError(f"invalid event comparison value for {name}")
                try:
                    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError as error:
                    raise ValueError(f"invalid event comparison value for {name}") from error
                if stamp.utcoffset() is None:
                    raise ValueError(f"event comparison needs a timezone for {name}")
            continue
        raise ValueError(f"invalid event aggregate for {name}")


def _validate_derived(definitions: dict, source_metrics: set[str]) -> None:
    """Accept only bounded arithmetic trees over known numeric metrics; reject cycles."""
    if not isinstance(definitions, dict) or len(definitions) > 64:
        raise ValueError("invalid derived metrics")
    if any(not isinstance(name, str) or not IDENTIFIER.fullmatch(name) or name in source_metrics or name in RESERVED_WINDOW_FIELDS
           for name in definitions):
        raise ValueError("invalid derived metric name")
    checked = {}
    visiting = set()
    nodes = 0

    def visit(name: str) -> int:
        if name in visiting:
            raise ValueError("cyclic derived metrics")
        if name in checked:
            return checked[name]
        visiting.add(name)
        height = expression(definitions[name])
        visiting.remove(name)
        if height > 16:
            raise ValueError("derived metric nesting too deep")
        checked[name] = height
        return height

    def expression(node: dict) -> int:
        nonlocal nodes
        nodes += 1
        if nodes > 512 or not isinstance(node, dict):
            raise ValueError("invalid derived expression size")
        if set(node) == {"metric"}:
            metric = node["metric"]
            if not isinstance(metric, str):
                raise ValueError("invalid metric reference")
            if metric in source_metrics:
                return 1
            if metric not in definitions:
                raise ValueError("unknown metric reference")
            return 1 + visit(metric)
        if set(node) == {"const"}:
            value = node["const"]
            if type(value) not in (int, float) or not isfinite(value) or abs(value) > 1e12:
                raise ValueError("invalid derived constant")
            return 1
        if set(node) == {"op", "args"}:
            args = node["args"]
            if (not isinstance(node["op"], str) or node["op"] not in ARITHMETIC
                    or not isinstance(args, list) or len(args) != 2):
                raise ValueError("invalid derived operation")
            return 1 + max(expression(arg) for arg in args)
        raise ValueError("invalid derived expression")

    for name in definitions:
        visit(name)


def _validate_when(node: dict, metrics: set[str], limits: dict) -> None:
    """Validate a bounded boolean tree whose comparisons use numeric expressions."""
    nodes = 0

    def checked(value: dict, depth: int) -> set:
        nonlocal nodes
        nodes += 1
        if nodes > 512 or depth > 16 or not isinstance(value, dict):
            raise ValueError("invalid rule expression size")
        return set(value)

    def numeric(value: dict, depth: int) -> None:
        keys = checked(value, depth)
        if keys in ({"metric"}, {"limit"}):
            key, names = ("metric", metrics) if "metric" in value else ("limit", limits)
            if not isinstance(value[key], str) or value[key] not in names:
                raise ValueError("unknown rule operand")
            return
        if keys == {"const"}:
            constant = value["const"]
            if type(constant) not in (int, float) or not isfinite(constant) or abs(constant) > 1e12:
                raise ValueError("invalid rule constant")
            return
        if keys == {"op", "args"} and isinstance(value["op"], str) and value["op"] in ARITHMETIC:
            args = value["args"]
            if not isinstance(args, list) or len(args) != 2:
                raise ValueError("invalid arithmetic args")
            for arg in args:
                numeric(arg, depth + 1)
            return
        raise ValueError("invalid numeric rule expression")

    def boolean(value: dict, depth: int) -> None:
        keys = checked(value, depth)
        if keys != {"op", "args"} or not isinstance(value["op"], str):
            raise ValueError("invalid comparison expression")
        op, args = value["op"], value["args"]
        if not isinstance(args, list):
            raise ValueError("invalid comparison args")
        if op in {"gt", "gte", "lt", "lte", "eq", "ne"} and len(args) == 2:
            for arg in args:
                numeric(arg, depth + 1)
        elif op in {"and", "or"} and 2 <= len(args) <= 16:
            for arg in args:
                boolean(arg, depth + 1)
        elif op == "not" and len(args) == 1:
            boolean(args[0], depth + 1)
        else:
            raise ValueError("invalid boolean rule expression")

    boolean(node, 1)


def validate_rules(config: dict) -> dict:
    """Reject unknown operators, metrics and keys before a rule is applied."""
    if not isinstance(config, dict) or set(config) != {"version", "window_seconds", "min_normal_windows", "event_variables", "derived_metrics", "limits", "rules"}:
        raise ValueError("invalid rules document fields")
    if type(config["version"]) is not int or config["version"] != 1:
        raise ValueError("unsupported rules version")
    for field in ("window_seconds", "min_normal_windows"):
        if type(config[field]) is not int or not 1 <= config[field] <= 86400:
            raise ValueError(f"invalid {field}")
    event_variables = config["event_variables"]
    _validate_event_variables(event_variables)
    source_metrics = METRICS | event_variables.keys()
    derived = config["derived_metrics"]
    _validate_derived(derived, source_metrics)
    metrics = source_metrics | derived.keys()
    # Longer lookbacks overlap adjacent baseline samples and extend beyond the
    # operator-confirmed normal intervals. Do not calibrate them as independent windows.
    longer = {name for name, spec in event_variables.items()
              if spec.get("window_seconds", config["window_seconds"]) > config["window_seconds"]}
    def uses_longer_window(metric: str) -> bool:
        if metric in longer:
            return True
        def referenced(node: dict) -> bool:
            if "metric" in node:
                return uses_longer_window(node["metric"])
            return any(referenced(arg) for arg in node.get("args", []))
        return metric in derived and referenced(derived[metric])
    limits = config["limits"]
    if not isinstance(limits, dict) or not 1 <= len(limits) <= 64:
        raise ValueError("invalid baseline limit names")
    for name, limit in limits.items():
        if (not isinstance(name, str) or not IDENTIFIER.fullmatch(name)
                or not isinstance(limit, dict) or set(limit) != {"metric", "quantile"}
                or not isinstance(limit["metric"], str) or limit["metric"] not in metrics
                or type(limit["quantile"]) not in (int, float)
                or not 0 < limit["quantile"] < 1):
            raise ValueError(f"invalid baseline limit {name}")
        if uses_longer_window(limit["metric"]):
            raise ValueError(f"variable window exceeds confirmed baseline interval: {name}")
    rules = config["rules"]
    if not isinstance(rules, dict) or not 1 <= len(rules) <= 64:
        raise ValueError("invalid rule names")
    for name, rule in rules.items():
        if (not isinstance(name, str) or not IDENTIFIER.fullmatch(name)
                or not isinstance(rule, dict) or set(rule) - {"description"} not in ({"enabled", "alert", "all"},
                                                                                     {"enabled", "alert", "when"})
                or ("description" in rule and (not isinstance(rule["description"], str)
                                               or not 1 <= len(rule["description"].strip()) <= 200))
                or type(rule["enabled"]) is not bool or type(rule["alert"]) is not bool):
            raise ValueError(f"invalid rule {name}")
        if "when" in rule:
            _validate_when(rule["when"], metrics, limits)
            continue
        if not isinstance(rule["all"], list) or not 1 <= len(rule["all"]) <= 16:
            raise ValueError(f"invalid rule {name}")
        for condition in rule["all"]:
            if (not isinstance(condition, dict) or set(condition) not in ({"metric", "op", "limit"},
                                                                          {"metric", "op", "value"})
                    or not isinstance(condition["metric"], str) or condition["metric"] not in metrics
                    or condition["op"] not in ("gt", "gte", "eq", "lte", "lt")
                    or ("limit" in condition and (
                        not isinstance(condition["limit"], str) or condition["limit"] not in limits
                        or limits[condition["limit"]]["metric"] != condition["metric"]))
                    or ("value" in condition and (
                        type(condition["value"]) not in (int, float)
                        or not isfinite(condition["value"]) or abs(condition["value"]) > 1e12))):
                raise ValueError(f"invalid condition in {name}")
    return config


def load_rules(path: Path | None = None) -> dict:
    """Read one config snapshot; callers may reload after an administrator changes the file."""
    with (path or DEFAULT_RULES).open(encoding="utf-8") as source:
        return validate_rules(json.load(source))
