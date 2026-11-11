"""Replayed HTTP-event rules are traffic anomalies, not authorization verdicts.

#141: rules compare metrics against fixed values only; no calibrated baseline/percentile.
"""

import unittest

from ap_eye.analyzers.behavior_rules import aggregate_window, evaluate, run_replay
from ap_eye.analyzers.rule_config import load_rules, validate_rules

API = "GET /api/records/{recordId}"
START = "2026-10-01T00:00:00+00:00"


def event(second, record_id, *, actor="alice", api_id=API, status=200):
    return {"timestamp": f"2026-10-01T00:{second // 60:02}:{second % 60:02}+00:00",
            "api_id": api_id, "actor": actor, "record_id": record_id, "status": status}


def make_config(rules, *, event_variables=None, derived=None):
    return validate_rules({
        "version": 1, "window_seconds": 300,
        "event_variables": event_variables if event_variables is not None else {
            "recent_requests": {"aggregate": "count"},
            "recent_errors": {"aggregate": "count_if", "field": "status", "compare": "gte", "value": 400}},
        "derived_metrics": derived or {},
        "rules": rules})


class WindowTests(unittest.TestCase):
    def test_event_variables_aggregate_on_the_common_window(self):
        config = make_config({}, event_variables={"reads": {"aggregate": "count"}})
        events = [
            {**event(1, 1), 'timestamp': '2026-09-30T23:56:00+00:00'},  # before the window
            event(1, 2), event(290, 3), event(299, 4),
            event(299, 5, actor='bob'), event(299, 6, api_id='GET /other'),
            event(300, 7),  # at the exclusive end
        ]
        window = aggregate_window(events, API, 'alice', START, config=config)
        # Every variable uses the single common window, so counts match the base requests.
        self.assertEqual(window['requests'], 3)
        self.assertEqual(window['reads'], 3)

    def test_incomplete_common_window_defers_custom_event_variables(self):
        config = make_config(
            {'uniq': {'enabled': True, 'alert': True, 'all': [{'metric': 'unique', 'op': 'gte', 'value': 1}]}},
            event_variables={'unique': {'aggregate': 'distinct', 'field': 'record_id'}})
        # The common window begins before the retained-data boundary, so custom variables defer.
        window = aggregate_window([event(290, 1)], API, 'alice', START, config=config,
                                  min_valid_start='2026-10-01T00:01:00+00:00')
        self.assertIsNone(window['unique'])
        result = evaluate(window, config)
        self.assertIsNone(result['signals']['uniq']['matched'])
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_missing_object_ids_defer_id_dependent_custom_variable(self):
        config = make_config(
            {'uniq': {'enabled': True, 'alert': True, 'all': [{'metric': 'unique', 'op': 'gte', 'value': 1}]}},
            event_variables={'unique': {'aggregate': 'distinct', 'field': 'record_id'}})
        window = aggregate_window([event(1, None), event(290, 3)], API, 'alice', START, config=config)
        self.assertIsNone(window['unique'])
        result = evaluate(window, config)
        self.assertIsNone(result['signals']['uniq']['matched'])
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_fixed_request_aggregates_available_without_user_definition(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'fixed_status_404_count', 'op': 'gt', 'value': 0}]}})
        window = aggregate_window([event(1, None, status=404), event(2, 3, status=403),
                                   event(4, 4, status=200)], API, 'alice', START, config=config)
        self.assertEqual(window['fixed_status_404_count'], 1)
        self.assertEqual(window['fixed_missing_object_id_count'], 1)
        self.assertEqual(window['fixed_distinct_status_count'], 3)
        self.assertEqual(window['fixed_request_span_seconds'], 3)
        with self.assertRaises(ValueError):
            validate_rules({**config, 'event_variables': {'fixed_status_404_count': {'aggregate': 'count'}}})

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


class RuleTests(unittest.TestCase):
    def observed(self, events, config):
        return aggregate_window(events, API, "alice", START, config=config)

    def test_fixed_condition_alert_with_evidence_not_bola_verdict(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 3}]}})
        window = self.observed([event(1, 1), event(2, 2), event(3, 3), event(4, 4)], config)
        result = evaluate(window, config)
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(result['alert'])
        self.assertTrue(result['signals']['spike']['matched'])
        self.assertEqual(result['signals']['spike']['observed']['requests'], 4)
        self.assertEqual(result['meaning'], 'traffic anomaly, not an authorization verdict')
        self.assertNotIn('limits', result['signals']['spike'])

    def test_observation_only_default_is_disabled(self):
        config = load_rules()
        window = self.observed([event(1, 1), event(2, 2)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('disabled', None))
        self.assertEqual(result['signals'], {})

    def test_fixed_condition_evaluates_without_any_normal_windows(self):
        # Core #141 guarantee: a fixed-value rule is decided from the observed window alone.
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 10}]}})
        window = self.observed([event(1, 1), event(2, 2)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('ok', False))
        self.assertFalse(result['signals']['spike']['matched'])

    def test_fixed_when_tree_decides_true(self):
        config = make_config({'mixed': {'enabled': True, 'alert': True, 'when': {'op': 'and', 'args': [
            {'op': 'gte', 'args': [{'metric': 'requests'}, {'const': 3}]},
            {'op': 'lt', 'args': [{'metric': 'requests'}, {'const': 100}]}]}}})
        window = self.observed([event(1, 1), event(2, 2), event(3, 3), event(4, 4)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertTrue(result['signals']['mixed']['matched'])

    def test_zero_requests_is_not_a_clean_verdict(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        window = self.observed([], config)
        result = evaluate(window, config)
        self.assertEqual(result['status'], 'insufficient_data')
        self.assertIsNone(result['alert'])

    def test_undefined_metric_defers_without_erasing_other_alerts(self):
        config = make_config({
            'needs_gap': {'enabled': True, 'alert': True, 'all': [
                {'metric': 'median_gap_seconds', 'op': 'gt', 'value': 0}]},
            'spike': {'enabled': True, 'alert': True, 'all': [
                {'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        window = self.observed([event(1, 1)], config)  # one request -> median_gap is None
        result = evaluate(window, config)
        self.assertIsNone(result['signals']['needs_gap']['matched'])
        # A conclusive positive alert from another rule survives the deferral.
        self.assertEqual((result['status'], result['alert']), ('ok', True))

    def test_disabled_rule_is_not_evaluated(self):
        config = make_config({'off': {'enabled': False, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        window = self.observed([event(1, 1)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('disabled', None))
        self.assertEqual(result['signals'], {})

    def test_inconsistent_observed_duration_is_rejected(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        window = {**self.observed([event(1, 1)], config), 'end': '2026-10-01T00:04:00+00:00'}
        with self.assertRaises(ValueError):
            evaluate(window, config)


class ReplayTests(unittest.TestCase):
    def test_replay_evaluates_fixed_rule_on_the_observed_window(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 5}]}})
        events = [event(s, s) for s in range(6)] + [event(1, 1, actor='bob')]
        result = run_replay(events, api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertEqual(result['signals']['spike']['observed']['requests'], 6)
        self.assertEqual(result['observed']['requests'], 6)
        self.assertIn('recent_requests', result['observed_variables'])

    def test_replay_with_default_config_is_observation_only(self):
        result = run_replay([event(1, 1), event(2, 2)], api_id=API, actor='alice',
                            observed_start=START, config=load_rules())
        self.assertEqual((result['status'], result['alert']), ('disabled', None))


if __name__ == "__main__":
    unittest.main()
