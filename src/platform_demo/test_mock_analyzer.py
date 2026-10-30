"""Rule analyzer and mock ML adapter integration tests."""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

import _path  # noqa: F401  (adds src/ to the import path)
import mock_analyzer
import train_mock_analyzer
from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input, run_analyzer, run_analyzers
from run_demo import analyze_behavior, main


class DemoRuleIntegrationTests(unittest.TestCase):
    def test_demo_uses_event_rules_instead_of_1nn(self) -> None:
        result = main()
        self.assertEqual(result["analyzers"][0]["analyzer"], "baseline-rules")
        self.assertEqual(result["anomaly"]["status"], "ok")
        self.assertTrue(result["anomaly"]["signals"]["many_objects"]["matched"])
        self.assertEqual(result["anomaly"]["observed"]["requests"], 20)
        self.assertEqual(result["anomaly"]["observed"]["distinct_ids"], 20)
        self.assertNotIn("baseline-1nn", [a["analyzer"] for a in result["analyzers"]])
        self.assertEqual([case["verdict"] for case in result["active_scan"]["findings"]],
                         ["BOLA", "정상", "보류"])


REPLAY = json.loads((Path(__file__).resolve().parent / "fixtures" / "behavior_replay.json").read_text(encoding="utf-8"))
TRAFFIC = json.loads((Path(__file__).resolve().parent / "fixtures" / "traffic.json").read_text(encoding="utf-8"))
VECTOR = {"api_id": TRAFFIC["route"], "features": TRAFFIC["features"],
          "baseline_windows": TRAFFIC["baseline_windows"], "observed_window": TRAFFIC["observed_window"]}
EVENTS = build_event_input(REPLAY["events"], api_id=REPLAY["api_id"], actor=REPLAY["actor"],
                           normal_starts=REPLAY["normal_starts"], observed_start=REPLAY["observed_start"])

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
        self.data = VECTOR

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
            usual = run_analyzer(mock_analyzer.MOCK_ANALYZER, {**VECTOR, "observed_window": [4, 2]})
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
                anomaly, results = analyze_behavior(EVENTS)
            self.assertEqual([item["status"] for item in results], ["ok", status])
            self.assertTrue(anomaly["anomalous"])
            self.assertEqual(results[0], run_analyzer(DEFAULT_ANALYZER, EVENTS))

    def test_event_adapter_projects_same_actor_windows(self) -> None:
        projected = mock_analyzer.event_vector(EVENTS)
        self.assertEqual(projected["baseline_windows"], [[5, 2]] * 8)
        self.assertEqual(projected["observed_window"], [20, 20])
        self.assertEqual(projected["api_id"], EVENTS["api_id"])

    def test_both_analyzers_get_the_same_input(self) -> None:
        seen = []
        recorder = mock_analyzer.Analyzer("recorder", "0", lambda d: seen.append(d) or mock_analyzer.make_result(
            "recorder", "0", d["api_id"], "ok", score=0.0, threshold=1.0, anomalous=False))
        run_analyzers([DEFAULT_ANALYZER, recorder], EVENTS)
        self.assertEqual(seen, [EVENTS])


if __name__ == "__main__":
    unittest.main()
