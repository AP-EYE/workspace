"""Event-rule default analyzer and pipeline input tests (#141: fixed values only)."""
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from ap_eye.analyzers import DEFAULT_ANALYZER, build_event_input, run_analyzer
from ap_eye.analyzers.rule_config import validate_rules
from ap_eye.pipeline import analyze_behavior, write_report
from ap_eye.tests.test_behavior_rules import API


def fixed_rules():
    """A fixed-value ruleset used to exercise the default analyzer under alert conditions."""
    return validate_rules({
        "version": 1, "window_seconds": 300,
        "event_variables": {
            "recent_requests": {"aggregate": "count"},
            "recent_errors": {"aggregate": "count_if", "field": "status", "compare": "gte", "value": 400}},
        "derived_metrics": {},
        "rules": {"many_objects": {"enabled": True, "alert": True, "all": [
            {"metric": "distinct_ids", "op": "gte", "value": 10}]}}})


def event_batch(observed_count=20):
    """One completed common 5-minute observed window; no prior normal windows are needed."""
    base = datetime(2026, 10, 1, tzinfo=timezone.utc)
    observed = (base + timedelta(minutes=40)).isoformat()
    events = []
    for j in range(observed_count):
        events.append({"timestamp": (base + timedelta(minutes=40, seconds=j)).isoformat(),
                       "api_id": API, "actor": "alice", "record_id": j, "status": 404 if j % 4 == 0 else 200})
    return build_event_input(events, api_id=API, actor="alice", observed_start=observed)


class FixedRuleAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self._defaults = patch('ap_eye.analyzers.behavior_rules.load_rules', fixed_rules)
        self._defaults.start()
        self.addCleanup(self._defaults.stop)

    def test_pipeline_traffic_stage_selects_rule_analyzer_for_event_input(self):
        anomaly, results = analyze_behavior(event_batch())
        self.assertEqual(results[0]["analyzer"], "baseline-rules")
        self.assertEqual((anomaly["status"], anomaly["anomalous"]), ("ok", True))
        self.assertTrue(anomaly["signals"]["many_objects"]["matched"])
        self.assertNotIn("baseline_windows", anomaly)

    def test_default_analyzer_evaluates_collected_events_under_common_contract(self):
        result = run_analyzer(DEFAULT_ANALYZER, event_batch())
        self.assertEqual((result["analyzer"], result["status"], result["anomalous"]),
                         ("baseline-rules", "ok", True))
        self.assertEqual((result["score"], result["threshold"]), (1.0, 0.0))
        self.assertTrue(result["detail"]["signals"]["many_objects"]["matched"])
        self.assertEqual(result["detail"]["observed"], {"requests": 20, "distinct_ids": 20})
        self.assertNotIn("normal_request_counts", result["detail"])
        self.assertEqual(result["detail"]["actor"], "alice")
        self.assertIn("not an authorization verdict", result["detail"]["meaning"])
        self.assertNotIn("record_id", result["detail"])

    def test_empty_observed_window_is_unavailable_not_normal(self):
        result = run_analyzer(DEFAULT_ANALYZER, event_batch(observed_count=0))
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


class DefaultObservationTests(unittest.TestCase):
    def setUp(self):
        # Explicit no-rule fixture: this class tests the no-alert-rule path, not shipped defaults.
        no_rules = lambda: validate_rules({"version": 1, "window_seconds": 300,
                                           "event_variables": {}, "derived_metrics": {}, "rules": {}})
        patcher = patch('ap_eye.analyzers.behavior_rules.load_rules', no_rules)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_observation_only_default_is_not_reported_as_normal(self):
        # No alert rules -> disabled -> unavailable, never "정상 범위".
        anomaly, analyzers = analyze_behavior(event_batch())
        self.assertEqual(anomaly["status"], "unavailable")
        self.assertIsNone(anomaly["anomalous"])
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


if __name__ == "__main__":
    unittest.main()
