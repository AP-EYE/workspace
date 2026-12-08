"""Regression tests for the review blockers of the per-request ML slice (pure: no DB, no network).

DB-backed integration is NOT exercised here; ``evaluate_import`` runs against a recording fake connection.
"""
import json
import math
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ap_eye.analyzers.ml_bundle import load_bundle
from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA, REQUEST_FEATURES, request_row
from ap_eye.analyzers.ml_request_scoring import incompatible_reason, window_requests
from ap_eye.analyzers.train_ml_screening import main as train_cli
from ap_eye.analyzers.train_ml_screening import train_bundle
from ap_eye.model.routing import route_first_stage
from ap_eye.ops import live_analysis
from ap_eye.tests.sample_rules import fixed_rules
from ap_eye.tests.test_first_stage_routing import ML_CLEAR, ML_HIT
from ap_eye.tests.test_live_analysis_routing import CLEAR_RULE, Connection, clear_rule_engine, REAL_EVALUATE
from ap_eye.tests.test_ml_request_unit import API, ACTOR, T0, project, raw


_ML_MODE_PATCH = None


def setUpModule():
    # These tests exercise the explicit per-request mode (window compatibility is the default; see test_ml_mode_policy).
    # Restored in tearDownModule (not addModuleCleanup: pytest does not run module cleanups), so no other module sees it.
    global _ML_MODE_PATCH
    from unittest.mock import patch as _patch
    _ML_MODE_PATCH = _patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})
    _ML_MODE_PATCH.start()


def tearDownModule():
    _ML_MODE_PATCH.stop()


GOOD = {'response_bytes': 20, 'response_object_count': 1, 'status_class': 2, 'duration_ms': 5.0, 'request_bytes': 10,
        'query_param_count': 0, 'record_sequential': 0, 'owner_is_other': 0}
RULE_CLEAR = {'status': 'ok', 'alert': False}
BASE = datetime(2026, 10, 1, 0, 40, tzinfo=timezone.utc)


def stamp(moment):
    return moment.isoformat().replace('+00:00', 'Z')


class RequestRowBoundsTests(unittest.TestCase):
    def test_baseline_is_valid(self):
        self.assertEqual([20.0, 1.0, 2.0, 5.0, 10.0, 0.0, 0.0, 0.0] + [0.0] * 8, request_row(GOOD))

    def test_negative_huge_nan_inf_bool_and_non_binary_flags_are_rejected(self):
        bad = [('request_bytes', -2), ('duration_ms', -0.5), ('request_bytes', 10 ** 12), ('response_bytes', 10 ** 12),
               ('duration_ms', 10 ** 9), ('duration_ms', math.nan), ('duration_ms', math.inf),
               ('request_bytes', -math.inf), ('duration_ms', True), ('owner_is_other', 2), ('owner_is_other', -2),
               ('record_sequential', 0.5), ('record_sequential', 7), ('owner_is_other', math.nan),
               ('status_class', 0), ('status_class', 6), ('status_class', 2.5), ('query_param_count', 1.5),
               ('response_object_count', 10 ** 9), ('response_object_count', None), ('record_sequential', True)]
        for name, value in bad:
            with self.subTest(name=name, value=value):
                self.assertIsNone(request_row({**GOOD, name: value}))

    def test_unknown_or_extra_feature_keys_make_the_request_unscorable_not_silently_ignored(self):
        # an extra key (e.g. an identifier or a status) must never ride into the model row; the whole request is held
        self.assertIsNone(request_row({**GOOD, 'status': 200}))
        self.assertIsNone(request_row({**GOOD, 'actor_id': 'a'}))
        missing_key = dict(GOOD)
        del missing_key['owner_is_other']
        self.assertIsNone(request_row(missing_key))
        self.assertEqual(len(ESTIMATOR_FEATURES), len(request_row(GOOD)))


class WindowMatchTests(unittest.TestCase):
    def events_for(self, projected):
        return [{'timestamp': p['timestamp'], 'api_id': p['api_id'], 'actor': p['actor'], 'record_id': None,
                 'status': 200} for p in projected]

    def test_same_count_but_wrong_projection_is_a_mismatch(self):
        right = project([raw('a', time='2026-11-26T00:00:10Z'), raw('b', time='2026-11-26T00:00:20Z')])
        events = self.events_for(right)
        shifted = project([raw('a', time='2026-11-26T00:00:10Z'), raw('b', time='2026-11-26T00:00:21Z')])
        got, why = window_requests(shifted, events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300)
        self.assertEqual((None, 'projection_mismatch'), (got, why))
        got, why = window_requests(right, events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300)
        self.assertIsNone(why)
        self.assertEqual(2, len(got))

    def test_equivalent_timestamp_spellings_still_match(self):
        right = project([raw('a', time='2026-11-26T00:00:10Z')])
        events = [{**self.events_for(right)[0], 'timestamp': '2026-11-26T00:00:10+00:00'}]
        _, why = window_requests(right, events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300)
        self.assertIsNone(why)

    def test_duplicate_identical_events_need_duplicate_projections(self):
        one = project([raw('a', time='2026-11-26T00:00:10Z')])
        events = self.events_for(one) * 2
        got, why = window_requests(one * 1, events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300)
        self.assertEqual('projection_mismatch', why)


