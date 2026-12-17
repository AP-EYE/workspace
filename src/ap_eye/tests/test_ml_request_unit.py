"""Per-request ML unit/contract tests (pure: no DB, no network, no operating data).

The fitted model below is a TEST-ONLY fixture trained on synthetic projections; nothing here is a model
quality or accuracy claim. DB-backed integration (evaluate_import / replay / stage2 enqueue) is NOT exercised.
"""
import json
import math
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import skops.io as skops_io

from ap_eye.analyzers import ml_bundle
from ap_eye.analyzers.ml_bundle import BundleError, load_bundle, load_bundle_bytes
from ap_eye.analyzers.ml_request_adapter import (ESTIMATOR_FEATURES, EXTRA_FEATURES, REQUEST_FEATURE_SCHEMA,
                                                 REQUEST_FEATURES, project_requests, request_row, request_to_vector,
                                                 safe_features, unscorable_reason, unscorable_reason_variable)
from ap_eye.analyzers.ml_request_scoring import score_requests, window_requests
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
from ap_eye.analyzers.train_ml_screening import main as train_cli
from ap_eye.analyzers.train_ml_screening import train_bundle, train_request_bundle, request_training_rows
from ap_eye.model.routing import route_first_stage, sequential_first_stage
from ap_eye.model.stage2 import ml_observation
from ap_eye.ops import ml_models
from ap_eye.ops.live_analysis import build_request_ml_result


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


API = 'GET /notes/{id}'
ACTOR = 'actor-1'
T0 = '2026-11-26T00:00:00Z'


def raw(request_id='r1', time=T0, method='GET', query='', body=0, duration=12.0, actor='secret-token', response=5,
        status=200):
    return {'request_id': request_id, 'time': time, 'method': method, 'path': '/notes/42?x', 'query': query,
            'actor': actor, 'duration_ms': duration, 'status': status,
            'request': {'bytes': body, 'content': 'SECRET-BODY'}, 'response': {'bytes': response}}


def project(events, api=API, actor=ACTOR, **flags):
    return project_requests([{'event': event, 'api_id': api, 'actor': actor, **flags} for event in events])


def synthetic_training(api=API):
    events = [raw(f'train-{i}', method='GET' if i % 4 else 'POST', query='q' if i % 3 else '',
                  body=(i % 5) * 10, duration=5.0 + i % 7, response=5 + (i % 4) * 7) for i in range(60)]
    return project(events, api=api)


def fitted(tmp: Path, api=API):
    path = tmp / 'request.skops'
    bundle, skipped = train_request_bundle(detector_name='iforest', api_id=api, requests=synthetic_training(api),
                                           params={'contamination': 0.1, 'random_state': 0}, output_path=path)
    return bundle, path


class ProjectionTests(unittest.TestCase):
    def test_two_requests_same_window_are_two_samples(self):
        rows = project([raw('a'), raw('b', time='2026-11-26T00:00:05Z')])
        self.assertEqual(2, len(rows))
        self.assertEqual(2, len({row['request_key'] for row in rows}))

    def test_duplicate_bytes_distinct_ids_not_collapsed_and_idless_duplicates_kept(self):
        same = project([raw('a'), raw('b')])
        self.assertEqual(same[0]['features'], same[1]['features'])
        self.assertNotEqual(same[0]['request_key'], same[1]['request_key'])
        idless = project([raw(None), raw(None), raw(None)])
        self.assertEqual(3, len({row['request_key'] for row in idless}))
        repeated_id = project([raw('a'), raw('a')])
        self.assertEqual(2, len({row['request_key'] for row in repeated_id}))

    def test_order_invariance(self):
        events = [raw('a', body=1), raw('b', body=2), raw(None, body=3), raw(None, body=3)]
        forward, backward = project(events), project(list(reversed(events)))
        self.assertEqual(sorted(json.dumps(r, sort_keys=True) for r in forward),
                         sorted(json.dumps(r, sort_keys=True) for r in backward))

    def test_projection_is_non_sensitive(self):
        text = json.dumps(project([raw('req-id-123', query='token=abc')]))
        for secret in ('secret-token', 'SECRET-BODY', 'req-id-123', 'token=abc', '/notes/42'):
            self.assertNotIn(secret, text)

    def test_missing_is_not_zero_and_status_not_a_feature(self):
        self.assertIsNone(request_row({**project([raw()])[0]['features'], 'duration_ms': None}))
        broken = project([{**raw(), 'request': {'bytes': None}}])[0]
        self.assertEqual(-1, broken['features']['request_bytes'])  # persisted unknown is -1, never None/0
        self.assertIsNone(request_to_vector(broken))  # mandatory byte measurement missing -> held
        self.assertEqual(-1, project([raw(method='TRACE', query=None)])[0]['features']['query_param_count'])
        self.assertNotIn('status', REQUEST_FEATURES)
        self.assertEqual(0, project([raw(body=0)])[0]['features']['request_bytes'])  # real zero stays 0
        self.assertEqual(2, project([raw()])[0]['features']['status_class'])

    def test_old_window_adapter_cannot_score_one_request(self):
        from ap_eye.analyzers.ml_window_adapter import window_to_vector
        self.assertIsNone(window_to_vector({'api_id': API, 'requests': 1, 'distinct_ratio': 1.0,
                                            'median_gap_seconds': None, 'error_ratio': 0.0}))


class WindowSelectionTests(unittest.TestCase):
    def setUp(self):
        self.projected = project([raw('a', time='2026-11-26T00:00:10Z'), raw('b', time='2026-11-26T00:04:59Z'),
                                  raw('c', time='2026-11-26T00:05:01Z')])
        self.events = [{'timestamp': p['timestamp'], 'api_id': API, 'actor': ACTOR, 'record_id': None, 'status': 200}
                       for p in self.projected]

    def test_multiple_completed_windows_select_only_their_requests(self):
        first, why = window_requests(self.projected, self.events, api_id=API, actor=ACTOR,
                                     start='2026-11-26T00:00:00Z', seconds=300)
        second, _ = window_requests(self.projected, self.events, api_id=API, actor=ACTOR,
                                    start='2026-11-26T00:05:00Z', seconds=300)
        self.assertEqual((2, 1), (len(first), len(second)))
        self.assertIsNone(why)

    def test_legacy_or_partial_projection_is_unavailable_not_clear(self):
        self.assertEqual((None, 'legacy_projection'), window_requests(
            None, self.events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300))
        self.assertEqual((None, 'projection_mismatch'), window_requests(
            self.projected[:1], self.events, api_id=API, actor=ACTOR, start='2026-11-26T00:00:00Z', seconds=300))
        result = build_request_ml_result(None, 'legacy_projection')
        self.assertEqual('unavailable', result['status'])
        self.assertEqual('insufficient', route_first_stage({'status': 'ok', 'alert': False}, result)['state'])

    def test_split_invariance(self):
        whole, _ = window_requests(self.projected, self.events, api_id=API, actor=ACTOR,
                                   start='2026-11-26T00:00:00Z', seconds=300)
        shuffled = list(reversed(self.projected))
        again, _ = window_requests(shuffled, self.events, api_id=API, actor=ACTOR,
                                   start='2026-11-26T00:00:00Z', seconds=300)
        self.assertEqual(whole, again)


