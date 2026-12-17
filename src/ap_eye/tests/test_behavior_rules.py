"""Replayed HTTP-event rules are traffic anomalies, not authorization verdicts.

#141: rules compare metrics against fixed values only; no calibrated baseline/percentile.
"""

import unittest

from ap_eye.analyzers.behavior_rules import aggregate_window, evaluate, evaluate_events, run_replay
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

    def test_observation_only_no_rule_config_is_disabled(self):
        # Explicit no-rule fixture; independent of whatever rules the package ships.
        config = make_config({})
        window = self.observed([event(1, 1), event(2, 2)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('disabled', None))
        self.assertEqual(result['signals'], {})

    def test_shipped_default_is_clear_on_a_small_window(self):
        # Retain the prior PR's quiet-window coverage for the conservative default.
        config = load_rules()
        window = self.observed([event(1, 1), event(2, 2)], config)
        result = evaluate(window, config)
        self.assertEqual((result['status'], result['alert']), ('ok', False))
        self.assertEqual(set(result['signals']), {'denied_multi_object_403'})
        self.assertFalse(result['signals']['denied_multi_object_403']['matched'])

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
    def test_empty_shorter_rule_scope_is_not_clean(self):
        config = make_config({'recent': {'enabled': True, 'alert': True,
            'scope': {'type': 'time_window', 'seconds': 10},
            'all': [{'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        result = run_replay([event(1, 1)], api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert'], result['signals']['recent']['matched']),
                         ('insufficient_data', None, None))

    def test_single_request_detects_earlier_request_in_current_bucket(self):
        config = make_config({'denied': {'enabled': True, 'alert': True,
            'scope': {'type': 'last_requests', 'count': 1},
            'all': [{'metric': 'fixed_status_404_count', 'op': 'eq', 'value': 1}]}})
        result = run_replay([event(1, 1, status=404), event(2, 2, status=200)],
                            api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertEqual(result['signals']['denied']['observed']['fixed_status_404_count'], 1)
        self.assertEqual(result['signals']['denied']['evidence']['requests'], 1)
        self.assertEqual(result['signals']['denied']['evidence']['start'], event(1, 1)['timestamp'])

    def test_last_n_without_enough_requests_is_not_a_clean_verdict(self):
        config = make_config({'sequence': {'enabled': True, 'alert': True,
            'scope': {'type': 'last_requests', 'count': 3},
            'all': [{'metric': 'fixed_status_404_count', 'op': 'gte', 'value': 1}]}})
        result = run_replay([event(1, 1), event(2, 2)],
                            api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert'], result['signals']['sequence']['matched']),
                         ('insufficient_data', None, None))

    def test_last_n_uses_prior_requests_and_defers_when_retention_is_short(self):
        from ap_eye.analyzers.behavior_rules import evaluate_events
        config = make_config({'pair': {'enabled': True, 'alert': True,
            'scope': {'type': 'last_requests', 'count': 2},
            'all': [{'metric': 'fixed_status_404_count', 'op': 'gte', 'value': 1}]}})
        prior = {**event(1, 1, status=404), 'timestamp': '2026-09-30T23:58:00+00:00'}
        current = event(2, 2)
        _, positive, used = evaluate_events([current, prior], api_id=API, actor='alice',
            start=START, seconds=300, config=config, min_valid_start='2026-09-30T23:57:00+00:00')
        self.assertEqual((positive['status'], positive['alert']), ('ok', True))
        self.assertEqual(len(used), 2)
        _, unknown, _ = evaluate_events([current, prior], api_id=API, actor='alice',
            start=START, seconds=300, config=config, min_valid_start='2026-09-30T23:59:00+00:00')
        self.assertEqual((unknown['status'], unknown['alert'], unknown['signals']['pair']['matched']),
                         ('insufficient_data', None, None))

    def test_import_uses_prior_history_and_revises_evidence_digest(self):
        from ap_eye.ops.live_analysis import evaluate_import

        class Connection:
            def __init__(self):
                self.rows = []
            def transaction(self):
                from contextlib import nullcontext
                return nullcontext()
            def execute(self, statement, args):
                self.rows.append(args[2].obj)
                return self
            def fetchone(self):
                return {'id': 'saved'}

        config = make_config({'prior': {'enabled': True, 'alert': True,
            'scope': {'type': 'time_window', 'seconds': 600},
            'all': [{'metric': 'fixed_status_404_count', 'op': 'gte', 'value': 1}]}})
        prior = {**event(1, 1, status=404), 'timestamp': '2026-09-30T23:58:00+00:00'}
        current = event(1, 2)
        batch = {'events': [prior, current], 'environment': 'test', 'source_id': 'source',
                 'source_name': 'fixture'}
        conn = Connection()
        from unittest.mock import patch
        with patch('ap_eye.ops.live_analysis.enqueue') as scheduled:
            # #312: the prior event's own window is evaluated too; the current window is still the last row.
            self.assertEqual(evaluate_import(conn, 'batch', batch, 'tester', config, None), 2)
            self.assertEqual(scheduled.call_count, 2)
        first = conn.rows[-1]
        self.assertEqual((first['result']['status'], first['result']['alert']), ('ok', True))
        self.assertEqual(first['result']['signals']['prior']['observed']['fixed_status_404_count'], 1)
        batch['events'] = [{**prior, 'status': 200}, current]
        with patch('ap_eye.ops.live_analysis.enqueue'):
            evaluate_import(conn, 'batch', batch, 'tester', config, None)
        self.assertNotEqual(first['input_digest'], conn.rows[-1]['input_digest'])
        self.assertEqual((conn.rows[-1]['result']['status'], conn.rows[-1]['result']['alert']),
                         ('ok', False))
        self.assertIs(conn.rows[-1]['window_verified'], False)

    def test_time_window_scope_only_checks_the_trailing_seconds_at_bucket_end(self):
        # Known, documented limitation (see analyzers/README.md "규칙별 평가 범위"):
        # a time_window scope evaluates only [end-seconds, end) of the common bucket.
        # A burst that happened earlier in the bucket and already ended is not
        # re-detected once it falls outside that trailing slice.
        config = make_config({'burst': {'enabled': True, 'alert': True,
            'scope': {'type': 'time_window', 'seconds': 60},
            'all': [{'metric': 'requests', 'op': 'gte', 'value': 5}]}})
        # Five requests cluster at seconds 100-104 (mid-bucket), then it goes quiet
        # until the 300s bucket closes; the trailing 60s window [240, 300) is empty.
        events = [event(100 + offset, offset) for offset in range(5)]
        result = run_replay(events, api_id=API, actor='alice', observed_start=START, config=config)
        # The trailing [240, 300) slice has zero requests, so the rule can't even
        # reach a confirmed non-alert: it stays undecided despite the real burst.
        self.assertIsNone(result['signals']['burst']['matched'])
        self.assertEqual(result['observed']['requests'], 5)

    def test_overlapping_prefixes_keep_history_and_all_consumed_events(self):
        config = make_config({'sequence': {'enabled': True, 'alert': True,
            'scope': {'type': 'last_requests', 'count': 4},
            'all': [{'metric': 'fixed_status_404_count', 'op': 'gte', 'value': 1}]}})
        prior = {**event(1, 1), 'timestamp': '2026-09-30T23:59:59Z'}
        events = [prior, event(1, 2), event(1, 2), event(2, 3)]
        for rows, expected in ((events[:3], None), (events, None), (events + [event(3, 4, status=404)], True)):
            with self.subTest(count=len(rows)):
                _, result, used = evaluate_events(rows, api_id=API, actor='alice', start=START,
                                                  seconds=300, config=config)
                self.assertIs(result['signals']['sequence']['matched'], expected)
                self.assertEqual([id(row) for row in used], [id(row) for row in rows])

    def test_last_requests_scope_worst_case_cost_is_bounded(self):
        # #152 review: maximum scope.count and a bucket of the same size.
        # Recomputing every incomplete prefix used to make this case quadratic.
        import time
        config = make_config({'dense': {'enabled': True, 'alert': True,
            'scope': {'type': 'last_requests', 'count': 5000},
            'all': [{'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        events = [event(s % 300, s, actor='alice') for s in range(5000)]
        started = time.perf_counter()
        run_replay(events, api_id=API, actor='alice', observed_start=START, config=config)
        elapsed = time.perf_counter() - started
        # Measured ~28s for this exact worst case on commodity CI hardware (2026-11-13).
        # Generous bound: catches an accidental asymptotic regression (e.g. O(n^3))
        # without making the suite flaky from normal machine variance.
        self.assertLess(elapsed, 90)

    def test_independent_time_and_last_request_scopes_include_history(self):
        config = make_config({
            'long': {'enabled': True, 'alert': True, 'scope': {'type': 'time_window', 'seconds': 600},
                     'all': [{'metric': 'requests', 'op': 'eq', 'value': 3}]},
            'single': {'enabled': True, 'alert': True, 'scope': {'type': 'last_requests', 'count': 1},
                       'all': [{'metric': 'fixed_status_404_count', 'op': 'eq', 'value': 1}]},
            'legacy': {'enabled': True, 'alert': True, 'all': [{'metric': 'requests', 'op': 'eq', 'value': 2}]}})
        events = [{**event(1, 1), 'timestamp': '2026-09-30T23:58:00+00:00'},
                  event(1, 2), event(299, 3, status=404), event(299, 4, actor='bob'), event(300, 5)]
        result = run_replay(events, api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertEqual(result['signals']['long']['observed']['requests'], 3)
        self.assertEqual(result['signals']['single']['observed']['fixed_status_404_count'], 1)
        self.assertEqual(result['signals']['legacy']['observed']['requests'], 2)
        self.assertEqual(result['observed']['requests'], 2)

    def test_replay_evaluates_fixed_rule_on_the_observed_window(self):
        config = make_config({'spike': {'enabled': True, 'alert': True, 'all': [
            {'metric': 'requests', 'op': 'gte', 'value': 5}]}})
        events = [event(s, s) for s in range(6)] + [event(1, 1, actor='bob')]
        result = run_replay(events, api_id=API, actor='alice', observed_start=START, config=config)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertEqual(result['signals']['spike']['observed']['requests'], 6)
        self.assertEqual(result['observed']['requests'], 6)
        self.assertIn('recent_requests', result['observed_variables'])

    def test_replay_with_no_rule_config_is_observation_only(self):
        result = run_replay([event(1, 1), event(2, 2)], api_id=API, actor='alice',
                            observed_start=START, config=make_config({}))
        self.assertEqual((result['status'], result['alert']), ('disabled', None))


if __name__ == "__main__":
    unittest.main()


class IncompleteUnscopedWindowTests(unittest.TestCase):
    """A bucket starting before the stored retention boundary may lack its oldest events for any fixed metric."""
    BOUNDARY = '2026-10-01T00:01:00+00:00'

    def run_rule(self, condition, events, *, boundary=BOUNDARY, start=START):
        config = make_config({'r': {'enabled': True, 'alert': True, 'all': [condition]}})
        _, result, _ = evaluate_events(events, api_id=API, actor='alice', start=start, seconds=300,
                                       config=config, min_valid_start=boundary)
        return result

    def test_builtin_count_rule_before_boundary_is_held_not_clear(self):
        result = self.run_rule({'metric': 'requests', 'op': 'gte', 'value': 5}, [event(120, 1)])
        self.assertEqual((result['status'], result['alert'], result['signals']['r']['matched']),
                         ('insufficient_data', None, None))

    def test_builtin_ratio_rules_before_boundary_are_held_even_when_they_look_hit_or_clear(self):
        for status, op, value in ((404, 'gte', 0.5), (200, 'lt', 0.5)):
            with self.subTest(status=status):
                result = self.run_rule({'metric': 'error_ratio', 'op': op, 'value': value}, [event(120, 1, status=status)])
                self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_apparent_hit_in_incomplete_window_is_held_for_consistency(self):
        result = self.run_rule({'metric': 'requests', 'op': 'gte', 'value': 1}, [event(120, 1)])
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_window_at_or_after_boundary_is_evaluated_normally(self):
        for boundary in (START, '2026-09-30T23:59:00+00:00', None):
            with self.subTest(boundary=boundary):
                result = self.run_rule({'metric': 'requests', 'op': 'gte', 'value': 5}, [event(120, 1)], boundary=boundary)
                self.assertEqual((result['status'], result['alert']), ('ok', False))
        result = self.run_rule({'metric': 'requests', 'op': 'gte', 'value': 1}, [event(420, 1)],
                               start='2026-10-01T00:05:00+00:00')
        self.assertEqual((result['status'], result['alert']), ('ok', True))

    def test_scoped_rules_keep_their_own_completeness(self):
        config = make_config({'last': {'enabled': True, 'alert': True, 'scope': {'type': 'last_requests', 'count': 1},
                                       'all': [{'metric': 'requests', 'op': 'gte', 'value': 1}]}})
        _, result, _ = evaluate_events([event(120, 1)], api_id=API, actor='alice', start=START, seconds=300,
                                       config=config, min_valid_start=self.BOUNDARY)
        self.assertEqual((result['status'], result['alert']), ('ok', True))