class LazyWindowSelectionTests(unittest.TestCase):
    def call(self, rule, **kw):
        return live_analysis.route_window(rule, [], [], api_id=API, actor=ACTOR, start=T0, seconds=300, conn=None,
                                          environment='test', source_name='s', **kw)

    def test_rule_hit_and_held_never_select_or_score_requests(self):
        for rule in ({'status': 'ok', 'alert': True}, {'status': 'insufficient_data', 'alert': None}, None):
            with patch.object(live_analysis, 'window_requests') as selector, \
                    patch.object(live_analysis, 'build_request_ml_result') as scorer:
                ml, route = self.call(rule)
            selector.assert_not_called()
            scorer.assert_not_called()
            self.assertEqual('not_run', ml['status'])

    def test_rule_clear_selects_then_scores(self):
        with patch.object(live_analysis, 'window_requests', return_value=([], None)) as selector, \
                patch.object(live_analysis, 'build_request_ml_result', return_value=ML_CLEAR) as scorer:
            ml, route = self.call(RULE_CLEAR, window_verified=True)
        selector.assert_called_once()
        scorer.assert_called_once()
        self.assertEqual(('no_signal', 'both_clear', True), (route['state'], route['reason'], route['window_verified']))

    def test_selection_failure_is_an_error_result_not_a_crash_or_clear(self):
        with patch.object(live_analysis, 'window_requests', side_effect=ValueError('bad time')):
            ml, route = self.call(RULE_CLEAR, window_verified=True)
        self.assertEqual('error', ml['status'])
        self.assertEqual('insufficient', route['state'])


class FailClosedRoutingTests(unittest.TestCase):
    def test_two_valid_clears_are_no_signal_regardless_of_window_metadata(self):
        for verified in (True, False, None):
            route = route_first_stage(RULE_CLEAR, ML_CLEAR, window_verified=verified)
            self.assertEqual(('no_signal', 'both_clear', verified is True),
                             (route['state'], route['reason'], route['window_verified']))
            self.assertEqual(('clear', 'clear'), (route['rule_state'], route['ml_state']))

    def test_hits_are_never_downgraded_or_hidden_by_verification(self):
        for verified in (True, False):
            self.assertEqual('ml_hit', route_first_stage(RULE_CLEAR, ML_HIT, window_verified=verified)['reason'])
            self.assertEqual('rule_hit', route_first_stage({'status': 'ok', 'alert': True}, None,
                                                           window_verified=verified)['reason'])


def batch_with(count_per_window=(3,), *, origin_ready=True, last_seen=None, complete_source=True, min_valid_start=None):
    """Completed windows (long in the past) for one actor x API with one projection per rule event."""
    from ap_eye.analyzers.contract import build_event_input
    from ap_eye.tests.test_default_analyzer import API as BATCH_API
    events, items = [], []
    for window, count in enumerate(count_per_window):
        for j in range(count):
            moment = BASE + timedelta(minutes=5 * window, seconds=j)
            events.append({'timestamp': stamp(moment), 'api_id': BATCH_API, 'actor': 'alice', 'record_id': j,
                           'status': 200})
            items.append({'event': raw(f'w{window}r{j}', time=stamp(moment)), 'api_id': BATCH_API, 'actor': 'alice'})
    from ap_eye.analyzers.ml_request_adapter import project_requests
    batch = {**build_event_input(events, api_id=BATCH_API, actor='alice', observed_start=events[0]['timestamp']),
             'environment': 'test', 'source_id': 's', 'source_name': 'fixture', 'min_valid_start': min_valid_start,
             'ml_requests': project_requests(items)}
    if complete_source:
        batch['complete_source'] = True
    batch['last_seen'] = last_seen if last_seen is not None else stamp(BASE + timedelta(minutes=5 * len(count_per_window) + 1))
    return batch


def run_import(batch, *, origin='import_window', rule_clear=True, ml=ML_CLEAR):
    conn = Connection()
    engine = clear_rule_engine if rule_clear else REAL_EVALUATE
    with patch.object(live_analysis, 'build_request_ml_result', return_value=ml), \
            patch.object(live_analysis, 'evaluate_events', side_effect=engine), \
            patch.object(live_analysis, 'first_stage_selector', return_value='rules'), \
            patch.object(live_analysis, 'enqueue'):
        saved = live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None, origin=origin)
    return saved, [row[1] for row in conn.rows]