class TrainingServingTests(unittest.TestCase):
    def test_training_and_serving_vectors_are_identical_and_missing_is_skipped(self):
        projections = synthetic_training() + project([raw('bad', duration=None)])
        rows, skipped = request_training_rows(projections)
        self.assertEqual((60, 1), (len(rows), skipped))
        for projection, row in zip(projections, rows):
            self.assertEqual(row, request_to_vector(projection)['observed_window'])
            self.assertEqual(list(ESTIMATOR_FEATURES), request_to_vector(projection)['features'])

    def test_scores_each_request_independently_matching_model(self):
        with TemporaryDirectory() as tmp:
            bundle, path = fitted(Path(tmp))
            loaded = load_bundle(path)
            reqs = project([raw('a'), raw('b'), raw('c', body=10_000_000, duration=80_000.0)])
            result = score_requests(loaded, reqs)
            self.assertEqual('request', result['unit'])
            self.assertEqual(3, result['request_count'])
            by_key = {item['request_key']: item for item in result['requests']}
            self.assertEqual({r['request_key'] for r in reqs}, set(by_key))
            for req in reqs:  # per-request score == direct model score on the shared row
                direct = float(loaded.model.decision_function([request_row(req['features'])])[0])
                self.assertAlmostEqual(direct, by_key[req['request_key']]['score'])
                self.assertEqual(direct > loaded.model.threshold_, by_key[req['request_key']]['anomalous'])
            top = max(by_key.values(), key=lambda item: item['score'])
            self.assertEqual(top['score'], result['score'])
            self.assertEqual(result['anomalous'], any(i['anomalous'] for i in by_key.values()))
            self.assertEqual(result['scored_count'], 3)

    def test_unscorable_request_blocks_clear_but_not_hit(self):
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp))
            loaded = load_bundle(path)
            mixed = score_requests(loaded, project([raw('a'), raw('x', duration=None)]))
            if mixed['status'] == 'ok':
                self.assertTrue(mixed['anomalous'])  # only a hit may survive an unusable sibling
            else:
                self.assertEqual('insufficient_data', mixed['status'])
            only_bad = score_requests(loaded, project([raw('x', duration=None)]))
            self.assertEqual('insufficient_data', only_bad['status'])
            other_api = score_requests(loaded, project([raw('a')], api='GET /other'))
            self.assertEqual('unavailable', other_api['status'])
            self.assertEqual('insufficient', route_first_stage({'status': 'ok', 'alert': False}, other_api)['state'])

    def test_empty_window_is_insufficient(self):
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp))
            self.assertEqual('insufficient_data', score_requests(load_bundle(path), [])['status'])

    def test_cli_trains_request_bundle_from_projection_json(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'in.json'
            training = synthetic_training()
            source.write_text(json.dumps({'api_id': API, 'requests': training,
                                          'split_manifest': {'train': [item['request_key'] for item in training]}}),
                              encoding='utf-8')
            out = Path(tmp) / 'm.skops'
            self.assertEqual(0, train_cli(['--detector', 'iforest', '--input', str(source), '--output', str(out),
                                           '--params', '{"contamination":0.1,"random_state":0}']))
            bundle = load_bundle(out)
            self.assertEqual((2, 'request', REQUEST_FEATURE_SCHEMA, 60),
                             (bundle.schema_version, bundle.unit, bundle.feature_schema, bundle.trained_windows))


    def test_persisted_rows_are_bounded_and_carry_only_key_status_score(self):
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp))
            loaded = load_bundle(path)
            reqs = project([raw(f'q{i}', body=10_000_000 if i == 7 else 0, duration=80_000.0 if i == 7 else 12.0)
                            for i in range(120)] + [raw('bad', duration=None)])
            result = score_requests(loaded, reqs)
        self.assertEqual((121, 120), (result['request_count'], result['scored_count']))
        self.assertEqual(1, result['unscorable_count'])
        self.assertTrue(result['requests_truncated'])
        self.assertEqual(50, len(result['requests']))
        allowed = {'request_key', 'status', 'reason', 'score', 'threshold', 'anomalous'}
        self.assertTrue(all(set(row) <= allowed for row in result['requests']))
        statuses = [row['status'] for row in result['requests']]
        self.assertIn('insufficient_data', statuses)  # the unmeasured request is kept visible, never dropped for a clear
        self.assertTrue(result['anomalous'])  # one valid hit stays a hit despite the unscorable sibling
        self.assertEqual((True, result['score']), (result['requests'][0]['anomalous'], result['requests'][0]['score']))
        self.assertEqual('insufficient_data', result['requests'][1]['status'])  # unscorable right after the top hit


class BundleCompatibilityTests(unittest.TestCase):
    def test_schema_version_is_two_and_legacy_schema_one_is_rejected(self):
        self.assertEqual(2, ml_bundle.SCHEMA_VERSION)
        with TemporaryDirectory() as tmp:
            bundle, path = fitted(Path(tmp))
            raw_dict = bundle.to_dict()
            raw_dict['schema_version'] = 1
            for key in ('unit', 'feature_schema'):
                raw_dict.pop(key)
            legacy = skops_io.dumps(raw_dict)
            with self.assertRaisesRegex(BundleError, 'legacy aggregate-window'):
                load_bundle_bytes(legacy, detector_name='iforest')

    def test_window_trained_bundle_is_not_servable_for_requests(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'w.skops'
            rows = [[50 + i, 0.9, 5.0, 0.01] for i in range(30)]
            bundle = train_bundle(detector_name='iforest', features=list(WINDOW_FEATURES), api_id=API,
                                  baseline_windows=rows, params={'random_state': 0}, output_path=path,
                                  unit='window', feature_schema='legacy-window-4d')
            result = score_requests(bundle, project([raw()]))
            self.assertEqual(('unavailable', 'incompatible_model'), (result['status'], result['reason']))

    def test_activation_check_rejects_window_features(self):
        class Conn:  # verify_stored only needs the scoped payload; no DB is touched
            pass
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'w.skops'
            train_bundle(detector_name='iforest', features=list(WINDOW_FEATURES), api_id=API,
                         baseline_windows=[[50 + i, 0.9, 5.0, 0.01] for i in range(30)],
                         params={'random_state': 0}, output_path=path, unit='window', feature_schema='x')
            import base64, hashlib
            data = path.read_bytes()
            payload = {'bundle_b64': base64.b64encode(data).decode(), 'bundle_sha256': hashlib.sha256(data).hexdigest(),
                       'detector_name': 'iforest'}
            original = ml_models._scoped_payload
            ml_models._scoped_payload = lambda conn, context, key: payload
            try:
                with self.assertRaises(ml_models.MlModelError) as caught:
                    ml_models.verify_stored(Conn(), {'environment': 'test', 'source_name': 's'}, 'k')
                self.assertEqual(400, caught.exception.status)
                _, good = fitted(Path(tmp))
                data = good.read_bytes()
                payload.update(bundle_b64=base64.b64encode(data).decode(), bundle_sha256=hashlib.sha256(data).hexdigest())
                self.assertIs(payload, ml_models.verify_stored(Conn(), {'environment': 'test', 'source_name': 's'}, 'k'))
            finally:
                ml_models._scoped_payload = original

    def test_no_active_model_means_unavailable_never_a_placeholder_clear(self):
        self.assertEqual('unavailable', build_request_ml_result(project([raw()]))['status'])


class SequentialGateTests(unittest.TestCase):
    def run_gate(self, rule):
        calls = []
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp))
            bundle = load_bundle(path)

            def run_ml():
                calls.append(1)
                return score_requests(bundle, project([raw('a'), raw('b')]))

            ml, route = sequential_first_stage(rule, run_ml)
        return ml, route, calls

    def test_rule_hit_and_held_never_call_ml(self):
        for rule in ({'status': 'ok', 'alert': True}, {'status': 'insufficient_data', 'alert': None},
                     {'status': 'error'}, None):
            ml, route, calls = self.run_gate(rule)
            self.assertEqual([], calls)
            self.assertEqual('not_run', ml['status'])

    def test_rule_clear_scores_requests_and_routes_per_result(self):
        ml, route, calls = self.run_gate({'status': 'ok', 'alert': False})
        self.assertEqual([1], calls)
        self.assertEqual('request', ml['unit'])
        self.assertEqual(2, len(ml['requests']))
        self.assertIn(route['reason'], ('both_clear', 'ml_hit'))

    def test_stage2_evidence_carries_only_bounded_request_counts(self):
        ml, route, _ = self.run_gate({'status': 'ok', 'alert': False})
        observation = ml_observation(ml)
        self.assertEqual('request', observation['unit'])
        self.assertEqual(2, observation['request_count'])
        self.assertNotIn('requests', observation)
        self.assertNotIn('request_key', json.dumps(observation))


