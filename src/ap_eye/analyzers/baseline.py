"""Built-in event-rule baseline and legacy vector 1-NN for the frozen demo."""

from __future__ import annotations

import math

from .contract import Analyzer, make_result
from .behavior_rules import run_replay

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

DEFAULT_NAME = "baseline-rules"
DEFAULT_VERSION = "1.0.0"


def _rule_baseline(data: dict) -> dict:
    if data.get("input_kind") != "http-events-v1":
        raise ValueError("baseline-rules requires normalized HTTP events")
    result = run_replay(data["events"], api_id=data["api_id"], actor=data["actor"],
                        normal_starts=data["normal_starts"], observed_start=data["observed_start"])
    detail = {"method": "calibrated HTTP behavior rules", "actor": data["actor"],
              "start": result["start"], "signals": result["signals"], "meaning": result["meaning"],
              "rule_status": result["status"]}
    if result["status"] != "ok":
        return make_result(DEFAULT_NAME, DEFAULT_VERSION, data["api_id"], "unavailable",
                           error=result["reason"], detail=detail)
    return make_result(DEFAULT_NAME, DEFAULT_VERSION, data["api_id"], "ok",
                       score=float(result["alert"]), threshold=0.0, anomalous=result["alert"], detail=detail)


DEFAULT_ANALYZER = Analyzer(DEFAULT_NAME, DEFAULT_VERSION, _rule_baseline)
