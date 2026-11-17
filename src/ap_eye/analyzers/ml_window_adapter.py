"""Adapter from an aggregated behavior window to the analyzer vector contract (#175).

``error_ratio`` here is *not* a generic error rate: in ``behavior_rules.aggregate_window``
it is specifically the ratio of 403 and 404 responses, not all 4xx/5xx.
"""
from __future__ import annotations

# Boundary notes (read before reusing this adapter):
# * Missing-value convention. The real producer, ``behavior_rules.aggregate_window``, reports an
#   uncomputable value as ``None`` and never as -1. This adapter stops at ``None`` (-> ``None`` return,
#   i.e. ``insufficient_data``) before any model or DB access. The separate common-screening module
#   ``ap_eye/screening/features.py`` (#172/#174) uses ``MISSING = -1`` with its own present()/
#   validate_window() handling; that is a different pipeline and its convention does NOT apply here.
#   Importing it here would be unsafe: PyOD detectors have no present()-aware exclusion, so a raw -1
#   would be scored as a real negative measurement.
#   Caveat: this adapter does NOT defensively reject a raw -1 if some other future caller handed one in
#   (only ``None`` is gated). No such caller exists today; add an explicit guard if one ever appears.
# * Feature naming. These four features (requests / distinct_ratio / median_gap_seconds / error_ratio,
#   where error_ratio is specifically the 403+404 ratio) differ from the #172/#174 common-screening
#   feature set. Names and dimension are intentionally NOT changed in this PR; convergence will be
#   reconsidered once the #174 feature contract is finalized (it is still a recommendation in docs,
#   not a settled implementation contract).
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
