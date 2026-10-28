"""Analyzer connector: the common input/result contract and the built-in baseline analyzer."""

from .baseline import BASELINE_ANALYZER, BASELINE_NAME, BASELINE_VERSION
from .contract import (RESULT_KEYS, STATUSES, Analyzer, AnalyzerUnavailable, build_input, check_result,
                       make_result, run_analyzer, run_analyzers, validate_input)

__all__ = [
    "BASELINE_ANALYZER", "BASELINE_NAME", "BASELINE_VERSION", "RESULT_KEYS", "STATUSES", "Analyzer",
    "AnalyzerUnavailable", "build_input", "check_result", "make_result", "run_analyzer", "run_analyzers",
    "validate_input",
]
