"""Replayed HTTP-event rules are traffic anomalies, not authorization verdicts."""

import unittest
from datetime import datetime, timezone

from ap_eye.analyzers.behavior_rules import aggregate_window, calibrate, evaluate, run_replay
from ap_eye.analyzers.rule_config import validate_rules
from ap_eye.tests.legacy_rules import legacy_rules as load_rules

API = "GET /api/records/{recordId}"
START = "2026-10-01T00:00:00+00:00"


def event(second, record_id, *, actor="alice", api_id=API, status=200):
    return {"timestamp": f"2026-10-01T00:{second // 60:02}:{second % 60:02}+00:00",
            "api_id": api_id, "actor": actor, "record_id": record_id, "status": status}


class WindowTests(unittest.TestCase):
    def test_named_variable_uses_own_lookback_at_shared_window_end(self):
        config = load_rules()
        config['event_variables']['last_minute'] = {'aggregate': 'count', 'window_seconds': 60}
        config['event_variables']['last_ten_minutes'] = {'aggregate': 'count', 'window_seconds': 600}
        events = [
            {**event(1, 1), 'timestamp': '2026-09-30T23:56:00+00:00'},
            event(1, 2), event(290, 3), event(299, 4),
            event(299, 5, actor='bob'), event(299, 6, api_id='GET /other'),
            event(300, 7),
        ]
        window = aggregate_window(events, API, 'alice', START, config=config)
        self.assertEqual(window['requests'], 3)
        self.assertEqual(window['last_minute'], 2)
        self.assertEqual(window['last_ten_minutes'], 4)

    def test_retention_gap_defers_longer_variable_but_keeps_shorter_one(self):
        config = load_rules()
        config['event_variables']['last_minute'] = {'aggregate': 'count', 'window_seconds': 60}
        config['event_variables']['last_ten_minutes'] = {'aggregate': 'count', 'window_seconds': 600}
        config['rules'] = {'short': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'last_minute', 'op': 'gte', 'value': 1}]},
            'long': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'last_ten_minutes', 'op': 'gte', 'value': 1}]}}
        window = aggregate_window([event(290, 1)], API, 'alice', START, config=config,
                                  min_valid_start=START)
        self.assertEqual(window['last_minute'], 1)
        self.assertIsNone(window['last_ten_minutes'])
        result = evaluate(window, calibrate([], api_id=API, actor='alice', config=config))
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertIsNone(result['signals']['long']['matched'])

    def test_extended_object_id_variable_does_not_ignore_missing_ids_before_base_window(self):
        config = load_rules()
        config['event_variables']['long_unique'] = {'aggregate': 'distinct', 'field': 'record_id',
                                                      'window_seconds': 600}
        config['rules'] = {'unique': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'long_unique', 'op': 'gte', 'value': 1}]}}
        older = {**event(1, None), 'timestamp': '2026-09-30T23:56:00+00:00'}
        window = aggregate_window([older, event(290, 3)], API, 'alice', START, config=config)
        result = evaluate(window, calibrate([], api_id=API, actor='alice', config=config))
        self.assertIsNone(result['signals']['unique']['matched'])
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_fixed_request_aggregates_available_without_user_definition(self):
        config = load_rules()
        config['rules']['many_objects']['all'] = [
            {'metric': 'fixed_status_404_count', 'op': 'gt', 'value': 0}]
        validate_rules(config)
        window = aggregate_window([event(1, None, status=404), event(2, 3, status=403),
                                   event(4, 4, status=200)], API, 'alice', START, config=config)
        self.assertEqual(window['fixed_status_404_count'], 1)
        self.assertEqual(window['fixed_missing_object_id_count'], 1)
        self.assertEqual(window['fixed_distinct_status_count'], 3)
        self.assertEqual(window['fixed_request_span_seconds'], 3)
        with self.assertRaises(ValueError):
            config['event_variables']['fixed_status_404_count'] = {'aggregate': 'count'}
            validate_rules(config)

    def test_groups_only_matching_actor_api_and_interval(self):
        events = [event(12, 1), event(2, 1), event(8, 2, status=404),
                  event(7, 3, actor="bob"), event(7, 3, api_id="GET /else"), event(300, 4)]
        window = aggregate_window(events, API, "alice", START, duration_seconds=300)
        self.assertEqual(window["requests"], 3)
        self.assertEqual(window["distinct_ids"], 2)
        self.assertAlmostEqual(window["distinct_ratio"], 2 / 3)
        self.assertAlmostEqual(window["error_ratio"], 1 / 3)
        self.assertEqual(window["median_gap_seconds"], 5)
        self.assertEqual(window["identified_requests"], 3)

    def test_rejects_naive_timestamp_and_invalid_status(self):
        with self.assertRaises(ValueError):
            aggregate_window([{**event(1, 2), "timestamp": "2026-10-01T00:00:01"}], API, "alice", START)
        with self.assertRaises(ValueError):
            aggregate_window([event(1, 2, status=True)], API, "alice", START)

    def test_missing_identity_is_not_merged_with_another_user(self):
        with self.assertRaises(ValueError):
            aggregate_window([event(1, 2)], API, "", START)