class EvaluateImportRequestPathTests(unittest.TestCase):
    """Real evaluate_import producer with a recording fake connection (NO database): rule gate -> per-request ML."""

    def run_import(self, *, rule_clear, with_projection=True, model=True):
        import base64
        import hashlib
        from contextlib import nullcontext
        from unittest.mock import patch
        from ap_eye.ops import live_analysis
        from ap_eye.tests.sample_rules import fixed_rules
        from ap_eye.tests.test_default_analyzer import API as BATCH_API, event_batch
        from ap_eye.tests.test_live_analysis_routing import Connection, clear_rule_engine, REAL_EVALUATE

        batch = {**event_batch(), 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
                 'min_valid_start': None}
        if with_projection:  # identical bytes, distinct request ids, one per rule event
            batch['ml_requests'] = project_requests([
                {'event': raw(f'q{i}', time=event['timestamp']), 'api_id': BATCH_API, 'actor': 'alice'}
                for i, event in enumerate(batch['events'])])
        conn = Connection()
        with TemporaryDirectory() as tmp:
            _, path = fitted(Path(tmp), api=BATCH_API)
            data = path.read_bytes()
            named = {'id': 'm1', 'payload': {'name': 'test-fixture', 'detector_name': 'iforest',
                                             'bundle_b64': base64.b64encode(data).decode(),
                                             'bundle_sha256': hashlib.sha256(data).hexdigest()}}
            from unittest.mock import patch as _p
            with _p.object(live_analysis, '_named_model', return_value=named if model else None) as lookup,                     _p.object(live_analysis, 'evaluate_events', side_effect=clear_rule_engine if rule_clear else REAL_EVALUATE),                     _p.object(live_analysis, 'first_stage_selector', return_value='rules'),                     _p.object(live_analysis, 'enqueue') as enqueued:
                live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
        return conn.rows[-1][1], enqueued.call_args.args[2], lookup

    def test_rule_clear_persists_one_result_per_request(self):
        payload, queued, lookup = self.run_import(rule_clear=True)
        ml = payload['ml_result']
        self.assertEqual(('request', 20, 20), (ml['unit'], ml['request_count'], len(ml['requests'])))
        self.assertEqual(20, len({item['request_key'] for item in ml['requests']}))  # duplicates not collapsed
        self.assertEqual(ml, queued['ml_result'])
        self.assertEqual('test-fixture', ml['detail']['model_name'])
        self.assertIn(payload['routing']['reason'], ('both_clear', 'ml_hit'))
        self.assertIs(payload['window_verified'], False)
        self.assertEqual(1, lookup.call_count)

    def test_rule_hit_never_looks_up_or_calls_ml(self):
        payload, _, lookup = self.run_import(rule_clear=False)
        self.assertEqual(0, lookup.call_count)
        self.assertEqual({'status': 'not_run', 'reason': 'rule_hit'}, payload['ml_result'])

    def test_legacy_batch_without_projection_is_held_not_cleared(self):
        payload, _, lookup = self.run_import(rule_clear=True, with_projection=False)
        self.assertEqual(('unavailable', 'legacy_projection'), (payload['ml_result']['status'], payload['ml_result']['reason']))
        self.assertEqual(('insufficient', 'ml_unusable'), (payload['routing']['state'], payload['routing']['reason']))
        self.assertEqual(0, lookup.call_count)

    def test_no_request_model_is_unavailable_not_placeholder(self):
        payload, _, _ = self.run_import(rule_clear=True, model=False)
        self.assertEqual(('unavailable', 'no_request_model'), (payload['ml_result']['status'], payload['ml_result']['reason']))
        self.assertEqual('ml_unusable', payload['routing']['reason'])

    def test_stage2_source_signature_tracks_per_request_results(self):
        from ap_eye.ops.stage2_jobs import source_signature
        payload, _, _ = self.run_import(rule_clear=True)
        changed = json.loads(json.dumps(payload))
        changed['ml_result']['requests'][0]['score'] += 0.25
        self.assertNotEqual(source_signature(payload), source_signature(changed))


class OperationsProjectionTests(unittest.TestCase):
    def test_projection_matches_rule_events_and_drops_anonymous(self):
        from unittest.mock import patch
        from ap_eye.ops import operations
        events = [{**raw('a', time=T0), 'path': '/notes/7', 'actor': 'tok-1'},
                  {**raw('b', time=T0), 'path': '/notes/7', 'actor': 'tok-1'},  # same bytes, distinct id
                  {**raw('c', time=T0), 'path': '/notes/7', 'actor': None}]
        with patch.object(operations, 'list_apis', return_value=[]):
            safe, anonymous = operations.normalize_events(None, events)
            projected = operations.request_projections(None, events)
        self.assertEqual(1, anonymous)
        self.assertEqual(2, len(safe))
        self.assertEqual([(e['api_id'], e['actor'], e['timestamp']) for e in safe],
                         [(p['api_id'], p['actor'], p['timestamp']) for p in projected])
        self.assertEqual(2, len({p['request_key'] for p in projected}))
        self.assertNotIn('tok-1', json.dumps(projected))
        self.assertNotIn('request_id', safe[0])  # rule events keep their old, strict shape


