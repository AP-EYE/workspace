"""Built-in HTTP event rule analyzer."""

from __future__ import annotations

from .contract import Analyzer, make_result
from .behavior_rules import run_replay

DEFAULT_NAME = "baseline-rules"
DEFAULT_VERSION = "1.0.0"


def _rule_baseline(data: dict) -> dict:
    if data.get("input_kind") != "http-events-v1":
        raise ValueError("baseline-rules requires normalized HTTP events")
    result = run_replay(data["events"], api_id=data["api_id"], actor=data["actor"],
                        normal_starts=data["normal_starts"], observed_start=data["observed_start"])
    detail = {"method": "calibrated HTTP behavior rules", "actor": data["actor"],
              "start": result["start"], "signals": result["signals"], "meaning": result["meaning"],
              "rule_status": result["status"], "normal_request_counts": result["normal_request_counts"],
              "observed": result["observed"]}
    if result["status"] != "ok":
        return make_result(DEFAULT_NAME, DEFAULT_VERSION, data["api_id"], "unavailable",
                           error=result["reason"], detail=detail)
    return make_result(DEFAULT_NAME, DEFAULT_VERSION, data["api_id"], "ok",
                       score=float(result["alert"]), threshold=0.0, anomalous=result["alert"], detail=detail)


DEFAULT_ANALYZER = Analyzer(DEFAULT_NAME, DEFAULT_VERSION, _rule_baseline)
