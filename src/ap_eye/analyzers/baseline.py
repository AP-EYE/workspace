"""Built-in baseline analyzer ``baseline-1nn``: one-nearest-neighbor novelty distance (#47)."""

from __future__ import annotations

import math

from .contract import Analyzer, make_result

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