# ---------------------------------------------------------------------------------------------------------------
# /2 owner-aware contract (plan sections 2 and 4). Pure: no DB, no network.
# ---------------------------------------------------------------------------------------------------------------
PERSISTED = ['response_bytes', 'response_object_count', 'status_class', 'duration_ms', 'request_bytes',
             'query_param_count', 'record_sequential', 'owner_is_other']
ESTIMATOR = PERSISTED + [name + '_was_missing' for name in PERSISTED]
GOOD2 = {'response_bytes': 20, 'response_object_count': 1, 'status_class': 2, 'duration_ms': 5.0, 'request_bytes': 10,
         'query_param_count': 1, 'record_sequential': 0, 'owner_is_other': 0}


def legacy_v1_bundle(path: Path):
    """A /1 four-feature request bundle exactly as the old contract stored it (cannot be made by train_bundle)."""
    import dataclasses
    from ap_eye.analyzers.ml_bundle import save_bundle
    window = train_bundle(detector_name='iforest', features=['method_read_only', 'has_query', 'request_body_bytes', 'duration_ms'],
                          api_id=API, baseline_windows=[[1, i % 2, i * 3, 5.0 + i % 4] for i in range(30)],
                          params={'random_state': 0}, output_path=path.with_suffix('.tmp'))
    old = dataclasses.replace(window, unit='request', feature_schema='ap-eye.ml-request-features/1')
    save_bundle(old, path, overwrite=True)
    return load_bundle(path)


class Request2ContractTests(unittest.TestCase):
    def test_gateway_and_projection_agree_on_count_limits(self):
        from ap_eye.collector.gateway import EVIDENCE_SCHEMA, to_event
        for value, expected in ((0, 0), (100_000, 100_000), (100_001, None), (-1, None),
                                (True, None), (1.0, None), (None, None)):
            with self.subTest(value=value):
                evidence = {'schema': EVIDENCE_SCHEMA, 'request': {'query_params': value},
                            'response': {}, 'owners': {'status': 'not_configured', 'ids': []}}
                event = to_event({'time': T0, 'method': 'GET', 'path': '/test', 'status': 200, 'evidence': evidence})
                self.assertEqual(expected, event['evidence']['request']['query_params'])
                projected = safe_features({'evidence': evidence})
                self.assertEqual(-1 if expected is None else expected, projected['query_param_count'])

    def test_variable_and_fixed_schemas_validate_only_their_own_measurements(self):
        for value, reason in ((0, None), (0.5, None), (-1, 'missing_feature'), (True, 'invalid_feature'),
                              (float('nan'), 'invalid_feature'), (float('inf'), 'invalid_feature')):
            with self.subTest(value=value):
                features = {**GOOD2, 'duration_ms': value}
                self.assertEqual(reason, unscorable_reason(features))
                self.assertEqual(reason, unscorable_reason_variable(['duration_ms'], features))
                self.assertIsNone(unscorable_reason_variable(['response_bytes'], features))

    def test_persisted_and_estimator_order_are_exactly_the_frozen_contract(self):
        self.assertEqual('ap-eye.ml-request-features/2', REQUEST_FEATURE_SCHEMA)
        self.assertEqual('request', __import__('ap_eye.analyzers.ml_request_adapter', fromlist=['x']).REQUEST_UNIT)
        self.assertEqual(PERSISTED, list(REQUEST_FEATURES))
        self.assertEqual(ESTIMATOR, list(ESTIMATOR_FEATURES))
        self.assertEqual(16, len(ESTIMATOR_FEATURES))

    def test_one_order_everywhere_export_training_bundle_serving_and_metadata(self):
        """The persisted order and the post-expansion estimator order are identical on every path (shared test)."""
        projection = project([raw('a', query='x=1')])[0]
        # #214 (12/4): projections also carry EXTRA_FEATURES (e.g. unique_targets_recent), appended after
        # the frozen 8 -- a variable-schema bundle may use them; the fixed /2 contract below ignores them.
        self.assertEqual(PERSISTED + list(EXTRA_FEATURES), list(projection['features']))  # export / projection keys
        row = request_row(projection['features'])
        persisted = [float(projection['features'][name]) for name in PERSISTED]
        self.assertEqual([0.0 if v == -1 else v for v in persisted] + [1.0 if v == -1 else 0.0 for v in persisted], row)  # -1 -> 0 + indicators
        self.assertEqual(ESTIMATOR, request_to_vector(projection)['features'])        # vector contract
        self.assertEqual(row, request_to_vector(projection)['observed_window'])
        with TemporaryDirectory() as tmp:
            bundle, path = fitted(Path(tmp))
            self.assertEqual(ESTIMATOR, list(bundle.features))                          # training
            loaded = load_bundle(path)                                                  # bundle validation
            self.assertEqual(ESTIMATOR, list(loaded.features))
            self.assertEqual((16, 2), (loaded.model.n_features_in_, loaded.schema_version))  # true dimension; format v2
            served = score_requests(loaded, [projection])                               # serving
            self.assertEqual(list(REQUEST_FEATURES), served['detail']['feature_order'])
            self.assertEqual(16, served['detail']['estimator_dim'])
            self.assertEqual(REQUEST_FEATURE_SCHEMA, served['detail']['feature_schema'])
            payload, _ = ml_models.validate_upload('m', 'iforest', __import__('base64').b64encode(path.read_bytes()).decode())
            self.assertEqual(ESTIMATOR, payload['features'])                            # upload / UI metadata
            self.assertEqual(REQUEST_FEATURE_SCHEMA, payload['feature_schema'])
            from ap_eye.analyzers.train_ml_screening import request_training_rows
            self.assertEqual([row], request_training_rows([projection])[0])            # trainer rows == serving rows
        docs = (Path(__file__).resolve().parents[3] / 'docs' / 'ml-request-migration.md').read_text(encoding='utf-8')
        self.assertIn(REQUEST_FEATURE_SCHEMA, docs)                                     # documentation
        self.assertEqual(sorted(PERSISTED, key=docs.index), PERSISTED)                  # documented in the same order
        ui = (Path(__file__).resolve().parents[1] / 'ops' / 'web' / 'operations.js').read_text(encoding='utf-8')
        self.assertIn(REQUEST_FEATURE_SCHEMA, ui)                                       # UI metadata knows the same id

    def test_missing_is_imputed_to_zero_with_an_indicator_in_the_same_order(self):
        base = {**GOOD2, 'response_object_count': -1, 'record_sequential': -1, 'owner_is_other': -1}
        row = request_row(base)
        self.assertEqual([20.0, 0.0, 2.0, 5.0, 10.0, 1.0, 0.0, 0.0], row[:8])
        self.assertEqual([0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0], row[8:])
        self.assertTrue(all(isinstance(v, float) and math.isfinite(v) for v in row))

    def test_unknown_owner_is_never_other_and_is_distinguishable_from_self(self):
        unknown = request_row({**GOOD2, 'owner_is_other': -1})
        own = request_row({**GOOD2, 'owner_is_other': 0})
        other = request_row({**GOOD2, 'owner_is_other': 1})
        self.assertEqual((0.0, 1.0), (unknown[7], unknown[15]))
        self.assertEqual((0.0, 0.0), (own[7], own[15]))
        self.assertEqual((1.0, 0.0), (other[7], other[15]))
        self.assertNotEqual(unknown, other)  # -1 must never collapse into "other"
        self.assertEqual(-1, project([raw()])[0]['features']['owner_is_other'])  # no ownership evidence -> -1, not 1
        self.assertEqual(-1, project_requests([{'event': raw(), 'api_id': API, 'actor': ACTOR, 'owner_is_other': 7,
                                                'record_sequential': True}])[0]['features']['owner_is_other'])

    def test_mandatory_fields_hold_but_optional_unknowns_are_scored(self):
        for name in ('response_bytes', 'status_class', 'duration_ms', 'request_bytes', 'query_param_count'):
            with self.subTest(name=name):
                self.assertIsNone(request_row({**GOOD2, name: -1}))
        for name in ('response_object_count', 'record_sequential', 'owner_is_other'):
            with self.subTest(name=name):
                self.assertIsNotNone(request_row({**GOOD2, name: -1}))
        self.assertIsNone(request_row({**GOOD2, 'owner_is_other': None}))  # null is invalid, never "missing"

    def test_status_class_handles_every_hundred_including_1xx(self):
        got = {s: project([raw(status=s)])[0]['features']['status_class'] for s in (101, 200, 204, 302, 404, 503)}
        self.assertEqual({101: 1, 200: 2, 204: 2, 302: 3, 404: 4, 503: 5}, got)
        self.assertEqual(-1, project([{**raw(), 'status': 99}])[0]['features']['status_class'])
        self.assertEqual(-1, project([{**raw(), 'status': 600}])[0]['features']['status_class'])
        self.assertEqual(-1, project([{**raw(), 'status': True}])[0]['features']['status_class'])

    def test_response_bytes_are_kept_for_every_status_not_2xx_only(self):
        for status in (200, 404, 500):
            self.assertEqual(77, project([raw(status=status, response=77)])[0]['features']['response_bytes'])

    def test_query_param_count_rules(self):
        cases = {'': 0, 'a=1': 1, 'a=1&a=2': 2, 'a&&b=': 2, '&': 0, 'a=1&b=2&c=3': 3}
        for query, count in cases.items():
            with self.subTest(query=query):
                self.assertEqual(count, project([raw(query=query)])[0]['features']['query_param_count'])
        observed_none = {**raw(query=None), 'query_present': False}
        self.assertEqual(0, project([observed_none])[0]['features']['query_param_count'])
        unmeasured = {**raw(query=None), 'query_present': True}  # a query existed but its size is unknown: NOT zero
        self.assertEqual(-1, project([unmeasured])[0]['features']['query_param_count'])
        self.assertIsNone(request_to_vector(project([unmeasured])[0]))

    def test_response_object_count_comes_from_the_original_body_or_evidence_only(self):
        full = {**raw(), 'response': {'bytes': 9, 'logged': 'full', 'content': [{}, {}, {}]}}
        one = {**raw(), 'response': {'bytes': 9, 'logged': 'full', 'content': {'a': 1}}}
        withheld = {**raw(), 'response': {'bytes': 9, 'logged': 'withheld'}}
        counts = [project([e])[0]['features']['response_object_count'] for e in (full, one, withheld, raw())]
        self.assertEqual([3, 1, -1, -1], counts)
        evidence = {'schema': 'ap-eye.request-evidence/1', 'request': {'query_params': 4},
                    'response': {'objects': 12}, 'owners': {'status': 'ok', 'ids': []}, 'login': None}
        derived = {**raw(query=None), 'response': {'bytes': 9, 'logged': 'derived'}, 'evidence': evidence}
        features = project([derived])[0]['features']
        self.assertEqual((12, 4), (features['response_object_count'], features['query_param_count']))

    def test_nothing_identifying_is_a_feature_or_survives_in_the_projection(self):
        event = {**raw('rid-xyz', query='token=SECRETQ'), 'path': '/notes/42', 'actor': 'bearer-SECRET'}
        projection = project([event], actor='pseudo-actor')[0]
        self.assertEqual(set(REQUEST_FEATURES) | set(EXTRA_FEATURES), set(projection['features']))
        text = json.dumps(projection)
        for secret in ('SECRETQ', 'bearer-SECRET', 'rid-xyz', '/notes/42', 'SECRET-BODY'):
            self.assertNotIn(secret, text)

    def test_vector_contract_documents_and_validates_request_unit(self):
        from ap_eye.analyzers.contract import validate_input
        vector = request_to_vector(project([raw()])[0])
        validate_input(vector)  # does not raise
        for broken in ({**vector, 'features': vector['features'][:8], 'observed_window': vector['observed_window'][:8]},
                       {**vector, 'baseline_windows': [vector['observed_window']]},
                       {**vector, 'observed_window': [float('nan')] + vector['observed_window'][1:]},
                       {**vector, 'observed_window': [True] + vector['observed_window'][1:]},
                       {**vector, 'unit': 'sample'}):
            with self.assertRaises(ValueError):
                validate_input(broken)

    def test_http_events_contract_is_not_widened_to_bodies_or_owner_ids(self):
        from ap_eye.analyzers.contract import EVENT_KEYS
        for name in ('owners', 'owner_is_other', 'evidence', 'response', 'request', 'query', 'body', 'token'):
            self.assertNotIn(name, EVENT_KEYS)


