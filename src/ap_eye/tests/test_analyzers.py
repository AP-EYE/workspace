"""Analyzer contract tests (#47): baseline values unchanged, failure states never stop the flow."""

import json
import math
import unittest
from pathlib import Path

from ap_eye.analyzers import (Analyzer, AnalyzerUnavailable, build_input, check_result,
                              make_result, run_analyzer, run_analyzers)

TRAFFIC = json.loads((Path(__file__).resolve().parent / "data" / "traffic.json").read_text(encoding="utf-8"))


SAMPLE_ANALYZER = Analyzer("sample-vector", "0.1", lambda data: make_result(
    "sample-vector", "0.1", data["api_id"], "ok", score=1.0, threshold=0.0, anomalous=True))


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
        result = run_analyzer(SAMPLE_ANALYZER, {**self.data, "observed_window": [1]})
        self.assertEqual(result["status"], "error")

    def test_one_failure_does_not_stop_others(self) -> None:
        def crash(_data: dict) -> dict:
            raise RuntimeError("boom")
        results = run_analyzers([SAMPLE_ANALYZER, Analyzer("org-ml", "0.1", crash)], self.data)
        self.assertEqual([item["status"] for item in results], ["ok", "error"])

    def test_every_result_has_contract_fields(self) -> None:
        result = run_analyzer(SAMPLE_ANALYZER, self.data)
        self.assertIsNone(check_result(result, "sample-vector", "0.1", self.data["api_id"]))
        self.assertTrue(math.isfinite(result["score"]))


if __name__ == "__main__":
    unittest.main()