class ImportProvenanceTests(unittest.TestCase):
    def test_auto_log_timestamp_is_not_a_completeness_watermark(self):
        _, payloads = run_import(batch_with(), origin='auto_window')
        payload = payloads[-1]
        self.assertIs(payload['window_verified'], False)
        self.assertEqual(('no_signal', 'both_clear'), (payload['routing']['state'], payload['routing']['reason']))

    def test_manual_import_clear_is_no_signal_but_unverified(self):
        for origin in ('import_window',):
            _, payloads = run_import(batch_with(), origin=origin)
            payload = payloads[-1]
            self.assertIs(payload['window_verified'], False)
            self.assertEqual(('no_signal', 'both_clear'),
                             (payload['routing']['state'], payload['routing']['reason']))

    def test_auto_window_without_log_progress_past_the_window_is_unverified(self):
        early = stamp(BASE + timedelta(seconds=30))  # log has not advanced past the end of the window
        _, payloads = run_import(batch_with(last_seen=early), origin='auto_window')
        self.assertIs(payloads[-1]['window_verified'], False)
        self.assertEqual('both_clear', payloads[-1]['routing']['reason'])

    def test_auto_window_without_complete_source_marker_is_unverified(self):
        _, payloads = run_import(batch_with(complete_source=False), origin='auto_window')
        self.assertIs(payloads[-1]['window_verified'], False)

    def test_truncated_window_is_never_verified_even_from_auto(self):
        cut = stamp(BASE + timedelta(minutes=1))  # watermark after the window start: window is cut
        _, payloads = run_import(batch_with(min_valid_start=cut), origin='auto_window')
        for payload in payloads:
            self.assertIs(payload['window_verified'], False)
            self.assertNotEqual('no_signal', payload['routing']['state'])

    def test_unverified_still_runs_ml_and_ml_hit_stays_suspect(self):
        _, payloads = run_import(batch_with(), origin='import_window', ml=ML_HIT)
        self.assertEqual(('suspect', 'ml_hit'), (payloads[-1]['routing']['state'], payloads[-1]['routing']['reason']))

    def test_rule_hit_never_scores_requests(self):
        with patch.object(live_analysis, 'build_request_ml_result') as scorer:
            conn = Connection()
            def hit_engine(*args, **kwargs):
                observed, _decision, used = REAL_EVALUATE(*args, **kwargs)
                return observed, {'status': 'ok', 'alert': True, 'decision': 'suspect', 'signals': {}}, used
            with patch.object(live_analysis, 'first_stage_selector', return_value='rules'), \
                    patch.object(live_analysis, 'evaluate_events', side_effect=hit_engine), \
                    patch.object(live_analysis, 'window_requests') as selector, \
                    patch.object(live_analysis, 'enqueue'):
                live_analysis.evaluate_import(conn, 'b', batch_with(), 'tester', fixed_rules(), None)
            selector.assert_not_called()
        self.assertEqual(0, scorer.call_count)


class CoverageTests(unittest.TestCase):
    def test_semif_selector_keeps_request_coverage_counts(self):
        batch = batch_with((3, 2, 4))
        conn = Connection()
        with patch.object(live_analysis, 'first_stage_selector', return_value='semif'), \
                patch.object(live_analysis, 'semif_result', return_value=(RULE_CLEAR, batch['events'])) , \
                patch.object(live_analysis, 'evaluate_events', side_effect=clear_rule_engine), \
                patch.object(live_analysis, 'build_request_ml_result', return_value=ML_CLEAR), \
                patch.object(live_analysis, 'enqueue'):
            live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None, origin='auto_window')
        self.assertEqual({'completed_windows': 3, 'evaluated_windows': 1, 'omitted_windows': 2,
                          'evaluated_requests': 4, 'omitted_requests': 5}, conn.rows[-1][1]['request_coverage'])

    def test_every_completed_window_is_evaluated_and_coverage_stays_per_record(self):
        # #312: a bulk read evaluates all three windows; coverage still describes each record's own window.
        saved, payloads = run_import(batch_with((3, 2, 4)), origin='auto_window')
        self.assertEqual(3, saved)
        coverage = payloads[-1]['request_coverage']
        self.assertEqual({'completed_windows': 3, 'evaluated_windows': 1, 'omitted_windows': 2,
                          'evaluated_requests': 4, 'omitted_requests': 5}, coverage)

    def test_single_window_has_full_coverage(self):
        _, payloads = run_import(batch_with((3,)), origin='auto_window')
        self.assertEqual(0, payloads[-1]['request_coverage']['omitted_windows'])


