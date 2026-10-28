"""Analyzer contract tests (#47): baseline values unchanged, failure states never stop the flow."""

import json
import math
import unittest
from pathlib import Path

from ap_eye.analyzers import (BASELINE_ANALYZER, Analyzer, AnalyzerUnavailable, build_input, check_result,
                              make_result, run_analyzer, run_analyzers)
from ap_eye.pipeline import analyze_behavior

TRAFFIC = json.loads((Path(__file__).resolve().parent / "data" / "traffic.json").read_text(encoding="utf-8"))


class BaselineAnalyzerTests(unittest.TestCase):
    def test_values_match_previous_dashboard(self) -> None:
        # Values shown before #47 (distance 18.385, threshold 2.0, anomalous).
        result = run_analyzer(BASELINE_ANALYZER, build_input(TRAFFIC))
        self.assertEqual(result["status"], "ok")
        self.assertEqual((result["score"], result["threshold"], result["anomalous"]), (18.385, 2.0, True))
        self.assertEqual((result["analyzer"], result["version"]), ("baseline-1nn", "1.0.0"))
        self.assertIsNone(result["error"])

    def test_dashboard_anomaly_shape_unchanged(self) -> None:
        anomaly, results = analyze_behavior(TRAFFIC, [BASELINE_ANALYZER])
        self.assertEqual(anomaly, {
            "api_id": "GET /api/records/{recordId}", "method": "one-nearest-neighbor novelty baseline",
            "features": ["requests_per_window", "distinct_record_ids_per_window"],
            "baseline_windows": TRAFFIC["baseline_windows"], "baseline_window_count": 8,
            "observed_window": [18, 16], "score": 18.385, "threshold": 2.0, "anomalous": True,
            "meaning": "A traffic deviation; it does not establish an authorization flaw.",
        })
        self.assertEqual(results[0]["analyzer"], "baseline-1nn")
        self.assertEqual(results[0]["status"], "ok")

    def test_normal_window_is_not_anomalous(self) -> None:
        data = build_input({**TRAFFIC, "observed_window": [4, 2]})
        result = run_analyzer(BASELINE_ANALYZER, data)
        self.assertEqual((result["status"], result["anomalous"]), ("ok", False))

    def test_too_few_windows_is_error(self) -> None:
        data = build_input({**TRAFFIC, "baseline_windows": [[3, 2], [4, 2]]})
        result = run_analyzer(BASELINE_ANALYZER, data)
        self.assertEqual(result["status"], "error")
        self.assertIsNone(result["score"])


class ContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = build_input(TRAFFIC)

    def test_unavailable_analyzer(self) -> None:
        def offline(_data: dict) -> dict:
            raise AnalyzerUnavailable("endpoint not configured")
        result = run_analyzer(Analyzer("org-ml", "0.1", offline), self.data)
        self.assertEqual((result["status"], result["error"]), ("unavailable", "endpoint not configured"))
        self.assertIsNone(result["anomalous"])

    def test_crashing_analyzer_is_error(self) -> None:
        def crash(_data: dict) -> dict:
            raise RuntimeError("model file missing")
        result = run_analyzer(Analyzer("org-ml", "0.1", crash), self.data)
        self.assertEqual(result["status"], "error")
        self.assertIn("model file missing", result["error"])

    def test_contract_violation_is_error(self) -> None:
        bad_outputs = [
            {"score": 1.0},                                                                  # missing fields
            make_result("org-ml", "0.1", self.data["api_id"], "ok", score=float("nan"), threshold=1.0, anomalous=True),
            make_result("org-ml", "0.1", self.data["api_id"], "ok", score=1.0, threshold=1.0, anomalous="yes"),
            make_result("other", "0.1", self.data["api_id"], "ok", score=1.0, threshold=1.0, anomalous=False),
            {**make_result("org-ml", "0.1", self.data["api_id"], "ok"), "status": "warning"},
            make_result("org-ml", "0.1", self.data["api_id"], "error"),                      # error without reason
        ]
        for output in bad_outputs:
            result = run_analyzer(Analyzer("org-ml", "0.1", lambda _d, o=output: o), self.data)
            self.assertEqual(result["status"], "error", output)
            self.assertTrue(result["error"].startswith("contract violation"), result["error"])

    def test_bad_input_is_error_not_exception(self) -> None:
        result = run_analyzer(BASELINE_ANALYZER, {**self.data, "observed_window": [1]})
        self.assertEqual(result["status"], "error")

    def test_one_failure_does_not_stop_others(self) -> None:
        def crash(_data: dict) -> dict:
            raise RuntimeError("boom")
        results = run_analyzers([BASELINE_ANALYZER, Analyzer("org-ml", "0.1", crash)], self.data)
        self.assertEqual([item["status"] for item in results], ["ok", "error"])

    def test_every_result_has_contract_fields(self) -> None:
        result = run_analyzer(BASELINE_ANALYZER, self.data)
        self.assertIsNone(check_result(result, "baseline-1nn", "1.0.0", self.data["api_id"]))
        self.assertTrue(math.isfinite(result["score"]))


if __name__ == "__main__":
    unittest.main()
