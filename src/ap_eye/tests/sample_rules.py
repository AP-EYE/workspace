"""Fixed-value rule fixtures for #141 tests (replaces the removed calibrated legacy_rules)."""
from ap_eye.analyzers.rule_config import validate_rules


def fixed_rules() -> dict:
    """A named fixed-value ruleset used where tests previously relied on calibrated baselines."""
    return validate_rules({
        "version": 1, "window_seconds": 300,
        "event_variables": {
            "recent_requests": {"aggregate": "count"},
            "recent_errors": {"aggregate": "count_if", "field": "status", "compare": "gte", "value": 400}},
        "derived_metrics": {},
        "rules": {
            "many_objects": {"enabled": True, "alert": True, "all": [
                {"metric": "distinct_ids", "op": "gte", "value": 10}]},
            "burst": {"enabled": True, "alert": False, "all": [
                {"metric": "requests", "op": "gte", "value": 10}]}}})
