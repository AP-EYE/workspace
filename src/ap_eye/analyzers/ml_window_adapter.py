"""Adapter from an aggregated behavior window to the analyzer vector contract (#175).

``error_ratio`` here is *not* a generic error rate: in ``behavior_rules.aggregate_window``
it is specifically the ratio of 403 and 404 responses, not all 4xx/5xx.
"""
from __future__ import annotations

WINDOW_FEATURES = ("requests", "distinct_ratio", "median_gap_seconds", "error_ratio")
_NULLABLE = ("distinct_ratio", "median_gap_seconds", "error_ratio")


def window_to_vector(window: dict) -> dict | None:
    """Return a vector-contract input for ``window``, or ``None`` if it can't be scored.

    ``None`` is returned when distinct_ratio, median_gap_seconds or error_ratio is None.
    A missing value is never replaced by 0, because that would claim an observation that
    does not exist. ``requests`` is always present per ``aggregate_window``; 0 is a real value.
    ``error_ratio`` is the 403+404 ratio (see module docstring). The input is not mutated,
    and no distinct_ids, actor or raw object ID is copied.
    """
    if any(window[name] is None for name in _NULLABLE):
        return None
    return {"api_id": window["api_id"], "features": list(WINDOW_FEATURES), "baseline_windows": [],
            "observed_window": [window[name] for name in WINDOW_FEATURES]}
