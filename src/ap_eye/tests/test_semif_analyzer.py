"""SemIf first-stage analyzer (#172): contract holds, score favors catching over missing, no model needed."""

import os
import unittest
from unittest import mock

from ap_eye.analyzers import build_input, check_result, run_analyzer
from ap_eye.analyzers import semif

TRAFFIC = {"route": "GET /api/memos", "features": ["requests_per_hour", "objects_per_response"],
           "baseline_windows": [[10, 3], [12, 3], [11, 4]], "observed_window": [11, 240]}


def fake_scorer(probabilities):
    return lambda row: {"id": row["id"], "probabilities": probabilities, "input_tokens": 1, "total_seconds": 0.0, "model": {}}


class SemifAnalyzerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = build_input(TRAFFIC)

    def test_row_carries_usual_and_observed_values(self) -> None:
        row = semif.build_row(self.data)
        self.assertEqual(row["state"]["observed"]["objects_per_response"], 240)
        self.assertEqual(row["state"]["usual"]["objects_per_response"], {"median": 3, "max": 4})
        self.assertEqual([option["id"] for option in row["options"]], ["normal", "suspect", "insufficient"])

    def test_suspect_is_anomalous_and_result_obeys_contract(self) -> None:
        analyzer = semif.make_analyzer(fake_scorer([0.1, 0.8, 0.1]))
        result = run_analyzer(analyzer, self.data)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["anomalous"])
        self.assertEqual(result["detail"]["decision"], "suspect")
        self.assertIsNone(check_result(result, semif.NAME, semif.VERSION, self.data["api_id"]))

    def test_insufficient_counts_as_anomalous(self) -> None:
        result = run_analyzer(semif.make_analyzer(fake_scorer([0.2, 0.0, 0.8])), self.data)
        self.assertTrue(result["anomalous"])

    def test_clear_normal_is_not_anomalous(self) -> None:
        result = run_analyzer(semif.make_analyzer(fake_scorer([0.99, 0.005, 0.005])), self.data)
        self.assertFalse(result["anomalous"])

    def test_unconfigured_is_unavailable_not_error(self) -> None:
        semif._loaded.clear()
        with mock.patch.dict(os.environ, {}, clear=True):
            result = run_analyzer(semif.make_analyzer(), self.data)
        self.assertEqual(result["status"], "unavailable")

    def test_event_input_is_rejected(self) -> None:
        event_input = {"input_kind": "http-events-v1", "api_id": "GET /api/memos", "actor": "u1",
                       "events": [], "observed_start": "2026-11-13T00:00:00+00:00"}
        result = run_analyzer(semif.make_analyzer(fake_scorer([1, 0, 0])), event_input)
        self.assertEqual(result["status"], "error")

    def test_no_baseline_is_unavailable(self) -> None:
        data = {**self.data, "baseline_windows": []}
        result = run_analyzer(semif.make_analyzer(fake_scorer([1, 0, 0])), data)
        self.assertEqual(result["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