def normal_windows():
    from datetime import timedelta
    base = datetime(2026, 9, 30, tzinfo=timezone.utc)
    windows = []
    for i in range(8):
        start = base + timedelta(minutes=5 * i)
        count, distinct = 5 + i % 3, 1 + i % 2
        windows.append({"api_id": API, "actor": "alice", "start": start.isoformat(),
                        "end": (start + timedelta(minutes=5)).isoformat(), "duration_seconds": 300,
                        "requests": count, "identified_requests": count, "distinct_ids": distinct,
                        "distinct_ratio": distinct / count, "median_gap_seconds": 20 + i,
                        "error_ratio": 0.0})
    return windows


class CalibrationTests(unittest.TestCase):
    def test_calibrates_from_prior_normal_windows_not_arbitrary_plus_one(self):
        profile = calibrate(normal_windows(), api_id=API, actor="alice", duration_seconds=300, config=load_rules())
        self.assertEqual(profile["status"], "ok")
        self.assertEqual(profile["limits"]["distinct_ids_high"], 2)
        self.assertEqual(profile["limits"]["requests_high"], 7)
        self.assertEqual(profile["baseline_count"], 8)

    def test_overlapping_or_duplicate_normal_windows_are_rejected(self):
        windows = normal_windows()
        windows[1] = {**windows[1], "start": windows[0]["start"], "end": windows[0]["end"]}
        with self.assertRaises(ValueError):
            calibrate(windows, api_id=API, actor="alice", config=load_rules())

    def test_insufficient_or_mixed_identity_is_not_a_threshold(self):
        self.assertEqual(calibrate(normal_windows()[:7], api_id=API, actor="alice", config=load_rules())["status"], "insufficient_baseline")
        with self.assertRaises(ValueError):
            calibrate([*normal_windows()[:-1], {**normal_windows()[-1], "actor": "bob"}],
                      api_id=API, actor="alice", config=load_rules())


