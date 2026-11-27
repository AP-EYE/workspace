"""AP_EYE_ML_MODE policy: window = compatibility default, request = explicit opt-in, never a silent fallback.

Pure tests (fake connection / patched producers); no DB, no network, no gateway/service integration.
"""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.ops import live_analysis, operations
from ap_eye.tests.sample_rules import fixed_rules
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_first_stage_routing import ML_CLEAR
from ap_eye.tests.test_live_analysis_routing import Connection, clear_rule_engine, REAL_EVALUATE

WINDOW_ML = {'status': 'ok', 'anomalous': False, 'score': 0.1, 'threshold': 0.5, 'analyzer': 'window-placeholder'}
REQUEST_ML = {'status': 'ok', 'anomalous': True, 'score': 0.9, 'threshold': 0.5, 'unit': 'request'}


def run(mode, *, rule_clear=True, window=WINDOW_ML, request=REQUEST_ML):
    env = {k: v for k, v in os.environ.items() if k != 'AP_EYE_ML_MODE'}
    if mode is not None:
        env['AP_EYE_ML_MODE'] = mode
    batch = {**event_batch(), 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
             'min_valid_start': None}
    conn = Connection()
    with patch.dict(os.environ, env, clear=True), \
            patch.object(live_analysis, 'build_ml_result', return_value=window) as window_producer, \
            patch.object(live_analysis, 'build_request_ml_result', return_value=request) as request_producer, \
            patch.object(live_analysis, 'evaluate_events',
                         side_effect=clear_rule_engine if rule_clear else REAL_EVALUATE), \
            patch.object(live_analysis, 'enqueue'):
        live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
    statement, payload = conn.rows[-1]
    return statement, payload, window_producer, request_producer