class Request1FailsClosedTests(unittest.TestCase):
    """Old /1 four-feature bundles, projections and configs never score and never activate."""

    def test_v1_request_bundle_is_not_scorable_or_activatable(self):
        from ap_eye.analyzers.ml_request_scoring import activation_problem, incompatible_reason
        with TemporaryDirectory() as tmp:
            old = legacy_v1_bundle(Path(tmp) / 'v1.skops')
            self.assertEqual(('request', 'ap-eye.ml-request-features/1'), (old.unit, old.feature_schema))
            self.assertIsNotNone(incompatible_reason(old))
            self.assertRegex(activation_problem(old), r'/1')
            result = score_requests(old, project([raw()]))
            self.assertEqual(('unavailable', 'incompatible_model'), (result['status'], result['reason']))
            self.assertEqual('insufficient', route_first_stage({'status': 'ok', 'alert': False}, result)['state'])

    def test_v1_projection_shape_is_unscorable_and_cannot_train(self):
        old = {'method_read_only': 1, 'has_query': 0, 'request_body_bytes': 0, 'duration_ms': 5.0}
        self.assertIsNone(request_row(old))
        item = {'request_key': 'k', 'timestamp': T0, 'api_id': API, 'actor': 'a', 'features': old}
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'key set'):
                train_request_bundle(detector_name='iforest', api_id=API, requests=[item], output_path=Path(tmp) / 'x.skops')

    def test_cannot_train_a_bundle_labelled_v1_or_with_the_four_features(self):
        with TemporaryDirectory() as tmp:
            for schema, feats in (('ap-eye.ml-request-features/1', ['method_read_only', 'has_query', 'request_body_bytes', 'duration_ms']),
                                  (REQUEST_FEATURE_SCHEMA, list(REQUEST_FEATURES))):  # /2 label with 8 (not 16) columns
                with self.subTest(schema=schema), self.assertRaises(ValueError):
                    train_bundle(detector_name='iforest', features=feats, api_id=API,
                                 baseline_windows=[[1.0] * len(feats)] * 20, output_path=Path(tmp) / 'x.skops',
                                 unit='request', feature_schema=schema)

    def test_activation_refuses_v1_through_the_real_verify_stored(self):
        import base64
        import hashlib
        with TemporaryDirectory() as tmp:
            legacy_v1_bundle(Path(tmp) / 'v1.skops')
            data = (Path(tmp) / 'v1.skops').read_bytes()
            payload = {'bundle_b64': base64.b64encode(data).decode(), 'bundle_sha256': hashlib.sha256(data).hexdigest(),
                       'detector_name': 'iforest'}
            with patch_scoped(payload):
                with self.assertRaises(ml_models.MlModelError) as caught:
                    ml_models.verify_stored(object(), {'environment': 'test', 'source_name': 's'}, 'k')
            self.assertEqual(400, caught.exception.status)

    def test_a_bundle_claiming_v2_with_reordered_features_is_rejected_at_load(self):
        with TemporaryDirectory() as tmp:
            bundle, _ = fitted(Path(tmp))
            forged = bundle.to_dict()
            forged['features'] = list(reversed(forged['features']))
            with self.assertRaisesRegex(BundleError, 'claims the request feature schema'):
                load_bundle_bytes(skops_io.dumps(forged), detector_name='iforest')
            forged = bundle.to_dict()
            forged['unit'] = 'window'
            with self.assertRaisesRegex(BundleError, 'claims the request feature schema'):
                load_bundle_bytes(skops_io.dumps(forged), detector_name='iforest')