class RuleTests(unittest.TestCase):
    def setUp(self):
        self.profile = calibrate(normal_windows(), api_id=API, actor="alice", config=load_rules())
        self.current = {**normal_windows()[0], "start": START, "end": "2026-10-01T00:05:00+00:00"}

    def test_many_objects_is_alert_with_explicit_evidence_not_bola_verdict(self):
        current = {**self.current, "requests": 20, "identified_requests": 20,
                   "distinct_ids": 18, "distinct_ratio": .9, "median_gap_seconds": 1,
                   "error_ratio": .25}
        result = evaluate(current, self.profile)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["alert"])
        self.assertTrue(result["signals"]["many_objects"]["matched"])
        self.assertTrue(result["signals"]["burst"]["matched"])
        self.assertTrue(result["signals"]["denials"]["matched"])
        self.assertEqual(result["signals"]["many_objects"]["limits"]["distinct_ids"], 2)
        self.assertEqual(result["meaning"], "traffic anomaly, not an authorization verdict")

    def test_normal_holdout_does_not_raise_an_alert(self):
        result = evaluate(self.current, self.profile)
        self.assertEqual(result["status"], "ok")
        self.assertFalse(result["alert"])
        self.assertFalse(any(item["matched"] for item in result["signals"].values()))

    def test_one_request_is_not_a_clean_verdict(self):
        current = {**self.current, "requests": 1, "identified_requests": 1,
                   "distinct_ids": 1, "distinct_ratio": 1.0, "median_gap_seconds": None}
        result = evaluate(current, self.profile)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["alert"])

    def test_burst_without_many_objects_is_supporting_signal_not_alert(self):
        current = {**self.current, "requests": 20, "identified_requests": 20,
                   "distinct_ids": 1, "distinct_ratio": .05, "median_gap_seconds": 1}
        result = evaluate(current, self.profile)
        self.assertFalse(result["alert"])
        self.assertFalse(result["signals"]["many_objects"]["matched"])
        self.assertTrue(result["signals"]["burst"]["matched"])

    def test_incomplete_id_coverage_does_not_report_clean(self):
        current = {**self.current, "identified_requests": 4}
        result = evaluate(current, self.profile)
        self.assertEqual(result["status"], "insufficient_data")
        self.assertIsNone(result["alert"])

    def test_too_few_normal_windows_does_not_report_clean(self):
        profile = calibrate(normal_windows()[:3], api_id=API, actor="alice", config=load_rules())
        result = evaluate(self.current, profile)
        self.assertEqual(result["status"], "insufficient_baseline")
        self.assertIsNone(result["alert"])

    def test_fixed_threshold_alert_works_without_baseline_while_calibrated_rule_waits(self):
        config = load_rules()
        config['rules']['fixed_burst'] = {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 10}]}
        profile = calibrate([], api_id=API, actor='alice', config=config)
        result = evaluate({**self.current, 'requests': 12}, profile)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertTrue(result['signals']['fixed_burst']['matched'])
        self.assertIsNone(result['signals']['many_objects']['matched'])

    def test_fixed_threshold_miss_without_baseline_is_not_clean_if_other_rules_wait(self):
        config = load_rules()
        config['rules']['fixed_burst'] = {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 10}]}
        profile = calibrate([], api_id=API, actor='alice', config=config)
        result = evaluate(self.current, profile)
        self.assertEqual((result['status'], result['alert']), ('insufficient_baseline', None))
        self.assertFalse(result['signals']['fixed_burst']['matched'])
        self.assertIsNone(result['signals']['many_objects']['matched'])

    def test_only_fixed_threshold_needs_no_baseline(self):
        config = load_rules()
        config['rules'] = {'fixed_burst': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 10}]}}
        result = run_replay([event(1, 1), event(2, 2)], api_id=API, actor='alice',
                            normal_starts=[], observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert']), ('ok', False))
        self.assertFalse(result['signals']['fixed_burst']['matched'])

    def test_fixed_or_baseline_comparison_decides_true_in_either_operand_order(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                config = load_rules()
                operands = [{'op': 'gte', 'args': [{'metric': 'requests'}, {'const': 10}]},
                            {'op': 'gt', 'args': [{'metric': 'requests'}, {'limit': 'requests_high'}]}]
                if reverse:
                    operands.reverse()
                config['rules'] = {'mixed': {'enabled': True, 'alert': True,
                                            'when': {'op': 'or', 'args': operands}}}
                profile = calibrate([], api_id=API, actor='alice', config=config)
                result = evaluate({**self.current, 'requests': 12}, profile)
                self.assertEqual((result['status'], result['alert']), ('ok', True))
                self.assertTrue(result['signals']['mixed']['matched'])

    def test_refuses_future_or_same_time_calibration(self):
        current = {**self.current, "start": normal_windows()[-1]["start"]}
        with self.assertRaises(ValueError):
            evaluate(current, self.profile)

    def test_refuses_identity_mixup(self):
        with self.assertRaises(ValueError):
            evaluate({**self.current, "actor": "bob"}, self.profile)


class ReplayTests(unittest.TestCase):
    def test_replay_uses_prior_windows_and_isolates_user(self):
        from datetime import timedelta
        base = datetime(2026, 10, 1, tzinfo=timezone.utc)
        starts = [(base + timedelta(minutes=5 * i)).isoformat() for i in range(8)]
        events = []
        for i in range(8):
            origin = base + timedelta(minutes=5 * i)
            for j in range(5):
                events.append({"timestamp": (origin + timedelta(seconds=j * 30)).isoformat(),
                               "api_id": API, "actor": "alice", "record_id": j % 2, "status": 200})
        observed = (base + timedelta(minutes=40)).isoformat()
        for j in range(20):
            when = (base + timedelta(minutes=40, seconds=j)).isoformat()
            events.append({"timestamp": when, "api_id": API, "actor": "alice", "record_id": j,
                           "status": 404 if j % 4 == 0 else 200})
            events.append({"timestamp": when, "api_id": API, "actor": "bob", "record_id": j, "status": 200})
        result = run_replay(events, api_id=API, actor="alice", normal_starts=starts, observed_start=observed,
                            config=load_rules())
        self.assertTrue(result["alert"])
        self.assertEqual(result["signals"]["many_objects"]["observed"]["distinct_ids"], 20)
        self.assertEqual(result["signals"]["burst"]["observed"]["requests"], 20)
        self.assertEqual(result["signals"]["denials"]["observed"]["error_ratio"], .25)

    def test_example_cli_does_not_invent_an_alert_for_metric_only_defaults(self):
        import json
        import subprocess
        import sys
        from pathlib import Path
        demo = Path(__file__).resolve().parents[2] / "platform_demo"
        completed = subprocess.run([sys.executable, str(demo / "run_behavior_rules.py")],
                                   capture_output=True, text=True, check=True)
        result = json.loads(completed.stdout)
        self.assertEqual(result["observed"]["status"], "disabled")
        self.assertIsNone(result["observed"]["alert"])
        self.assertEqual(result["normal_control"]["status"], "disabled")
        self.assertIsNone(result["normal_control"]["alert"])


if __name__ == "__main__":
    unittest.main()