class CliLabelTests(unittest.TestCase):
    WINDOWS = [[50 + i, 0.9, 5.0, 0.01] for i in range(30)]

    def test_legacy_baseline_windows_cli_cannot_produce_a_request_bundle(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'w.json'
            source.write_text(json.dumps({'api_id': API, 'features': ['requests', 'distinct_ratio', 'median_gap_seconds',
                                                                      'error_ratio'],
                                          'baseline_windows': self.WINDOWS}), encoding='utf-8')
            out = Path(tmp) / 'w.skops'
            train_cli(['--detector', 'iforest', '--input', str(source), '--output', str(out),
                       '--params', '{"contamination":0.1,"random_state":0}'])
            if out.exists():  # if the legacy path is still allowed it must be labelled as a window model
                bundle = load_bundle(out)
                self.assertEqual('window', bundle.unit)
                self.assertIsNotNone(incompatible_reason(bundle))

    def test_cli_cannot_mislabel_even_when_the_features_claim_to_be_request_features(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'w.json'
            source.write_text(json.dumps({'api_id': API, 'features': list(REQUEST_FEATURES),
                                          'baseline_windows': [[1, 0, 10, 5.0, 1, 2, 0, 0]] * 30}), encoding='utf-8')
            out = Path(tmp) / 'w.skops'
            train_cli(['--detector', 'iforest', '--input', str(source), '--output', str(out)])
            if out.exists():
                self.assertEqual('window', load_bundle(out).unit)

    def test_train_bundle_default_is_not_the_request_label(self):
        with TemporaryDirectory() as tmp:
            bundle = train_bundle(detector_name='iforest', features=['a', 'b'], api_id=API,
                                  baseline_windows=[[i, i % 3] for i in range(20)], output_path=Path(tmp) / 'x.skops',
                                  params={'random_state': 0})
            self.assertNotEqual('request', bundle.unit)
            self.assertIsNotNone(incompatible_reason(bundle))

    def test_request_label_requires_the_request_feature_contract(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                train_bundle(detector_name='iforest', features=['a', 'b'], api_id=API,
                             baseline_windows=[[i, i % 3] for i in range(20)], output_path=Path(tmp) / 'x.skops',
                             unit='request', feature_schema=REQUEST_FEATURE_SCHEMA)
            self.assertFalse((Path(tmp) / 'x.skops').exists())


class _FakeModel:
    """Deterministic stand-in: a request is anomalous iff duration_ms (row[3]) exceeds 100."""
    threshold_ = 0.0

    def decision_function(self, rows):
        return [row[3] - 100.0 for row in rows]


class _FakeBundle:
    unit = 'request'
    feature_schema = REQUEST_FEATURE_SCHEMA
    features = list(ESTIMATOR_FEATURES)
    api_id = API
    detector_name = 'fake'
    pyod_version = '0'
    trained_windows = 1
    threshold_source = 'test'
    threshold_validated = False
    model = _FakeModel()


class MixedWindowPolicyTests(unittest.TestCase):
    """Rule-clear window: HIT if any scored anomalous; else HELD if any unscorable; else CLEAR."""

    def score(self, *events):
        from ap_eye.analyzers.ml_request_scoring import score_requests
        return score_requests(_FakeBundle(), project(list(events)))

    def test_anomalous_plus_unscorable_is_hit(self):
        result = self.score(raw('a', duration=500.0), raw('b', duration=None), raw('c', duration=5.0))
        self.assertEqual(('ok', True, 1, 1), (result['status'], result['anomalous'], result['anomalous_count'],
                                              result['unscorable_count']))

    def test_clean_plus_unscorable_is_held_never_clear(self):
        result = self.score(raw('a', duration=5.0), raw('b', duration=None))
        self.assertEqual(('insufficient_data', 'unscorable_requests'), (result['status'], result['reason']))
        self.assertNotIn('anomalous', result)
        self.assertEqual('insufficient', route_first_stage(RULE_CLEAR, result)['state'])

    def test_only_unscorable_is_held(self):
        result = self.score(raw('b', duration=None))
        self.assertEqual(('insufficient_data', 'unscorable_requests'), (result['status'], result['reason']))

    def test_all_scored_none_anomalous_is_clear(self):
        result = self.score(raw('a', duration=5.0), raw('b', duration=7.0))
        self.assertEqual(('ok', False, 0, 0), (result['status'], result['anomalous'], result['anomalous_count'],
                                               result['unscorable_count']))
        self.assertEqual('no_signal', route_first_stage(RULE_CLEAR, result)['state'])


if __name__ == '__main__':
    unittest.main()
