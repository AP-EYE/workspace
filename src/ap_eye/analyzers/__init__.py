"""Analyzer connector: the common input/result contract and the built-in baseline analyzer."""

from .baseline import DEFAULT_ANALYZER, DEFAULT_NAME, DEFAULT_VERSION
from .contract import (RESULT_KEYS, STATUSES, Analyzer, AnalyzerUnavailable, build_event_input, build_input, check_result,
                       make_result, run_analyzer, run_analyzers, validate_input)

__all__ = [
    "DEFAULT_ANALYZER", "DEFAULT_NAME", "DEFAULT_VERSION", "RESULT_KEYS", "STATUSES", "Analyzer",
    "AnalyzerUnavailable", "build_event_input", "build_input", "check_result", "make_result", "run_analyzer", "run_analyzers",
    "validate_input",
]
