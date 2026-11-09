"""Event-rule default analyzer and pipeline input tests."""
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input, run_analyzer
from ap_eye.pipeline import analyze_behavior, write_report
from ap_eye.tests.test_behavior_rules import API
from ap_eye.tests.legacy_rules import legacy_rules


def event_batch(observed_count=20):
    base = datetime(2026, 10, 1, tzinfo=timezone.utc)
    starts = [(base + timedelta(minutes=5 * i)).isoformat() for i in range(8)]
    events = []
    for start in starts:
        origin = datetime.fromisoformat(start)
        for j in range(5):
            events.append({"timestamp": (origin + timedelta(seconds=j * 30)).isoformat(),
                           "api_id": API, "actor": "alice", "record_id": j % 2, "status": 200})
    observed = (base + timedelta(minutes=40)).isoformat()
    for j in range(observed_count):
        events.append({"timestamp": (base + timedelta(minutes=40, seconds=j)).isoformat(),
                       "api_id": API, "actor": "alice", "record_id": j, "status": 404 if j % 4 == 0 else 200})
    return build_event_input(events, api_id=API, actor="alice", normal_starts=starts, observed_start=observed)


class EventAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self._legacy_defaults = patch('ap_eye.analyzers.behavior_rules.load_rules', legacy_rules)
        self._legacy_defaults.start()
        self.addCleanup(self._legacy_defaults.stop)

    def test_pipeline_traffic_stage_selects_rule_baseline_for_event_input(self):
        anomaly, results = analyze_behavior(event_batch())
        self.assertEqual(results[0]["analyzer"], "baseline-rules")
        self.assertEqual((anomaly["status"], anomaly["anomalous"]), ("ok", True))
        self.assertTrue(anomaly["signals"]["many_objects"]["matched"])
        self.assertNotIn("baseline_windows", anomaly)

    def test_unavailable_rule_is_not_reported_as_normal(self):
        anomaly, analyzers = analyze_behavior(event_batch(observed_count=1))
        with TemporaryDirectory() as folder:
            write_report({"generated_at": "2026-10-01T00:00:00Z", "anomaly": anomaly,
                          "inventory": [], "flow": [], "analyzers": analyzers,
                          "active_scan": {"authorized_scope": "local", "findings": []}}, Path(folder))
            report = (Path(folder) / "report.md").read_text(encoding="utf-8")
        self.assertIn("유보", report)
        self.assertNotIn("정상 범위", report)

    def test_vector_input_no_longer_has_1nn_fallback(self):
        with self.assertRaisesRegex(ValueError, "normalized HTTP events"):
            analyze_behavior({"route": API, "features": ["requests"],
                              "baseline_windows": [[1], [2], [3]], "observed_window": [9]})

    def test_pipeline_keeps_insufficient_input_undecided(self):
        anomaly, _ = analyze_behavior(event_batch(observed_count=1))
        self.assertEqual(anomaly["status"], "unavailable")
        self.assertIsNone(anomaly["anomalous"])

    def test_default_analyzer_evaluates_collected_events_under_common_contract(self):
        result = run_analyzer(DEFAULT_ANALYZER, event_batch())
        self.assertEqual((result["analyzer"], result["status"], result["anomalous"]),
                         ("baseline-rules", "ok", True))
        self.assertEqual((result["score"], result["threshold"]), (1.0, 0.0))
        self.assertTrue(result["detail"]["signals"]["many_objects"]["matched"])
        self.assertEqual(result["detail"]["observed"], {"requests": 20, "distinct_ids": 20})
        self.assertEqual(result["detail"]["normal_request_counts"], [5] * 8)
        self.assertEqual(result["detail"]["actor"], "alice")
        self.assertIn("not an authorization verdict", result["detail"]["meaning"])
        self.assertNotIn("record_id", result["detail"])

    def test_insufficient_baseline_is_unavailable_not_normal(self):
        data = event_batch()
        data["normal_starts"] = data["normal_starts"][:7]
        result = run_analyzer(DEFAULT_ANALYZER, data)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["anomalous"])
        self.assertEqual(result["detail"]["rule_status"], "insufficient_baseline")

    def test_incomplete_observed_window_is_unavailable_not_normal(self):
        result = run_analyzer(DEFAULT_ANALYZER, event_batch(observed_count=1))
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["anomalous"])
        self.assertEqual(result["detail"]["rule_status"], "insufficient_data")

    def test_malformed_event_input_is_error(self):
        data = event_batch()
        data["events"][0]["status"] = True
        self.assertEqual(run_analyzer(DEFAULT_ANALYZER, data)["status"], "error")
        data = event_batch()
        data["actor"] = ""
        self.assertEqual(run_analyzer(DEFAULT_ANALYZER, data)["status"], "error")

    def test_event_input_rejects_unsanitized_extra_fields(self):
        data = event_batch()
        data["events"][0]["authorization"] = "Bearer should-not-appear"
        result = run_analyzer(DEFAULT_ANALYZER, data)
        self.assertEqual(result["status"], "error")
        self.assertNotIn("should-not-appear", result["error"])


if __name__ == "__main__":
    unittest.main()