def patch_scoped(payload):
    from unittest.mock import patch
    return patch.object(ml_models, '_scoped_payload', lambda conn, context, key: payload)


class AblationAndTrainerTests(unittest.TestCase):
    def test_owner_out_ablation_is_a_distinct_experiment_bundle_never_production(self):
        import base64
        import hashlib
        from ap_eye.analyzers.ml_request_scoring import activation_problem
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ablation.skops'
            bundle, skipped = train_request_bundle(detector_name='iforest', api_id=API, requests=synthetic_training(),
                                                   params={'random_state': 0}, output_path=path,
                                                   ablation_exclude=('owner_is_other',))
            self.assertEqual('ap-eye.ml-request-features/2-ablation', bundle.feature_schema)
            self.assertEqual(14, len(bundle.features))
            self.assertNotIn('owner_is_other', bundle.features)
            self.assertNotIn('owner_is_other_was_missing', bundle.features)
            loaded = load_bundle(path)
            self.assertEqual(14, loaded.model.n_features_in_)
            self.assertRegex(activation_problem(loaded), 'ablation')
            self.assertEqual('unavailable', score_requests(loaded, project([raw()]))['status'])
            data = path.read_bytes()
            payload = {'bundle_b64': base64.b64encode(data).decode(), 'bundle_sha256': hashlib.sha256(data).hexdigest(),
                       'detector_name': 'iforest'}
            with patch_scoped(payload), self.assertRaises(ml_models.MlModelError) as caught:
                ml_models.verify_stored(object(), {'environment': 'test', 'source_name': 's'}, 'k')
            self.assertEqual(400, caught.exception.status)
            with self.assertRaises(ValueError):  # an ablation can not be passed off as the production schema
                train_bundle(detector_name='iforest', features=bundle.features, api_id=API,
                             baseline_windows=[[1.0] * 14] * 20, output_path=Path(tmp) / 'y.skops', unit='request',
                             feature_schema=REQUEST_FEATURE_SCHEMA)

    def test_trainer_rejects_labels_other_apis_foreign_schema_and_bad_manifests(self):
        good = synthetic_training()
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / 'm.skops'
            def attempt(requests, **kw):
                return train_request_bundle(detector_name='iforest', api_id=API, requests=requests, output_path=out,
                                            params={'random_state': 0}, overwrite=True, **kw)
            with self.assertRaisesRegex(ValueError, 'labels are never training input'):
                attempt([{**good[0], 'label': 'attack'}] + good[1:])
            with self.assertRaisesRegex(ValueError, 'non-contract keys'):
                attempt([{**good[0], 'record_id': 'r-1'}] + good[1:])
            with self.assertRaisesRegex(ValueError, 'single-API'):
                attempt(good[:-1] + [{**good[-1], 'api_id': 'GET /other'}])
            with self.assertRaisesRegex(ValueError, 'feature_schema'):
                attempt([{**good[0], 'feature_schema': 'ap-eye.ml-request-features/1'}] + good[1:])
            with self.assertRaisesRegex(ValueError, 'disjoint'):
                attempt(good, split_manifest={'train': [good[0]['request_key']], 'evaluation': [good[0]['request_key']]})
            with self.assertRaisesRegex(ValueError, 'not in the projections'):
                attempt(good, split_manifest={'train': ['nope']})
            with self.assertRaisesRegex(ValueError, 'duplicate request_key'):
                attempt(good + good[:1])
            self.assertFalse(out.exists())

    def test_split_manifest_limits_the_fit_and_exclusions_are_reported(self):
        from ap_eye.analyzers.train_ml_screening import train_request_bundle_with_report
        good = synthetic_training() + project([raw('broken', duration=None)])
        manifest = {'train': [p['request_key'] for p in good[:40]] + [good[-1]['request_key']],
                    'evaluation': [p['request_key'] for p in good[40:60]]}
        with TemporaryDirectory() as tmp:
            bundle, report = train_request_bundle_with_report(
                detector_name='iforest', api_id=API, requests=good, params={'random_state': 0},
                output_path=Path(tmp) / 'm.skops', split_manifest=manifest)
        self.assertEqual(40, bundle.trained_windows)
        self.assertEqual((61, 20, 40, 1), (report['projections'], report['excluded_by_split'], report['trained'],
                                           report['excluded_unscorable']))
        self.assertEqual({'missing_feature': 1}, report['excluded_reasons'])

    def test_calibration_freezes_a_heldout_quantile_threshold_with_its_source(self):
        import numpy as np
        from ap_eye.analyzers.train_ml_screening import train_request_bundle_with_report
        good = synthetic_training()
        manifest = {'train': [p['request_key'] for p in good[:40]], 'calibration': [p['request_key'] for p in good[40:60]]}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'cal.skops'
            bundle, report = train_request_bundle_with_report(
                detector_name='iforest', api_id=API, requests=good, params={'random_state': 0}, output_path=path,
                split_manifest=manifest, calibration_fp_budget=0.1)
            loaded = load_bundle(path)
            self.assertEqual(40, loaded.trained_windows)  # the fit never saw calibration rows
            self.assertEqual('calibration-quantile/fp=0.1/n=20', loaded.threshold_source)
            self.assertEqual(loaded.threshold, float(loaded.model.threshold_))
            rows = [request_row(p['features']) for p in good[40:60]]
            expected = float(np.quantile(loaded.model.decision_function(np.asarray(rows)), 0.9))
            self.assertEqual(expected, loaded.threshold)
            self.assertEqual(expected, report['calibration']['calibrated_threshold'])
            self.assertEqual(20, report['calibration']['calibration_rows'])
            self.assertIn('pyod_train_threshold', report['calibration'])
            # calibration without a calibration split / bad budgets are refused, nothing is written
            for kw, pattern in (({'split_manifest': {'train': manifest['train']}, 'calibration_fp_budget': 0.1}, 'calibration'),
                                ({'split_manifest': manifest, 'calibration_fp_budget': 1.5}, 'budget')):
                with self.assertRaisesRegex(ValueError, pattern):
                    train_request_bundle_with_report(detector_name='iforest', api_id=API, requests=good,
                                                     params={'random_state': 0}, output_path=Path(tmp) / 'no.skops', **kw)
            self.assertFalse((Path(tmp) / 'no.skops').exists())

    def test_threshold_source_validation_rejects_forged_sources(self):
        from ap_eye.analyzers.ml_bundle import is_valid_threshold_source
        for good in ('pyod.threshold_', 'calibration-quantile/fp=0.01/n=6000'):
            self.assertTrue(is_valid_threshold_source(good))
        for bad in ('', 'calibration-quantile', 'calibration-quantile/fp=2/n=5', 'calibration-quantile/fp=0.01/n=0',
                    'tuned-on-eval', None, 7):
            self.assertFalse(is_valid_threshold_source(bad))

    def test_a_only_ablation_drops_sequential_and_owner_and_is_never_production(self):
        from ap_eye.analyzers.ml_request_scoring import activation_problem
        with TemporaryDirectory() as tmp:
            bundle, _ = train_request_bundle(detector_name='iforest', api_id=API, requests=synthetic_training(),
                                             params={'random_state': 0}, output_path=Path(tmp) / 'a.skops',
                                             ablation_exclude=('record_sequential', 'owner_is_other'))
            self.assertEqual(12, len(bundle.features))
            for name in ('record_sequential', 'owner_is_other'):
                self.assertNotIn(name, bundle.features)
                self.assertNotIn(name + '_was_missing', bundle.features)
            self.assertRegex(activation_problem(load_bundle(Path(tmp) / 'a.skops')), 'ablation')

    def test_cli_requires_a_split_manifest_before_writing_anything(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'in.json'
            source.write_text(json.dumps({'api_id': API, 'requests': synthetic_training()}), encoding='utf-8')
            out = Path(tmp) / 'm.skops'
            self.assertEqual(1, train_cli(['--detector', 'iforest', '--input', str(source), '--output', str(out)]))
            self.assertFalse(out.exists())


# ---------------------------------------------------------------------------------------------------------------
# Causal order of the stateful derivation shared by rule events and /2 projections (plan section 4).
# ---------------------------------------------------------------------------------------------------------------
USERS = {'owners': {'GET /api/users/{id}': {'owner': '/user/id'},
                    'GET /api/notes': {'items': '/data', 'owner': '/owner', 'visibility': '/vis', 'public': ['PUBLIC']}},
         'logins': {'POST /api/login': {'token': '/token', 'user': '/user/id'}}}
ALICE, BOB = 'hmac:alice-token', 'hmac:bob-token'


def at(seconds: int) -> str:
    return (datetime(2026, 11, 26, 0, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=seconds)).isoformat().replace('+00:00', 'Z')


def login(rid, seconds, token, user):
    return {**raw(rid, time=at(seconds), method='POST', actor=None), 'path': '/api/login',
            'response': {'bytes': 40, 'logged': 'full', 'content': {'token': token, 'user': {'id': user}}}}


def read_user(rid, seconds, actor, user_id, owner, status=200, content='auto'):
    body = {'user': {'id': owner}} if content == 'auto' else content
    return {**raw(rid, time=at(seconds), actor=actor), 'path': f'/api/users/{user_id}', 'status': status,
            'response': {'bytes': 30, 'logged': 'full' if body is not None else 'none', 'content': body}}


def derive(events, **state):
    from unittest.mock import patch
    from ap_eye.ops import operations
    from ap_eye.screening.ownership import Ownership
    projected = []
    with patch.object(operations, 'list_apis', return_value=[]):
        safe, anonymous = operations.normalize_events(None, events, ownership=Ownership(USERS), projected=projected, **state)
    return safe, projected, anonymous


class CausalOrderTests(unittest.TestCase):
    def owners(self, projected):
        return [p['features']['owner_is_other'] for p in projected]

    def test_login_before_read_links_the_requester_and_after_read_does_not(self):
        before = [login('l', 0, ALICE, 'alice'), read_user('a', 5, ALICE, 7, 'alice'), read_user('b', 9, ALICE, 8, 'bob')]
        self.assertEqual([0, 1], self.owners(derive(before)[1]))
        after = [read_user('a', 5, ALICE, 7, 'alice'), login('l', 6, ALICE, 'alice'), read_user('b', 9, ALICE, 8, 'bob')]
        self.assertEqual([-1, 1], self.owners(derive(after)[1]))  # a read never uses a LATER login; unknown is never "other"

    def test_same_second_order_follows_log_order(self):
        events = [login('l', 3, ALICE, 'alice'), read_user('a', 3, ALICE, 7, 'bob')]
        self.assertEqual([1], self.owners(derive(events)[1]))
        events = [read_user('a', 3, ALICE, 7, 'bob'), login('l', 3, ALICE, 'alice')]
        self.assertEqual([-1], self.owners(derive(events)[1]))

    def test_unlinked_token_absent_body_and_failed_reads_stay_unknown(self):
        events = [login('l', 0, ALICE, 'alice'), read_user('a', 2, BOB, 7, 'alice'),  # Bob's token never logged in
                  read_user('b', 3, ALICE, 8, 'bob', content=None),                       # no body evidence
                  read_user('c', 4, ALICE, 9, 'bob', status=403),                         # ownership is 2xx only
                  read_user('d', 5, ALICE, 10, 'bob', content={'user': {}})]              # owner field absent
        self.assertEqual([-1, -1, -1, -1], self.owners(derive(events)[1]))

    def test_public_only_and_mixed_responses(self):
        def notes(rid, seconds, items):
            return {**raw(rid, time=at(seconds), actor=ALICE), 'path': '/api/notes',
                    'response': {'bytes': 50, 'logged': 'full', 'content': {'data': items}}}
        events = [login('l', 0, ALICE, 'alice'),
                  notes('pub', 1, [{'owner': 'bob', 'vis': 'PUBLIC'}]),                         # shared-only -> excluded
                  notes('mix', 2, [{'owner': 'bob', 'vis': 'PUBLIC'}, {'owner': 'alice', 'vis': 'PRIVATE'}]),
                  notes('mixother', 3, [{'owner': 'alice', 'vis': 'PRIVATE'}, {'owner': 'bob', 'vis': 'PRIVATE'}])]
        safe, projected, _ = derive(events)
        self.assertEqual([-1, 0, 1], self.owners(projected))
        self.assertEqual('public', safe[0]['owner_status'])  # (the anonymous login request is not a rule row)

    def test_restart_loses_identity_and_sequence_state_but_carried_state_keeps_it(self):
        first = [login('l', 0, ALICE, 'alice'), read_user('a', 1, ALICE, 5, 'alice'), read_user('b', 2, ALICE, 6, 'alice')]
        second = [read_user('c', 20, ALICE, 7, 'bob')]
        identity, sequence = {}, []
        derive(first, identity=identity, sequence=sequence)
        carried = derive(second, identity=identity, sequence=sequence)[1][0]['features']
        self.assertEqual((1, 1), (carried['owner_is_other'], carried['record_sequential']))
        restarted = derive(second, identity={}, sequence=[])[1][0]['features']  # process restart: memory only
        self.assertEqual((-1, -1), (restarted['owner_is_other'], restarted['record_sequential']))

    def test_batch_boundaries_do_not_change_features(self):
        events = [login('l', 0, ALICE, 'alice')] + [
            read_user(f'r{i}', 10 + 20 * i, ALICE, 100 + i, 'alice' if i % 3 else 'bob') for i in range(12)]
        whole = derive(events)[1]
        # unique_targets_recent is explicitly batch-local (#214 12/4, no cross-call state yet): it is EXCLUDED
        # from this invariant on purpose, not because the test is loose -- splitting a batch genuinely can
        # change its value. record_sequential/owner_is_other keep the full invariant via identity/sequence.
        def stable(features):
            return {k: v for k, v in features.items() if k != 'unique_targets_recent'}
        for cut in (1, 2, 5, 7, 12):
            identity, sequence = {}, []
            parts = derive(events[:cut], identity=identity, sequence=sequence)[1] + \
                derive(events[cut:], identity=identity, sequence=sequence)[1]
            self.assertEqual([stable(p['features']) for p in whole], [stable(p['features']) for p in parts], cut)

    def test_sequence_state_keeps_at_least_the_600_second_warmup(self):
        from ap_eye.screening.features import LOOKBACK_SECONDS, WARMUP_SECONDS
        self.assertEqual(600, WARMUP_SECONDS)
        identity, sequence = {}, []
        derive([login('l', 0, ALICE, 'alice'), read_user('a', 10, ALICE, 5, 'alice'), read_user('b', 260, ALICE, 6, 'alice')],
               identity=identity, sequence=sequence)
        self.assertEqual(2, len(sequence))
        # 6 was read 240 s before this request (inside the 300 s look-back) -> 7 is the next step
        late = derive([read_user('c', 500, ALICE, 7, 'alice')], identity=identity, sequence=list(sequence))[1][0]['features']
        self.assertEqual(1, late['record_sequential'])
        # nothing seen inside the look-back (the 600 s warmup keeps older numbers, the flag ignores them) -> unknown
        stale = derive([read_user('d', 800, ALICE, 7, 'alice')], identity=identity, sequence=list(sequence))[1][0]['features']
        self.assertEqual(-1, stale['record_sequential'])
        derive([read_user('e', 900, ALICE, 50, 'alice')], identity=identity, sequence=sequence)
        self.assertTrue(all(item['timestamp'] > at(900 - WARMUP_SECONDS) for item in sequence))
        self.assertLessEqual(LOOKBACK_SECONDS, WARMUP_SECONDS)

    def test_projection_and_rule_rows_come_from_one_derivation_and_reconcile_exactly(self):
        events = [login('l', 0, ALICE, 'alice'), read_user('a', 1, ALICE, 5, 'alice'), read_user('b', 1, ALICE, 6, 'bob'),
                  {**read_user('anon', 2, None, 6, 'bob')}, read_user('b2', 1, ALICE, 6, 'bob')]
        safe, projected, anonymous = derive(events)
        self.assertEqual(2, anonymous)  # the login (no token yet) and the tokenless read; both still counted
        self.assertEqual(len(safe), len(projected))
        for row, item in zip(safe, projected):
            self.assertEqual((row['timestamp'], row['api_id'], row['actor']), (item['timestamp'], item['api_id'], item['actor']))
            self.assertEqual((row['record_sequential'], row['owner_is_other']),
                             (item['features']['record_sequential'], item['features']['owner_is_other']))
        self.assertEqual(len(projected), len({p['request_key'] for p in projected}))  # identical bytes stay distinct
        rule_events = [{'timestamp': r['timestamp'], 'api_id': r['api_id'], 'actor': r['actor']} for r in safe]
        for api in {p['api_id'] for p in projected}:
            for actor in {p['actor'] for p in projected}:
                got, why = window_requests(projected, rule_events, api_id=api, actor=actor, start=at(0), seconds=300)
                self.assertIsNone(why)
        self.assertEqual((None, 'projection_mismatch'), window_requests(
            projected[:-1], rule_events, api_id=safe[-1]['api_id'], actor=safe[-1]['actor'], start=at(0), seconds=300))

    def test_gateway_evidence_and_full_body_logging_derive_the_same_ownership(self):
        """Evidence carries gateway pseudonyms of user/owner ids; they compare exactly like the raw ids."""
        def evidence(owner, user=None):
            return {'schema': 'ap-eye.request-evidence/1', 'request': {'query_params': 0}, 'response': {'objects': 1},
                    'owners': {'status': 'ok' if owner else 'no_owner', 'ids': [owner] if owner else []},
                    'login': {'token': ALICE, 'user': user} if user else None}
        pa, pb = 'hmac:0000000000000a11', 'hmac:0000000000000b0b'
        log_in = {**raw('l', time=at(0), method='POST', actor=None), 'path': '/api/login',
                  'response': {'bytes': 9, 'logged': 'derived'}, 'evidence': evidence(None, pa)}
        mine = {**read_user('a', 1, ALICE, 5, None), 'response': {'bytes': 9, 'logged': 'derived'}, 'evidence': evidence(pa)}
        theirs = {**read_user('b', 2, ALICE, 6, None), 'response': {'bytes': 9, 'logged': 'derived'}, 'evidence': evidence(pb)}
        _, projected, _ = derive([log_in, mine, theirs])
        self.assertEqual([0, 1], self.owners(projected))
        self.assertEqual([1, 1], [p['features']['response_object_count'] for p in projected])
        # without this process's ownership config for the route, evidence owners are not used at all
        from unittest.mock import patch
        from ap_eye.ops import operations
        from ap_eye.screening.ownership import Ownership
        projected = []
        with patch.object(operations, 'list_apis', return_value=[]):
            operations.normalize_events(None, [log_in, mine, theirs], ownership=Ownership({}), projected=projected)
        self.assertEqual([-1, -1], self.owners(projected))


class DegradedMetadataGatewayTests(unittest.TestCase):
    def test_old_metadata_js_events_are_held_not_scored_as_zero(self):
        """metadata.js never logs response bytes: such requests are unscorable under /2 (held), never zero-filled."""
        event = {**raw(query=None), 'query_present': False, 'response': {'bytes': None, 'logged': 'none'}}
        features = project([event])[0]['features']
        self.assertEqual(-1, features['response_bytes'])
        self.assertIsNone(request_row(features))


if __name__ == '__main__':
    unittest.main()