class ModeSelectorTests(unittest.TestCase):
    def test_default_is_window_and_values_are_validated_per_call(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('AP_EYE_ML_MODE', None)
            self.assertEqual('window', live_analysis.ml_mode_selector())
            os.environ['AP_EYE_ML_MODE'] = 'request'
            self.assertEqual('request', live_analysis.ml_mode_selector())  # no cache
            os.environ['AP_EYE_ML_MODE'] = 'auto'
            with self.assertRaises(ValueError):
                live_analysis.ml_mode_selector()
            self.assertEqual('invalid', live_analysis.resolve_ml_mode())


class ImportModeTests(unittest.TestCase):
    def test_default_unset_uses_only_the_window_route(self):
        _, payload, window, request = run(None)
        self.assertEqual((window.call_count, request.call_count), (1, 0))
        self.assertEqual(('window', WINDOW_ML), (payload['ml_mode'], payload['ml_result']))
        self.assertEqual('no_signal', payload['routing']['state'])

    def test_request_mode_uses_only_the_request_route_and_never_the_window_placeholder(self):
        _, payload, window, request = run('request')
        self.assertEqual((window.call_count, request.call_count), (0, 1))
        self.assertEqual(('request', REQUEST_ML), (payload['ml_mode'], payload['ml_result']))
        self.assertEqual(('suspect', 'ml_hit'), (payload['routing']['state'], payload['routing']['reason']))

    def test_rule_hit_short_circuits_without_ml_in_both_modes(self):
        for mode in ('window', 'request'):
            with self.subTest(mode=mode):
                _, payload, window, request = run(mode, rule_clear=False)
                self.assertEqual((window.call_count, request.call_count), (0, 0))
                self.assertEqual({'status': 'not_run', 'reason': 'rule_hit'}, payload['ml_result'])
                self.assertEqual(('suspect', 'rule_hit'), (payload['routing']['state'], payload['routing']['reason']))
                self.assertEqual(mode, payload['ml_mode'])

    def test_invalid_mode_holds_a_rule_clear_and_runs_no_ml(self):
        _, payload, window, request = run('bogus')
        self.assertEqual((window.call_count, request.call_count), (0, 0))
        self.assertEqual('invalid', payload['ml_mode'])
        self.assertEqual('error', payload['ml_result']['status'])
        self.assertEqual(('insufficient', 'ml_unusable'), (payload['routing']['state'], payload['routing']['reason']))

    def test_unusable_result_in_either_mode_is_held_not_cleared(self):
        for mode in ('window', 'request'):
            with self.subTest(mode=mode):
                bad = {'status': 'unavailable', 'reason': 'no_request_model'}
                _, payload, _w, _r = run(mode, window=bad, request=bad)
                self.assertEqual(('insufficient', 'ml_unusable'),
                                 (payload['routing']['state'], payload['routing']['reason']))

    def test_saved_record_signature_covers_the_mode_and_input_digest_is_mode_independent(self):
        statement_w, payload_w, *_ = run('window')
        _statement_r, payload_r, *_ = run('request', request=ML_CLEAR)
        self.assertIn("payload->>'ml_mode' IS DISTINCT FROM EXCLUDED.payload->>'ml_mode'", statement_w)
        self.assertNotEqual(payload_w['ml_mode'], payload_r['ml_mode'])
        self.assertEqual(payload_w['input_digest'], payload_r['input_digest'])  # same events: only the mode differs


class RouteWindowTests(unittest.TestCase):
    CLEAR = {'status': 'ok', 'alert': False}

    def route(self, mode, projection=None, window=None):
        return live_analysis.route_window(
            self.CLEAR, projection, [], api_id='a', actor='u', start='2026-10-01T00:00:00Z', seconds=300,
            conn=object(), environment='observed', source_name=None, window=window, ml_mode=mode)

    def test_request_mode_without_an_active_model_is_held_with_no_window_fallback(self):
        with patch.object(live_analysis, '_named_model', return_value=None), \
                patch.object(live_analysis, 'window_requests', return_value=([{'k': 1}], None)), \
                patch.object(live_analysis, 'build_ml_result') as window_producer:
            ml, routing = self.route('request', projection=[], window={'requests': 1})
        self.assertEqual(('unavailable', 'no_request_model'), (ml['status'], ml['reason']))
        self.assertEqual(('insufficient', 'ml_unusable'), (routing['state'], routing['reason']))
        window_producer.assert_not_called()

    def test_window_mode_never_reads_the_request_projection_or_request_model(self):
        with patch.object(live_analysis, 'window_requests') as selection, \
                patch.object(live_analysis, 'build_request_ml_result') as request_producer, \
                patch.object(live_analysis, 'build_ml_result', return_value=WINDOW_ML) as window_producer:
            ml, routing = self.route('window', projection=None, window={'requests': 3})
        selection.assert_not_called()
        request_producer.assert_not_called()
        self.assertEqual('no_signal', routing['state'])
        self.assertEqual(WINDOW_ML, ml)
        self.assertEqual({'requests': 3}, window_producer.call_args.args[0])

    def test_window_mode_without_a_window_observation_is_insufficient(self):
        ml, routing = self.route('window')
        self.assertEqual('insufficient_data', ml['status'])
        self.assertEqual('insufficient', routing['state'])


class SharedSelectorAndUiTests(unittest.TestCase):
    def test_import_and_manual_replay_share_one_selector(self):
        self.assertIs(operations.route_window, live_analysis.route_window)
        self.assertIs(operations.resolve_ml_mode, live_analysis.resolve_ml_mode)
        source = Path(operations.__file__).read_text(encoding='utf-8')
        self.assertIn('ml_mode = resolve_ml_mode()', source)
        self.assertIn('window=observed, ml_mode=ml_mode', source)
        self.assertIn('"ml_mode": ml_mode', source)  # replay saves the mode beside the result

    def test_ui_names_the_actual_mode_from_the_stored_record(self):
        script = (Path(operations.__file__).parent / 'web' / 'operations.js').read_text(encoding='utf-8')
        self.assertIn("opsMlEvidence(data.ml_result, result?.api_id, data.ml_mode)", script)
        self.assertIn("mlMode === 'request' ? '요청 단위 모드", script)
        self.assertIn("mlMode === 'window' ? '구간 호환 모드", script)


if __name__ == '__main__':
    unittest.main()
