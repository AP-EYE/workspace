"""Mock analyzer tests (#48): connected, disconnected and failing analyzer keep the baseline flow."""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

import _path  # noqa: F401  (adds src/ to the import path)
import mock_analyzer
import train_mock_analyzer
from ap_eye.analyzers import BASELINE_ANALYZER, build_input, run_analyzer, run_analyzers
from run_demo import analyze_behavior

TRAFFIC = json.loads((Path(__file__).resolve().parent / "fixtures" / "traffic.json").read_text(encoding="utf-8"))

try:
    import sklearn  # noqa: F401
    HAS_SKLEARN = True
except ImportError:
    HAS_SKLEARN = False


def mode(value: str):
    return mock.patch.dict(os.environ, {mock_analyzer.MODE_ENV: value})


class MockAnalyzerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        train_mock_analyzer.main()

    def setUp(self) -> None:
        self.data = build_input(TRAFFIC)

    @unittest.skipUnless(HAS_SKLEARN, "scikit-learn not installed")
    def test_connected_model_returns_contract_result(self) -> None:
        with mode("on"):
            result = run_analyzer(mock_analyzer.MOCK_ANALYZER, self.data)
        self.assertEqual((result["status"], result["analyzer"], result["version"]), ("ok", "mock-iforest", "0.1.0"))
        self.assertTrue(result["anomalous"])
        self.assertEqual(result["detail"]["notice"], "모의 분석기, 정확도 평가 아님")
        self.assertEqual(result["detail"]["model"], "IsolationForest")

    @unittest.skipUnless(HAS_SKLEARN, "scikit-learn not installed")
    def test_normal_window_scores_lower(self) -> None:
        with mode("on"):
            unusual = run_analyzer(mock_analyzer.MOCK_ANALYZER, self.data)
            usual = run_analyzer(mock_analyzer.MOCK_ANALYZER, build_input({**TRAFFIC, "observed_window": [4, 2]}))
        self.assertLess(usual["score"], unusual["score"])
        self.assertFalse(usual["anomalous"])

    def test_off_is_unavailable(self) -> None:
        with mode("off"):
            result = run_analyzer(mock_analyzer.MOCK_ANALYZER, self.data)
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("꺼져", result["error"])

    def test_forced_failure_is_error(self) -> None:
        with mode("error"):
            result = run_analyzer(mock_analyzer.MOCK_ANALYZER, self.data)
        self.assertEqual(result["status"], "error")
        self.assertIn("강제 오류", result["error"])

    def test_missing_model_file_is_unavailable(self) -> None:
        with mode("on"), mock.patch.object(mock_analyzer, "MODEL_PATH", Path(__file__).with_name("no-such-model.joblib")):
            result = run_analyzer(mock_analyzer.MOCK_ANALYZER, self.data)
        self.assertEqual(result["status"], "unavailable")

    @unittest.skipUnless(HAS_SKLEARN, "scikit-learn not installed")
    def test_feature_mismatch_is_error(self) -> None:
        data = {**self.data, "features": ["requests_per_window", "error_rate"]}
        with mode("on"):
            result = run_analyzer(mock_analyzer.MOCK_ANALYZER, data)
        self.assertEqual(result["status"], "error")

    def test_failure_keeps_baseline_flow(self) -> None:
        for value, status in (("off", "unavailable"), ("error", "error")):
            with mode(value):
                anomaly, results = analyze_behavior(TRAFFIC)
            self.assertEqual([item["status"] for item in results], ["ok", status])
            self.assertEqual((anomaly["score"], anomaly["threshold"], anomaly["anomalous"]), (18.385, 2.0, True))
            self.assertEqual(results[0], run_analyzer(BASELINE_ANALYZER, self.data))

    def test_both_analyzers_get_the_same_input(self) -> None:
        seen = []
        recorder = mock_analyzer.Analyzer("recorder", "0", lambda d: seen.append(d) or mock_analyzer.make_result(
            "recorder", "0", d["api_id"], "ok", score=0.0, threshold=1.0, anomalous=False))
        run_analyzers([BASELINE_ANALYZER, recorder], self.data)
        self.assertEqual(seen, [self.data])


if __name__ == "__main__":
    unittest.main()
