"""Numerical safety net remains independent of model confidence and availability."""
import unittest
import copy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from ap_eye.analyzers.contract import AnalyzerUnavailable
from ap_eye.research.screening_compare import fixture
from ap_eye.screening.features import Reference, window
from ap_eye.screening.analyzers import GuardedSemIf


class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, training, calibration, cls.cases, _ = fixture()
        cls.reference = Reference(training, calibration)

    def frame(self, index):
        name, observed, _ = self.cases[index]
        return self.reference.frame(observed, case_id=name)

    def test_model_normal_cannot_suppress_response_volume_guard(self):
        stage = GuardedSemIf(self.reference, scorer=lambda _: {"probabilities": [.999, .0009, .0001]})
        result = stage.predict(self.frame(2))
        self.assertEqual(result["decision"], "suspect")
        self.assertTrue(result["detail"]["numeric_guard_triggered"])
        raw = result["detail"]["model_result"]
        self.assertEqual(raw["decision"], "normal")
        self.assertAlmostEqual(raw["score"], .001)
        self.assertGreater(result["score"], result["threshold"])

    def test_usual_values_and_normal_model_remain_normal(self):
        result = GuardedSemIf(self.reference, scorer=lambda _: {"probabilities": [.999, .0009, .0001]}).predict(self.frame(0))
        self.assertEqual(result["decision"], "normal")
        self.assertFalse(result["detail"]["numeric_guard_triggered"])

    def test_numeric_alert_survives_model_failure_and_preserves_failure(self):
        def offline(_):
            raise AnalyzerUnavailable("offline")
        stage = GuardedSemIf(self.reference, scorer=offline)
        result = stage.predict(self.frame(2))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["decision"], "suspect")
        self.assertTrue(result["detail"]["model_failed"])
        self.assertEqual(result["detail"]["model_result"]["status"], "unavailable")
        self.assertEqual(stage.predict(self.frame(0))["status"], "unavailable")

    def test_missing_observations_are_not_guarded_with_fake_zero(self):
        scorer = Mock()
        result = GuardedSemIf(self.reference, scorer=scorer).predict(self.frame(5))
        self.assertEqual(result["status"], "unavailable")
        scorer.assert_not_called()

    def test_three_times_bound_is_strict_and_not_case_id_dependent(self):
        frame = self.frame(0)
        index = frame["features"].index("response_body_bytes_mean")
        bound = max(row[index] for row in frame["baseline_windows"]) * 3
        stage = GuardedSemIf(self.reference, scorer=lambda _: {"probabilities": [1, 0, 0]})
        frame["observed_window"][index] = bound
        frame["case_id"] = "new-unseen-name"
        self.assertEqual(stage.predict(frame)["decision"], "normal")
        frame["observed_window"][index] = bound + 1
        self.assertEqual(stage.predict(frame)["decision"], "suspect")

    def test_single_large_response_in_five_minutes_is_not_diluted_by_average(self):
        begin = datetime(2026, 11, 14, tzinfo=timezone.utc)
        coverage = {"coverage_start": begin.isoformat(), "coverage_end": (begin + timedelta(seconds=7500)).isoformat()}
        windows = []
        for n in range(25):
            rows = [{"timestamp": (begin + timedelta(seconds=n * 300 + i * 2)).isoformat(),
                     "api_id": "GET /records/{id}", "actor": "synthetic-actor", "record_id": "synthetic-record",
                     "status": 200, "response_body_bytes": 60000 if n == 24 and i == 99 else 600,
                     "request_body_bytes": 0, "duration_ms": 10} for i in range(100)]
            windows.append(window(rows, api_id=rows[0]["api_id"], actor=rows[0]["actor"],
                                  start=(begin + timedelta(seconds=n * 300)).isoformat(), seconds=300, **coverage))
        reference = Reference(windows[:16], windows[16:24])
        frame = reference.frame(windows[-1], case_id="single-peak-300s")
        self.assertEqual(windows[-1]["values"]["response_body_bytes_mean"], 1194)
        self.assertEqual(windows[-1]["values"]["response_bytes_max"], 60000)
        stage = GuardedSemIf(reference, scorer=lambda _: {"probabilities": [1, 0, 0]})
        result = stage.predict(frame)
        self.assertEqual(result["decision"], "suspect")
        self.assertEqual(result["detail"]["model_result"]["decision"], "normal")
        without_peak = copy.deepcopy(frame)
        without_peak["observed_window"][frame["features"].index("response_bytes_max")] = 600
        self.assertEqual(stage.predict(without_peak)["decision"], "normal")


if __name__ == "__main__":
    unittest.main()
