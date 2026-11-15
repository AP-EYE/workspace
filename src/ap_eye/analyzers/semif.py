"""SemIf (formerly OpenJev) first-stage analyzer: scores a window as normal / suspect / insufficient.

SemIf is an independent MIT project that reads option scores from an open model. It is not the
official TypeSafe Jev service. Install it separately (``pip install -e '.[llamacpp]'`` from
https://github.com/TheoLeeCJ/SemIf, commit 1f2dea3) and point three environment variables at a
local GGUF and tokenizer folder. Without them the analyzer reports ``unavailable``.

    AP_EYE_SEMIF_GGUF       path to the GGUF file
    AP_EYE_SEMIF_TOKENIZER  folder with the pinned reference tokenizer
    AP_EYE_SEMIF_REVISION   revision label for that tokenizer
    AP_EYE_SEMIF_THRESHOLD  optional, default 0.05
    AP_EYE_SEMIF_THREADS    optional CPU threads

Input is the vector form of ``contract.py``. The score is ``1 - P(normal)``, so "suspect" and
"insufficient" both count toward an anomaly: the first stage prefers false alarms over misses.
SemIf probabilities are conditional option scores, not calibrated confidence, and the threshold
is an unvalidated placeholder until it is set from reviewed evaluation cases.
"""

from __future__ import annotations

import os
import statistics
from typing import Any, Callable

from .contract import Analyzer, AnalyzerUnavailable, make_result

NAME = "semif-first-stage"
VERSION = "0.1.0"
OPTIONS = ("normal", "suspect", "insufficient")
# Exploratory finding (Qwen3-4B Q4_K_M, a handful of hand-made windows, not an evaluation):
# with numeric usual/observed values the model answered "suspect" for every window, even one
# identical to the usual values apart from rounding. Giving it precomputed ratios fixed that case
# but it then called a 60x object-count jump "normal". Numeric comparison should be done in code
# (the official Jev limits page says the same); keep this adapter for semantic fields and for
# comparison runs, not as the only numeric detector.
QUESTION = "Is this API request a candidate for broken object level authorization that needs deeper review?"
OPTION_TEXT = (
    "Consistent with the endpoint's usual behavior; no sign of accessing another user's object.",
    "Deviates from usual behavior in a way that suggests accessing another user's object.",
    "The evidence is insufficient to decide.",
)
DEFAULT_THRESHOLD = 0.05  # ponytail: placeholder, set from reviewed cases before trusting it

_loaded: dict[str, Any] = {}


def build_row(data: dict, row_id: str = "window") -> dict:
    """Turn a vector analyzer input into one SemIf decision row."""
    names, baseline, observed = data["features"], data["baseline_windows"], data["observed_window"]
    usual = {}
    for index, name in enumerate(names):
        column = [row[index] for row in baseline]
        if column:
            usual[name] = {"median": statistics.median(column), "max": max(column)}
    state = {"api": data["api_id"], "baseline_windows": len(baseline),
             "observed": dict(zip(names, observed)), "usual": usual}
    return {"id": row_id, "state": state, "question": QUESTION,
            "options": [{"id": key, "description": text} for key, text in zip(OPTIONS, OPTION_TEXT)]}


def _load_scorer() -> Callable[[dict], dict]:
    """Load SemIf once per process; raise AnalyzerUnavailable when it is not set up."""
    if "score" in _loaded:
        return _loaded["score"]
    gguf, tokenizer, revision = (os.environ.get(f"AP_EYE_SEMIF_{key}") for key in ("GGUF", "TOKENIZER", "REVISION"))
    if not (gguf and tokenizer and revision):
        raise AnalyzerUnavailable("set AP_EYE_SEMIF_GGUF, AP_EYE_SEMIF_TOKENIZER and AP_EYE_SEMIF_REVISION")
    try:
        from semif_phase1 import llamacpp_backend
    except ImportError as error:
        raise AnalyzerUnavailable("semif_phase1 is not installed") from error
    threads = os.environ.get("AP_EYE_SEMIF_THREADS")
    model, tokenizer_obj, metadata = llamacpp_backend.load_model(
        tokenizer, revision, gguf, threads=int(threads) if threads else None, context_tokens=2048)
    _loaded["score"] = lambda row: llamacpp_backend.score(model, tokenizer_obj, row, metadata, 2048)
    return _loaded["score"]


def make_analyzer(score_row: Callable[[dict], dict] | None = None, threshold: float | None = None) -> Analyzer:
    """Build the analyzer. ``score_row`` can be replaced in tests; default loads SemIf lazily."""

    def run(data: dict) -> dict:
        if data.get("input_kind"):
            raise ValueError("semif-first-stage needs the vector input (features and windows)")
        if not data["baseline_windows"]:
            raise AnalyzerUnavailable("no baseline windows to compare with")
        limit = threshold if threshold is not None else float(os.environ.get("AP_EYE_SEMIF_THRESHOLD", DEFAULT_THRESHOLD))
        result = (score_row or _load_scorer())(build_row(data))
        probabilities = dict(zip(OPTIONS, result["probabilities"]))
        score = 1.0 - probabilities["normal"]
        decision = max(probabilities, key=probabilities.get)
        return make_result(
            NAME, VERSION, data["api_id"], "ok", score=score, threshold=limit, anomalous=score > limit,
            detail={"method": "SemIf option scores (not the official Jev service)", "decision": decision,
                    "probabilities": probabilities, "input_tokens": result.get("input_tokens"),
                    "total_seconds": result.get("total_seconds"), "model": result.get("model"),
                    "meaning": "uncalibrated option score; an anomaly signal, never a BOLA verdict"})

    return Analyzer(NAME, VERSION, run)
