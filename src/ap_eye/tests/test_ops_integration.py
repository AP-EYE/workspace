"""Ops integration uses reviewed modules and a separate PostgreSQL test database."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
import threading
import tempfile
from pathlib import Path
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ap_eye.inventory.store import connect
from ap_eye.ops import auth, operations, stage2_jobs
from ap_eye.ops.server import create_app
from ap_eye.analyzers.behavior_rules import evaluate_events
from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests import test_ops
from ap_eye.tests.sample_rules import fixed_rules as legacy_rules
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_configured_scan import configuration


SPEC = {"openapi": "3.0.0", "info": {"title": "test", "version": "1"},
        "paths": {"/api/records/{recordId}": {"get": {"responses": {"200": {"description": "ok"}}}}}}


QUIET_RULES = {'not_reached': {'enabled': True, 'alert': True, 'scope': {'type': 'time_window', 'seconds': 600},
                               'all': [{'metric': 'requests', 'op': 'gte', 'value': 1000}]}}


HIT_RULES = {'always_hit': {'enabled': True, 'alert': True, 'scope': {'type': 'time_window', 'seconds': 600},
                             'all': [{'metric': 'requests', 'op': 'gte', 'value': 1}]}}


def ml_state_name(ml):
    return 'hit' if ml['anomalous'] else 'clear'


def real_gateway_body(text):
    # Synthetic input is confined to the separate test database to exercise the operator contract.
    return {"text": text, "source_name": "integration-test-fixture", "confirmed_real": True}


def gateway_log():
    batch = event_batch()
    return '\n'.join(json.dumps({"time": event["timestamp"], "method": "GET",
        "path": f"/api/records/{event['record_id']}", "status": event["status"],
        "request": {"headers": {"authorization": "source-fingerprint"},
                    "body": {"content": "private-body-never-store"}}}) for event in batch["events"])


def wide_gateway_log():
    # #141 retention boundaries need many prior windows: 8 earlier 5-minute windows
    # (40 events) then the 20-request observed window at 00:40, mirroring the pre-#141 batch.
    base = datetime(2026, 10, 1, tzinfo=timezone.utc)
    lines = []
    for i in range(8):
        origin = base + timedelta(minutes=5 * i)
        for j in range(5):
            lines.append(json.dumps({"time": (origin + timedelta(seconds=j * 30)).isoformat(),
                "method": "GET", "path": f"/api/records/{j % 2}", "status": 200,
                "request": {"headers": {"authorization": "source-fingerprint"},
                            "body": {"content": "private-body-never-store"}}}))
    for j in range(20):
        lines.append(json.dumps({"time": (base + timedelta(minutes=40, seconds=j)).isoformat(),
            "method": "GET", "path": f"/api/records/{j}", "status": 404 if j % 4 == 0 else 200,
            "request": {"headers": {"authorization": "source-fingerprint"},
                        "body": {"content": "private-body-never-store"}}}))
    return '\n'.join(lines)


@unittest.skipUnless(database_up(), "separate PostgreSQL test database required")
class OpsIntegrationTests(unittest.TestCase):
    def test_rule_scope_replay_save_and_import_keep_independent_evidence(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        config['rules'] = {
            'single_denial': {'enabled': True, 'alert': True,
                              'scope': {'type': 'last_requests', 'count': 1},
                              'all': [{'metric': 'fixed_status_404_count', 'op': 'eq', 'value': 1}]},
            'long_count': {'enabled': True, 'alert': True,
                           'scope': {'type': 'time_window', 'seconds': 600},
                           'all': [{'metric': 'requests', 'op': 'gte', 'value': 20}]}}
        preview = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertTrue(preview.json()['result']['signals']['single_denial']['matched'])
        self.assertTrue(preview.json()['result']['signals']['long_count']['matched'])
        first_payload = next(row['payload'] for row in admin.get('/api/operations').json()['analyses']
                             if row['id'] == preview.json()['id'])
        self.assertEqual(len(first_payload['input_digest']), 64)
        self.assertEqual(admin.post('/api/analyzers/rules', json={
            'verification_id': preview.json()['verification_id']}).status_code, 200)
        self.assertEqual(admin.get('/api/operations').json()['rules']['rules'], config['rules'])
        imported = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(imported.status_code, 200, imported.text)
        rows = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                if row['payload'].get('origin') == 'import_window'
                and row['payload']['batch_id'] == imported.json()['id']]
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['result']['signals']['single_denial']['matched'])
        self.assertTrue(rows[0]['result']['signals']['long_count']['matched'])
        self.assertEqual(rows[0]['rule_info']['long_count']['scope'],
                         {'type': 'time_window', 'seconds': 600})

    def setUp(self):
        self._legacy_defaults = patch('ap_eye.ops.operations.load_rules', legacy_rules)
        self._legacy_defaults.start()
        self.addCleanup(self._legacy_defaults.stop)
        test_ops.OpsServerTests.setUp(self)
        self.addCleanup(self.app.state.clear_query_plans)
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login


    def prepare(self, log=None):
        client = self.login('root')
        self.assertEqual(client.post('/api/inputs/spec', json={"text": json.dumps(SPEC)}).status_code, 200)
        self.assertEqual(client.post('/api/inputs/gateway', json=real_gateway_body(log or gateway_log())).status_code, 200)
        data = client.get('/api/operations').json()
        batch = event_batch()
        payload = {"api_id": batch['api_id'], "observed_start": batch['observed_start'],
                   "actor": data['groups'][0]['actor'], "config": data['rules']}
        return client, payload

    def test_dashboard_counts_only_current_source_and_version_before_list_limit(self):
        client = self.login('view')
        user = {'username': 'fixture'}
        with connect(DSN) as conn:
            batch = operations.put(conn, 'traffic', user,
                                   {'confirmed_real': True, 'source_name': 'fixture', 'events': []})

            def window(key, **fields):
                payload = {'batch_id': batch, 'environment': 'observed', 'origin': 'auto_window',
                           'anchor_request_id': key, 'geo': {'unknown': 1}, **fields}
                operations.put(conn, 'analysis', user, payload, key)
                return {'analysis_id': key, 'environment': 'observed', 'attempt': 1,
                        'signature_version': stage2_jobs.SIGNATURE_VERSION,
                        'source_signature': stage2_jobs.source_signature(payload)}

            def decide(job, label='BOLA', **overrides):
                operations.put(conn, 'stage2_job', user, {
                    **job, 'state': 'completed', 'result': {'status': 'ok', 'analysis': {'decision': label}},
                    **overrides})

            old = window('old', geo={'countries': {'KR': 3}})
            stale = window('stale', geo={'countries': {'KR': 2}})
            other = window('other')
            before = operations.geo_flows(*operations.dashboard_analyses(conn))
            decide(old, signature_version=stage2_jobs.SIGNATURE_VERSION - 1)
            decide(stale, source_signature='outdated')
            decide(other, environment='test')
            self.assertEqual(operations.geo_flows(*operations.dashboard_analyses(conn)), before)
            decide(window('replay', origin='log_replay'))
            decide(window('invalid'), result={'status': 'error', 'analysis': {'decision': 'BOLA'}})
            decide(window('waiting'), state='running')
            decide(window('first', anchor_request_id='shared'))
            decide(window('second', anchor_request_id='shared'), '정상')
            decide(window('current'))
            retry = window('retry')
            decide(retry)
            decide(retry, '보류', attempt=2)
            decide(retry, '정상', attempt=3, source_signature='different-revision')
            analyses, jobs = operations.dashboard_analyses(conn)
            ids = [row['id'] for row in analyses]
            for key in ('old', 'stale', 'other'):
                self.assertEqual(ids.count(key), 1, key)
                self.assertIsNone(jobs[key])
            self.assertEqual(ids.count('retry'), 1)
            self.assertNotIn('replay', ids)
            # All of the above sort behind the newest 50 at the same timestamp.
            for i in range(51):
                window(f'z-{i}')

        data = client.get('/api/operations').json()
        geo = client.get('/api/traffic/geo').json()
        self.assertEqual(data['stage2_totals'], {'BOLA': 1, '정상': 1, '보류': 1, 'waiting': 1, 'failed': 1})
        self.assertEqual(data['stage2']['retry']['attempt'], 2)
        self.assertEqual(data['stage2']['second']['result']['analysis']['decision'], '정상')
        self.assertEqual(data['findings']['traffic_bola'], 1)
        self.assertEqual(data['findings']['automatic'], 59)
        self.assertEqual(geo['findings'], data['findings'])
        self.assertEqual(geo['windows'], 59)
        self.assertEqual(geo['unknown_requests'], 57)
        flow, = geo['flows']
        self.assertEqual((flow['country'], flow['requests'], flow['windows'], flow['bola']), ('KR', 5, 2, 0))
        self.assertEqual(geo['findings']['unknown_traffic_bola'], 1)

    def assert_stage2_registration_failure(self, client, analysis_id, reason):
        response = client.get(f'/api/results/{analysis_id}/stage2')
        self.assertEqual(response.status_code, 200, response.text)
        current = response.json()['current']
        self.assertEqual((current['state'], current['reason'], current['model_calls']),
                         ('failed', reason, 0))
        self.assertIsNone(current['result'])
        self.assertEqual(response.json()['history'], [current])

    def test_replay_keeps_first_stage_when_stage2_input_is_too_large(self):
        admin, payload = self.prepare()
        metrics = {f'fixture_metric_{index}': 20 for index in range(16)}
        signals = {f'fixture_rule_{index}': {'matched': True, 'observed': metrics, 'limits': metrics}
                   for index in range(64)}

        def oversized_result(*args, **kwargs):
            observed, decision, consumed = evaluate_events(*args, **kwargs)
            return observed, {**decision, 'signals': signals}, consumed

        with patch('ap_eye.ops.operations.evaluate_events', side_effect=oversized_result):
            response = admin.post('/api/analyzers/replay', json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        replay = response.json()
        row = next(row for row in admin.get('/api/operations').json()['analyses'] if row['id'] == replay['id'])
        self.assertEqual(row['payload']['result'], replay['result'])
        self.assertEqual(row['payload']['result']['signals'], signals)
        self.assert_stage2_registration_failure(admin, replay['id'], 'stage2_input_too_large')

    def saved_analysis(self, admin, analysis_id=None, batch_id=None):
        return next(row['payload'] for row in admin.get('/api/operations').json()['analyses']
                    if row['id'] == analysis_id or (batch_id and row['payload'].get('batch_id') == batch_id))

    @patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})  # request-specific: the default mode is window
    def test_replay_and_live_import_route_rule_or_ml_into_the_durable_queue(self):
        from ap_eye.tests.test_first_stage_routing import ML_CLEAR, ML_HIT
        admin, payload = self.prepare()
        quiet = deepcopy(payload['config'])
        quiet['rules'] = deepcopy(QUIET_RULES)
        for label, ml, expected, job_state in (('ml hit', ML_HIT, 'suspect', 'pending'),
                                               ('ml clear', ML_CLEAR, 'no_signal', 'skipped')):
            with self.subTest(label), patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ml) as producer:
                replay = admin.post('/api/analyzers/replay', json={**payload, 'config': quiet})
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertEqual(producer.call_count, 1)  # a valid rule clear is the only case that runs ML
                saved = self.saved_analysis(admin, replay.json()['id'])
                self.assertEqual((saved['ml_result'], saved['rule_result']), (ml, saved['result']))
                self.assertEqual((saved['result']['status'], saved['result']['alert']), ('ok', False))
                self.assertIs(saved['window_verified'], False)  # a replay has no verified complete-window watermark
                self.assertEqual((saved['routing']['state'], saved['routing']['ml_state']), (expected, ml_state_name(ml)))
                self.assertIs(saved['routing']['window_verified'], False)
                current = admin.get(f"/api/results/{replay.json()['id']}/stage2").json()['current']
                self.assertEqual((current['state'], current['first_stage_state']),
                                 (job_state, 'suspect' if expected == 'suspect' else 'normal'))
                if expected != 'suspect':
                    self.assertEqual(current['model_calls'], 0)
        # The live import's rule branch is clear under the saved quiet rules, so ML runs once and its hit routes.
        self.assertEqual(admin.post('/api/analyzers/rules', json={'verification_id': replay.json()['verification_id']}).status_code, 200)
        with patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ML_HIT) as producer:
            imported = admin.post('/api/inputs/gateway', json={**real_gateway_body(gateway_log()), 'source_name': 'seq-ml-hit'})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(producer.call_count, 1)
        saved = self.saved_analysis(admin, batch_id=imported.json()['id'])
        self.assertEqual((saved['routing']['state'], saved['routing']['ml_state'], saved['ml_result']), ('suspect', 'hit', ML_HIT))

    @patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})  # request-specific: the default mode is window
    def test_rule_hit_replay_and_import_go_pending_without_running_ml_and_unusable_ml_after_clear_holds(self):
        from ap_eye.tests.test_first_stage_routing import ML_CLEAR
        not_run = {'status': 'not_run', 'reason': 'rule_hit'}
        admin, payload = self.prepare()
        hit = deepcopy(payload['config'])
        hit['rules'] = deepcopy(HIT_RULES)
        with patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ML_CLEAR) as producer:
            replay = admin.post('/api/analyzers/replay', json={**payload, 'config': hit})
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(producer.call_count, 0)
        saved = self.saved_analysis(admin, replay.json()['id'])
        self.assertIs(saved['rule_result']['alert'], True)
        self.assertEqual(saved['ml_result'], not_run)
        self.assertEqual((saved['routing']['state'], saved['routing']['reason'], saved['routing']['ml_state']),
                         ('suspect', 'rule_hit', 'not_run'))
        current = admin.get(f"/api/results/{replay.json()['id']}/stage2").json()['current']
        self.assertEqual((current['state'], current['first_stage_state'], current['model_calls']), ('pending', 'suspect', 0))
        # same for a live import under the saved hit rules (read back through the stored analysis)
        self.assertEqual(admin.post('/api/analyzers/rules', json={'verification_id': replay.json()['verification_id']}).status_code, 200)
        with patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ML_CLEAR) as producer:
            imported = admin.post('/api/inputs/gateway', json={**real_gateway_body(gateway_log()), 'source_name': 'seq-rule-hit'})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(producer.call_count, 0)
        saved = self.saved_analysis(admin, batch_id=imported.json()['id'])
        self.assertEqual((saved['ml_result'], saved['routing']['state'], saved['routing']['reason']), (not_run, 'suspect', 'rule_hit'))
        key = next(row['id'] for row in admin.get('/api/operations').json()['analyses']
                   if row['payload'].get('batch_id') == imported.json()['id'])
        current = admin.get(f'/api/results/{key}/stage2').json()['current']
        self.assertEqual((current['state'], current['first_stage_state'], current['model_calls']), ('pending', 'suspect', 0))
        # a clear rule followed by a missing / failed ML is held, not cleared and not sent to the model
        quiet = deepcopy(payload['config'])
        quiet['rules'] = deepcopy(QUIET_RULES)
        for ml in ({'status': 'error', 'error': 'boom'}, None):
            with self.subTest(ml=ml), patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ml) as producer:
                replay = admin.post('/api/analyzers/replay', json={**payload, 'config': quiet})
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertEqual(producer.call_count, 1)
                saved = self.saved_analysis(admin, replay.json()['id'])
                self.assertEqual((saved['routing']['state'], saved['routing']['reason']), ('insufficient', 'ml_unusable'))
                current = admin.get(f"/api/results/{replay.json()['id']}/stage2").json()['current']
                self.assertEqual((current['state'], current['first_stage_state'], current['model_calls']), ('held', 'insufficient', 0))

    @patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})  # request-specific: the default mode is window
    def test_real_producers_generate_a_both_clear_no_signal_route_without_any_model_call(self):
        # No injected route or ML result: train an isolated per-request fixture, upload and activate it through
        # the real API, then exercise the real rule engine, request projection, scorer, storage and queue.
        # This tests routing reachability, not detection quality or a calibrated threshold.
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        from ap_eye.tests.test_ml_request_unit import synthetic_training
        from ap_eye.tests.test_ops_ml_models import BASE as MODELS, upload_body
        lines = [json.loads(line) for line in gateway_log().splitlines()]
        for line in lines:  # a real producer log: /2 needs response+request bytes, status, duration and the query field
            line['duration_ms'] = 8.0
            line['query'] = ''
            line['request']['body']['bytes'] = 10
            line.setdefault('response', {}).setdefault('body', {})['bytes'] = 120  # a missing response size is HELD under /2
        rich_log = '\n'.join(json.dumps(line) for line in lines)
        bundle_dir = tempfile.TemporaryDirectory()
        self.addCleanup(bundle_dir.cleanup)
        bundle_path = Path(bundle_dir.name) / 'request.skops'
        train_request_bundle(detector_name='iforest', api_id=event_batch()['api_id'], requests=synthetic_training(event_batch()['api_id']),
                             params={'contamination': 0.1, 'random_state': 0, 'n_estimators': 10},
                             output_path=bundle_path)
        admin, payload = self.prepare(rich_log)
        model = admin.post(MODELS, json=upload_body(name='both-clear', data=bundle_path.read_bytes())).json()['model']
        revision = admin.get(MODELS).json()['active_revision']
        self.assertEqual(admin.post(f"{MODELS}/{model['id']}/activate",
                                    json={'active_revision': revision}).status_code, 200)
        quiet = deepcopy(payload['config'])
        quiet['rules'] = deepcopy(QUIET_RULES)
        replay = admin.post('/api/analyzers/replay', json={**payload, 'config': quiet})
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(admin.post('/api/analyzers/rules', json={'verification_id': replay.json()['verification_id']}).status_code, 200)
        imported = admin.post('/api/inputs/gateway', json={**real_gateway_body(rich_log),
                                                            'source_name': 'routing-both-clear-fixture'})
        self.assertEqual(imported.status_code, 200, imported.text)
        for label, saved, key in (('replay', self.saved_analysis(admin, replay.json()['id']), replay.json()['id']),
                                  ('live import', self.saved_analysis(admin, batch_id=imported.json()['id']), None)):
            with self.subTest(label):
                self.assertEqual((saved['rule_result']['status'], saved['rule_result']['alert']), ('ok', False))
                self.assertEqual((saved['ml_result']['status'], saved['ml_result'].get('anomalous')), ('ok', False),
                                 saved['ml_result'])
                self.assertEqual((saved['routing']['state'], saved['routing']['reason']), ('no_signal', 'both_clear'))
                self.assertIs(saved['window_verified'], False)
                self.assertIs(saved['routing']['window_verified'], False)
                key = key or next(row['id'] for row in admin.get('/api/operations').json()['analyses']
                                  if row['payload'].get('batch_id') == imported.json()['id'])
                stage2_response = admin.get(f'/api/results/{key}/stage2').json()
                current = stage2_response['current']
                self.assertIsNotNone(current, (label, key, stage2_response))
                self.assertEqual((current['state'], current['reason'], current['model_calls']), ('skipped', 'first_stage_normal', 0))

    def test_live_import_keeps_first_stage_when_stage2_rejects_its_status(self):
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)

        def invalid_result(*args, **kwargs):
            observed, decision, consumed = evaluate_events(*args, **kwargs)
            return observed, {**decision, 'status': 'invalid'}, consumed

        with patch('ap_eye.ops.live_analysis.evaluate_events', side_effect=invalid_result):
            response = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(response.status_code, 200, response.text)
        imported = response.json()
        self.assertEqual(imported['evaluations'], 1)
        row = next(row for row in admin.get('/api/operations').json()['analyses']
                   if row['payload']['batch_id'] == imported['id'])
        result = row['payload']['result']
        self.assertEqual((result['status'], result['observed']['requests']), ('invalid', 20))
        self.assert_stage2_registration_failure(admin, row['id'], 'invalid_first_stage_result')

    def test_live_import_with_semif_selector_registers_stage2(self):
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        with patch.dict(os.environ, {'AP_EYE_FIRST_STAGE': 'semif'}):
            response = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(response.status_code, 200, response.text)
        row = next(row for row in admin.get('/api/operations').json()['analyses']
                   if row['payload']['batch_id'] == response.json()['id'])
        self.assertEqual(row['payload']['first_stage_selector'], 'semif')
        # One imported window has no earlier baseline: insufficient, never normal, and sent to stage2.
        self.assertEqual((row['payload']['result']['status'], row['payload']['result']['alert']),
                         ('insufficient_baseline', None))
        stage2 = admin.get(f"/api/results/{row['id']}/stage2").json()['current']
        self.assertNotEqual(stage2['state'], 'skipped')
        self.assert_no_private_body(stage2)

    def test_import_keeps_request_origin_for_screening_only(self):
        """#234: IP·UA fingerprints reach the stored events (hashed again) without breaking the rule contract."""
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        client = {"ip": "hmac:gateway-ip-print", "ip_kind": "private", "ua": "hmac:gateway-ua-print", "ua_kind": "tool"}
        lines = [json.dumps({**json.loads(line), "client": client}) for line in gateway_log().splitlines()]
        for selector in ('rules', 'semif'):
            with patch.dict(os.environ, {'AP_EYE_FIRST_STAGE': selector}):
                response = admin.post('/api/inputs/gateway', json=real_gateway_body('\n'.join(lines)))
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['evaluations'], 1)
            row = next(row for row in admin.get('/api/operations').json()['analyses']
                       if row['payload']['batch_id'] == response.json()['id'])
            self.assertEqual(row['payload']['first_stage_selector'], selector)
            self.assertNotEqual(row['payload']['result']['status'], 'invalid')
        with connect(DSN) as conn:
            traffic = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
            stored = json.dumps([row['payload'] for row in conn.execute('SELECT payload FROM ops_records')])
        event = traffic['events'][0]
        self.assertEqual((event['ip_kind'], event['ua_kind']), ('private', 'tool'))
        self.assertEqual(len(event['ip']), 24)  # hashed again like the actor
        for raw in ('gateway-ip-print', 'gateway-ua-print'):
            self.assertNotIn(raw, stored)

    def assert_no_private_body(self, stage2):
        with connect(DSN) as conn:
            stored = json.dumps([row['payload'] for row in conn.execute('SELECT payload FROM ops_records')])
        for text in (stored, json.dumps(stage2)):
            self.assertNotIn('private-body-never-store', text)
            self.assertNotIn('source-fingerprint', text)

    @unittest.skipUnless(os.environ.get('AP_EYE_SEMIF_GGUF'), 'real SemIf model not configured')
    def test_live_import_runs_real_semif_and_registers_suspect_for_stage2(self):
        # 13 usual windows (the first is partly before capture start, so 12 count) then a burst.
        base = datetime(2026, 10, 1, tzinfo=timezone.utc)
        lines = []
        for index in range(14):
            burst = index == 13
            for request in range(40 if burst else 3):
                lines.append(json.dumps({
                    "time": (base + timedelta(minutes=5 * index, seconds=5 + request * 7)).isoformat(),
                    "method": "GET", "path": f"/api/records/{1000 + request if burst else 7}", "status": 200,
                    "request": {"headers": {"authorization": "source-fingerprint"},
                                "body": {"content": "private-body-never-store"}}}))
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        with patch.dict(os.environ, {'AP_EYE_FIRST_STAGE': 'semif'}):
            response = admin.post('/api/inputs/gateway', json=real_gateway_body('\n'.join(lines)))
        self.assertEqual(response.status_code, 200, response.text)
        row = next(row for row in admin.get('/api/operations').json()['analyses']
                   if row['payload']['batch_id'] == response.json()['id'])
        result = row['payload']['result']
        self.assertIn("detail", result, result)
        model = result['detail']['model_result']
        self.assertEqual((result['status'], result['decision'], result['alert']), ('ok', 'suspect', True))
        self.assertEqual(model['status'], 'ok')  # the real local SemIf model answered, not only the guard
        self.assertEqual(model['detail']['model']['gguf']['file'], 'Qwen3-4B-Q4_K_M.gguf')
        stage2 = admin.get(f"/api/results/{row['id']}/stage2").json()['current']
        self.assertEqual(stage2['first_stage_state'], 'suspect')
        self.assertNotEqual(stage2['state'], 'skipped')
        self.assert_no_private_body(stage2)

    def test_no_rule_config_records_five_minute_variables_without_alert_or_baseline(self):
        # Explicit validated no-rule fixture (independent of the shipped default rules).
        no_rules = validate_rules({
            'version': 1, 'window_seconds': 300,
            'event_variables': {
                'recent_requests': {'aggregate': 'count'},
                'recent_errors': {'aggregate': 'count_if', 'field': 'status',
                                  'compare': 'gte', 'value': 400}},
            'derived_metrics': {}, 'rules': {}})
        with patch('ap_eye.ops.operations.load_rules', lambda *a, **k: deepcopy(no_rules)):
            admin = self.login('root')
            overview = admin.get('/api/operations').json()
            self.assertEqual(overview['rules_revision'], None)
            self.assertEqual(overview['rules']['rules'], {})
            self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            imported = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
            self.assertEqual(imported.status_code, 200, imported.text)
            rows = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                    if row['payload'].get('batch_id') == imported.json()['id']]
        self.assertEqual(len(rows), 1)
        result = rows[0]['result']
        self.assertEqual((result['status'], result['alert'], result['signals']), ('disabled', None, {}))
        self.assertEqual(result['observed_variables'], {
            'recent_requests': {'value': 20, 'window_seconds': 300},
            'recent_errors': {'value': 5, 'window_seconds': 300}})

    def _import_shipped_default(self, status, count):
        base = datetime(2026, 10, 1, tzinfo=timezone.utc)
        text = '\n'.join(json.dumps({
            "time": (base + timedelta(seconds=i)).isoformat(), "method": "GET",
            "path": f"/api/records/{i}", "status": status,
            "request": {"headers": {"authorization": "source-fingerprint"},
                        "body": {"content": "private-body-never-store"}}}) for i in range(count))
        with patch('ap_eye.ops.operations.load_rules', load_rules):  # genuine shipped rules.json
            admin = self.login('root')
            self.assertIn('denied_multi_object_403', admin.get('/api/operations').json()['rules']['rules'])
            self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            imported = admin.post('/api/inputs/gateway', json=real_gateway_body(text))
            self.assertEqual(imported.status_code, 200, imported.text)
            rows = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                    if row['payload'].get('batch_id') == imported.json()['id']]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_shipped_default_alerts_on_multi_object_403_import(self):
        result = self._import_shipped_default(403, 6)['result']
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertTrue(result['signals']['denied_multi_object_403']['matched'])

    def test_shipped_default_ignores_normal_200_bulk_import(self):
        saved = self._import_shipped_default(200, 30)
        result = saved['result']
        # #239: the detector's own clear status is preserved as-is (no faked insufficient_data);
        # the import's lack of a complete-window watermark is recorded separately via
        # window_verified/routing, not by rewriting the rule-level result.
        self.assertEqual((result['status'], result['alert']), ('ok', False))
        self.assertIsNone(result.get('decision'))  # absent or None: no decision made
        denied = result['signals']['denied_multi_object_403']
        self.assertIs(denied['matched'], False)
        self.assertEqual(denied['observed'], {'denied_distinct_objects': 0})
        self.assertEqual(result['observed_variables'], {
            name: {'value': value, 'window_seconds': 300} for name, value in
            (('recent_errors', 0), ('recent_requests', 30), ('denied_distinct_objects', 0))})
        self.assertIs(saved['window_verified'], False)  # never claimed complete
        self.assertEqual((saved['routing']['rule_state'], saved['routing']['window_verified']), ('clear', False))

    def test_import_applies_named_window_threshold_without_saved_baseline(self):
        admin, replay = self.prepare()
        overview = admin.get('/api/operations').json()
        config = deepcopy(overview['rules'])
        config['event_variables']['recent_reads'] = {'aggregate': 'count'}
        config['rules'] = {'recent_burst': {'enabled': True, 'alert': True,
                           'description': '최근 요청 수',
                           'all': [{'metric': 'recent_reads', 'op': 'gte', 'value': 20}]}}
        saved = admin.post('/api/analyzers/rules/apply', json={
            'config': config, 'rules_revision': overview['rules_revision']})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(admin.get('/api/operations').json()['rules']['event_variables']['recent_reads'], {'aggregate': 'count'})
        imported = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(imported.status_code, 200, imported.text)
        rows = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                if row['payload'].get('origin') == 'import_window'
                and row['payload']['batch_id'] == imported.json()['id']]
        self.assertEqual(len(rows), 1)
        result = rows[0]['result']
        self.assertEqual((result['status'], result['alert']), ('ok', True))
        self.assertTrue(result['signals']['recent_burst']['matched'])
        self.assertGreaterEqual(result['signals']['recent_burst']['observed']['recent_reads'], 20)

    def test_replay_retains_rule_names_for_historical_evidence(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        config['rules']['burst']['description'] = '요청 급증 감시'
        replay = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(replay.status_code, 200, replay.text)
        record = next(row for row in admin.get('/api/operations').json()['analyses']
                      if row['id'] == replay.json()['id'])
        info = record['payload']['rule_info']['burst']
        self.assertEqual({key: info[key] for key in ('name', 'enabled', 'alert')},
                         {'name': '요청 급증 감시', 'enabled': True, 'alert': False})
        self.assertEqual(info['all'], config['rules']['burst']['all'])
        self.assertNotIn('config', record['payload']['rule_info'])

    def test_direct_rule_apply_without_traffic_requires_admin_validation_and_current_revision(self):
        admin = self.login('root')
        original = admin.get('/api/operations').json()
        changed = deepcopy(original['rules'])
        changed['rules']['burst']['description'] = '로그 없이 직접 적용한 규칙'
        body = {'config': changed, 'rules_revision': original['rules_revision']}
        route = '/api/analyzers/rules/apply'
        self.assertEqual(self.client().post(route, json=body).status_code, 401)
        self.assertEqual(self.login('ana').post(route, json=body).status_code, 403)
        self.assertEqual(admin.post(route, json={'config': changed}).status_code, 422)
        invalid = deepcopy(changed)
        invalid['rules']['burst']['all'][0]['op'] = 'invalid-operator'
        self.assertEqual(admin.post(route, json={**body, 'config': invalid}).status_code, 400)
        self.assertIsNone(admin.get('/api/operations').json()['rules_revision'])

        applied = admin.post(route, json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        revision = applied.json()['id']
        current = admin.get('/api/operations').json()
        self.assertEqual(current['rules_revision'], revision)
        self.assertEqual(current['rules']['rules']['burst']['description'], '로그 없이 직접 적용한 규칙')
        self.assertEqual(len(current['rule_history']), 1)
        self.assertEqual(current['analyses'], [])
        self.assertIsNone(current['input']['traffic'])
        self.assertEqual(admin.post(route, json=body).status_code, 409)
        self.assertEqual(len(admin.get('/api/operations').json()['rule_history']), 1)

    def test_overview_rule_config_and_revision_share_one_record_during_concurrent_save(self):
        from ap_eye.ops import operations
        admin = self.login('root')
        old_config = admin.get('/api/operations').json()['rules']
        new_config = deepcopy(old_config)
        new_config['rules']['burst']['description'] = '다른 관리자가 적용한 규칙'
        old = {'id': 'old-rule', 'payload': {'config': old_config}, 'username': 'root', 'at': '2026-11-03T00:00:00Z'}
        new = {'id': 'new-rule', 'payload': {'config': new_config}, 'username': 'root', 'at': '2026-11-03T00:01:00Z'}
        original_records = operations.records
        reads = []

        def concurrent_write(conn, kind):
            if kind != 'rules':
                return original_records(conn, kind)
            reads.append(kind)
            return [old] if len(reads) == 1 else [new, old]

        with patch.object(operations, 'records', side_effect=concurrent_write):
            overview = admin.get('/api/operations')
        self.assertEqual(overview.status_code, 200, overview.text)
        self.assertEqual(overview.json()['rules_revision'], 'old-rule')
        self.assertEqual(overview.json()['rules'], old_config)
        self.assertEqual(len(reads), 1)

    def test_import_uses_the_same_rule_record_for_config_and_revision(self):
        from ap_eye.ops import operations
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        config = admin.get('/api/operations').json()['rules']
        record = {'id': 'pinned-revision', 'payload': {'config': config}}
        original_latest = operations.latest
        reads = []

        def pinned(conn, kind):
            if kind == 'rules':
                reads.append(kind)
                return record
            return original_latest(conn, kind)

        with patch.object(operations, 'latest', side_effect=pinned):
            imported = admin.post('/api/inputs/gateway', json=real_gateway_body(gateway_log()))
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(reads, ['rules'])
        analysis = admin.get('/api/operations').json()['analyses'][0]['payload']
        self.assertEqual(analysis['rules_revision'], 'pinned-revision')

    def test_input_to_inventory_rules_result_state_and_persistence(self):
        client, payload = self.prepare()
        overview = client.get('/api/operations').json()
        self.assertEqual(len(overview['groups']), 1)
        self.assertEqual(overview['groups'][0]['requests'], 20)
        self.assertNotIn('source-fingerprint', json.dumps(overview))
        inventory = client.get('/api/inventory').json()
        self.assertEqual(inventory['apis'][1 if inventory['apis'][0]['api_id']=='POST /b' else 0]['status'], 'both')
        result = client.post('/api/analyzers/replay', json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        result = result.json()
        self.assertTrue(result['result']['alert'])
        with connect(DSN) as conn:
            saved_replay = conn.execute('SELECT payload FROM ops_records WHERE id=%s',
                                        (result['id'],)).fetchone()['payload']
        self.assertEqual(saved_replay['origin'], 'manual_replay')
        self.assertEqual(saved_replay['result'], result['result'])
        self.assertEqual(client.post('/api/analyzers/rules', json={'verification_id': result['verification_id']}).status_code, 200)
        self.assertEqual(client.post('/api/results/'+result['id']+'/state', json={'state':'reviewing'}).status_code, 200)
        # Reloading the application still reads persisted results/settings, not process-local state.
        from fastapi.testclient import TestClient
        fresh = TestClient(create_app(DSN), base_url='http://127.0.0.1'); fresh.cookies.update(client.cookies)
        data = fresh.get('/api/operations').json()
        self.assertEqual(data['analyses'][0]['payload']['state'], 'reviewing')
        self.assertEqual(len(data['rule_history']), 1)
        with connect(DSN) as conn:
            stored = json.dumps([row['payload'] for row in conn.execute('SELECT payload FROM ops_records')])
        self.assertNotIn('private-body-never-store', stored)
        self.assertNotIn('source-fingerprint', stored)

    def test_llm_explanation_is_saved_per_analysis_and_never_a_verdict(self):
        from ap_eye.model import ModelUnavailable, analyze_anomaly
        from ap_eye.tests.test_model_connector import CONFIG, FakeBackend

        class Down:
            name = 'fake:down'

            def generate(self, system, user):
                raise ModelUnavailable('down', code='model_unreachable')

        client, payload = self.prepare()
        analysis = client.post('/api/analyzers/replay', json=payload).json()
        route = '/api/results/' + analysis['id'] + '/explain'
        self.assertEqual(self.client().post(route, json={}).status_code, 401)
        self.assertEqual(self.login('view').post(route, json={}).status_code, 403)
        self.assertEqual(self.login('ana').post('/api/results/nothing/explain', json={}).status_code, 404)

        def ask(backend):
            return patch('ap_eye.ops.operations.analyze_anomaly',
                         side_effect=lambda anomaly, **kw: analyze_anomaly(anomaly, backend=backend, config=CONFIG, **kw))
        with ask(FakeBackend()):
            ok = self.login('ana').post(route, json={})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual((ok.json()['status'], ok.json()['analysis_id']), ('ok', analysis['id']))
        self.assertNotIn('verdict', ok.json())
        shown = client.get('/api/operations').json()
        self.assertEqual(shown['explanations'][analysis['id']]['status'], 'ok')
        # 모델이 꺼져 있어도 요청은 성공하고, 이전 설명을 분석 불가 상태로 덮어쓴다
        with ask(Down()):
            down = client.post(route, json={})
        self.assertEqual(down.status_code, 200, down.text)
        self.assertEqual((down.json()['status'], down.json()['error_code'], down.json()['explanation']),
                         ('unavailable', 'model_unreachable', None))
        shown = client.get('/api/operations').json()
        self.assertEqual(shown['explanations'][analysis['id']]['status'], 'unavailable')
        with connect(DSN) as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='explanation'").fetchone()['n'], 1)
            actions = [row['action'] for row in conn.execute("SELECT action FROM audit_log WHERE action='analysis.explain'")]
        self.assertEqual(len(actions), 2)

    def test_rule_editor_adds_a_rule_and_rejects_stale_preview(self):
        admin, payload = self.prepare()
        first_config = deepcopy(payload['config'])
        first_config['rules']['extra_burst'] = deepcopy(first_config['rules']['burst'])
        first_config['rules']['extra_burst']['description'] = '별도 급증 규칙'
        first = admin.post('/api/analyzers/replay', json={**payload, 'config': first_config})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()['result']['status'], 'ok')
        self.assertIsNone(first.json()['rules_revision'])
        second_config = deepcopy(first_config)
        second_config['rules']['extra_burst']['alert'] = True
        second = admin.post('/api/analyzers/replay', json={**payload, 'config': second_config})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(admin.post('/api/analyzers/rules', json={
            'verification_id': first.json()['verification_id']}).status_code, 200)
        stale = admin.post('/api/analyzers/rules', json={
            'verification_id': second.json()['verification_id']})
        self.assertEqual(stale.status_code, 409, stale.text)
        saved = admin.get('/api/operations').json()
        self.assertIn('extra_burst', saved['rules']['rules'])
        self.assertEqual(saved['rules']['rules']['extra_burst']['description'], '별도 급증 규칙')
        self.assertFalse(saved['rules']['rules']['extra_burst']['alert'])
        self.assertEqual(len(saved['rule_history']), 1)
        self.assertEqual(saved['rules_revision'], saved['rule_history'][0]['id'])
        changed = deepcopy(first_config)
        changed['rules']['extra_burst']['alert'] = True
        latest = admin.post('/api/analyzers/replay', json={**payload, 'config': changed}).json()
        self.assertEqual(latest['rules_revision'], saved['rules_revision'])
        displayed = admin.get('/api/operations').json()['analyses'][0]['payload']
        self.assertEqual(displayed['rules_revision'], saved['rules_revision'])
        self.assertEqual(admin.post('/api/analyzers/rules', json={
            'verification_id': latest['verification_id']}).status_code, 200)
        self.assertTrue(admin.get('/api/operations').json()['rules']['rules']['extra_burst']['alert'])
        stale_page = admin.post('/api/analyzers/replay', json={
            **payload, 'rules_revision': saved['rules_revision']})
        self.assertEqual(stale_page.status_code, 409, stale_page.text)

    def test_replay_keeps_starting_revision_when_another_admin_saves_during_evaluation(self):
        admin, payload = self.prepare()
        other = self.login('root')
        winning = deepcopy(payload['config'])
        winning['rules']['burst']['description'] = '다른 관리자가 먼저 저장한 규칙'
        ready = other.post('/api/analyzers/replay', json={**payload, 'config': winning})
        self.assertEqual(ready.status_code, 200, ready.text)

        from ap_eye.analyzers.behavior_rules import evaluate_events as actual_evaluate_events

        def concurrent_save(*args, **kwargs):
            saved = other.post('/api/analyzers/rules', json={
                'verification_id': ready.json()['verification_id']})
            self.assertEqual(saved.status_code, 200, saved.text)
            return actual_evaluate_events(*args, **kwargs)

        with patch('ap_eye.ops.operations.evaluate_events', side_effect=concurrent_save):
            late = admin.post('/api/analyzers/replay', json={**payload, 'rules_revision': None})
        self.assertEqual(late.status_code, 200, late.text)
        self.assertIsNone(late.json()['rules_revision'])
        rejected = admin.post('/api/analyzers/rules', json={
            'verification_id': late.json()['verification_id']})
        self.assertEqual(rejected.status_code, 409, rejected.text)
        overview = admin.get('/api/operations').json()
        self.assertEqual(overview['rules']['rules']['burst']['description'], '다른 관리자가 먼저 저장한 규칙')
        self.assertEqual(len(overview['rule_history']), 1)

    def test_new_rule_and_deleted_rule_survive_replay_save_and_readback(self):
        admin, payload = self.prepare()
        changed = deepcopy(payload['config'])
        del changed['rules']['burst']
        changed['rules']['fresh_watch'] = {
            'description': '처음부터 만든 요청 감시', 'enabled': False, 'alert': False,
            'all': [{'metric': 'requests', 'op': 'gt', 'value': 5}]}
        preview = admin.post('/api/analyzers/replay', json={**payload, 'config': changed})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['result']['status'], 'ok')
        saved = admin.post('/api/analyzers/rules', json={
            'verification_id': preview.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        active = admin.get('/api/operations').json()['rules']['rules']
        self.assertNotIn('burst', active)
        self.assertEqual(active['fresh_watch'], changed['rules']['fresh_watch'])

    def test_named_formula_over_fixed_metric_survives_replay_save_and_readback(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        config['derived_metrics']['not_found_rate'] = {
            'op': 'div', 'args': [{'metric': 'fixed_status_404_count'}, {'metric': 'requests'}]}
        config['rules']['many_objects']['all'] = [
            {'metric': 'not_found_rate', 'op': 'gt', 'value': 0}]
        preview = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['result']['status'], 'ok')
        saved = admin.post('/api/analyzers/rules', json={
            'verification_id': preview.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        current = admin.get('/api/operations').json()['rules']
        self.assertEqual(current['derived_metrics']['not_found_rate'], config['derived_metrics']['not_found_rate'])
        self.assertEqual(current['event_variables'], config['event_variables'])

    def test_or_conditions_replay_and_save_with_revision(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        rule = config['rules']['burst']
        rule.pop('all')
        rule['when'] = {'op': 'or', 'args': [
            {'op': 'gte', 'args': [{'metric': 'requests'}, {'const': 1}]},
            {'op': 'lt', 'args': [{'metric': 'requests'}, {'const': 0}]}]}
        matched = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(matched.status_code, 200, matched.text)
        self.assertEqual(matched.json()['result']['status'], 'ok')
        self.assertTrue(matched.json()['result']['signals']['burst']['matched'])
        second = deepcopy(config)
        second['rules']['burst']['when']['args'][0]['args'][1]['const'] = 1000
        second['rules']['burst']['when']['args'][1]['op'] = 'gte'
        second['rules']['burst']['when']['args'][1]['args'][1]['const'] = 1
        matched_second = admin.post('/api/analyzers/replay', json={**payload, 'config': second})
        self.assertEqual(matched_second.status_code, 200, matched_second.text)
        self.assertTrue(matched_second.json()['result']['signals']['burst']['matched'])
        second['rules']['burst']['when']['args'][1]['op'] = 'lt'
        second['rules']['burst']['when']['args'][1]['args'][1]['const'] = 0
        missed = admin.post('/api/analyzers/replay', json={**payload, 'config': second})
        self.assertEqual(missed.status_code, 200, missed.text)
        self.assertFalse(missed.json()['result']['signals']['burst']['matched'])
        saved = admin.post('/api/analyzers/rules', json={
            'verification_id': matched.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        active = admin.get('/api/operations').json()
        self.assertEqual(active['rules']['rules']['burst'], rule)
        self.assertEqual(active['rules_revision'], saved.json()['id'])

    def test_nested_and_or_rule_replay_and_revision_save(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        rule = config['rules']['burst']
        rule.pop('all')
        rule['when'] = {'op': 'and', 'args': [
            {'op': 'or', 'args': [
                {'op': 'gte', 'args': [{'metric': 'requests'}, {'const': 1}]},
                {'op': 'lt', 'args': [{'metric': 'requests'}, {'const': 0}]}]},
            {'op': 'lt', 'args': [{'metric': 'requests'}, {'const': 1000}]}]}
        matched = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(matched.status_code, 200, matched.text)
        self.assertEqual(matched.json()['result']['status'], 'ok')
        self.assertTrue(matched.json()['result']['signals']['burst']['matched'])
        unmatched_config = deepcopy(config)
        unmatched_config['rules']['burst']['when']['args'][1]['args'][1]['const'] = 0
        unmatched = admin.post('/api/analyzers/replay', json={**payload, 'config': unmatched_config})
        self.assertEqual(unmatched.status_code, 200, unmatched.text)
        self.assertFalse(unmatched.json()['result']['signals']['burst']['matched'])
        saved = admin.post('/api/analyzers/rules', json={'verification_id': matched.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(admin.get('/api/operations').json()['rules']['rules']['burst'], rule)
        stale = admin.post('/api/analyzers/rules', json={'verification_id': unmatched.json()['verification_id']})
        self.assertEqual(stale.status_code, 409)

    def test_rule_backup_validation_uses_one_active_revision_snapshot(self):
        from ap_eye.ops import operations
        admin = self.login('root')
        old_config = admin.get('/api/operations').json()['rules']
        new_config = deepcopy(old_config)
        new_config['rules']['burst']['description'] = '다른 관리자의 새 버전'
        old = {'id': 'old-rule', 'payload': {'config': old_config}}
        new = {'id': 'new-rule', 'payload': {'config': new_config}}
        original_records = operations.records
        reads = []

        def concurrent_write(conn, kind):
            if kind != 'rules':
                return original_records(conn, kind)
            reads.append(kind)
            return [old] if len(reads) == 1 else [new, old]

        with patch.object(operations, 'records', side_effect=concurrent_write):
            response = admin.post('/api/analyzers/backups/validate', json={'config': old_config})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['active_config'], old_config)
        self.assertEqual(response.json()['rules_revision'], 'old-rule')
        self.assertEqual(len(reads), 1)

    def test_rule_backup_download_import_restore_and_delete(self):
        admin, payload = self.prepare()
        original = deepcopy(payload['config'])
        self.assertEqual(self.login('view').get('/api/analyzers/backups').status_code, 403)
        self.assertEqual(self.login('ana').post('/api/analyzers/backups', json={'rules_revision': None}).status_code, 403)
        self.assertEqual(admin.get('/api/analyzers/backups').json()['backups'], [])
        backup = admin.post('/api/analyzers/backups', json={'rules_revision': None})
        self.assertEqual(backup.status_code, 200, backup.text)
        meta = backup.json()
        self.assertRegex(meta['filename'], r'^rules_\d{4}-\d{2}-\d{2}_\d{6}_[a-f0-9]{8}\.json$')
        self.assertEqual(meta['source_revision'], None)
        self.assertEqual(admin.get('/api/analyzers/backups').json()['backups'][0]['id'], meta['id'])
        downloaded = admin.get(f"/api/analyzers/backups/{meta['id']}/download")
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertIn('attachment', downloaded.headers['content-disposition'])
        self.assertIn(meta['filename'], downloaded.headers['content-disposition'])
        self.assertEqual(downloaded.json(), original)
        self.assertEqual(self.login('view').get(f"/api/analyzers/backups/{meta['id']}/download").status_code, 403)
        self.assertEqual(admin.post('/api/analyzers/backups/validate', json={'config': {'version': 1}}).status_code, 400)
        imported = admin.post('/api/analyzers/backups/validate', json={'config': downloaded.json()})
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()['config'], original)
        self.assertIsNone(imported.json()['rules_revision'])
        changed = deepcopy(original)
        changed['rules']['burst']['alert'] = True
        preview = admin.post('/api/analyzers/replay', json={**payload, 'config': changed})
        self.assertEqual(preview.status_code, 200, preview.text)
        saved = admin.post('/api/analyzers/rules', json={'verification_id': preview.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(admin.post('/api/analyzers/backups', json={'rules_revision': None}).status_code, 409)
        newest_backup = admin.post('/api/analyzers/backups', json={'rules_revision': saved.json()['id']})
        self.assertEqual(newest_backup.status_code, 200, newest_backup.text)
        self.assertEqual(admin.get(f"/api/analyzers/backups/{newest_backup.json()['id']}/download").json(), changed)
        restored = admin.post('/api/analyzers/replay', json={**payload, 'config': imported.json()['config'],
                                                             'rules_revision': saved.json()['id']})
        self.assertEqual(restored.status_code, 200, restored.text)
        applied = admin.post('/api/analyzers/rules', json={'verification_id': restored.json()['verification_id']})
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(admin.get('/api/operations').json()['rules'], original)
        self.assertEqual(len(admin.get('/api/analyzers/backups').json()['backups']), 2)
        self.assertEqual(admin.delete(f"/api/analyzers/backups/{meta['id']}").status_code, 200)
        self.assertEqual(admin.delete(f"/api/analyzers/backups/{newest_backup.json()['id']}").status_code, 200)
        self.assertEqual(admin.get('/api/analyzers/backups').json()['backups'], [])
        self.assertEqual(admin.get(f"/api/analyzers/backups/{meta['id']}/download").status_code, 404)

    def test_rule_editor_rejects_invalid_rule_and_non_admin_save(self):
        admin, payload = self.prepare()
        invalid = deepcopy(payload['config'])
        invalid['rules']['bad'] = {'enabled': True, 'alert': True,
                                   'all': [{'metric': 'unknown', 'op': 'gt', 'limit': 'requests_high'}]}
        self.assertEqual(admin.post('/api/analyzers/replay', json={**payload, 'config': invalid}).status_code, 400)
        self.assertEqual(admin.get('/api/operations').json()['rule_history'], [])
        valid = admin.post('/api/analyzers/replay', json=payload).json()
        for client, expected in ((self.client(), 401), (self.login('view'), 403), (self.login('ana'), 403)):
            self.assertEqual(client.post('/api/analyzers/rules', json={
                'verification_id': valid['verification_id']}).status_code, expected)

    def test_defined_variables_and_fixed_comparison_survive_replay_and_save(self):
        admin, payload = self.prepare()
        config = deepcopy(payload['config'])
        config['event_variables']['successful'] = {
            'aggregate': 'count_if', 'field': 'status', 'compare': 'eq', 'value': 200}
        config['derived_metrics']['double_successful'] = {
            'op': 'mul', 'args': [{'metric': 'successful'}, {'const': 2}]}
        config['rules']['many_objects']['all'] = [
            {'metric': 'double_successful', 'op': 'gte', 'value': 0}]
        preview = admin.post('/api/analyzers/replay', json={**payload, 'config': config})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.json()['result']['status'], 'ok')
        saved = admin.post('/api/analyzers/rules', json={
            'verification_id': preview.json()['verification_id']})
        self.assertEqual(saved.status_code, 200, saved.text)
        current = admin.get('/api/operations').json()['rules']
        self.assertEqual(current['event_variables']['successful']['value'], 200)
        self.assertEqual(current['derived_metrics']['double_successful']['op'], 'mul')
        self.assertEqual(current['rules']['many_objects']['all'][0],
                         {'metric': 'double_successful', 'op': 'gte', 'value': 0})

    def test_local_log_append_keeps_trusted_file_identity_and_review_state(self):
        from fastapi.testclient import TestClient
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'gateway.jsonl'
            log.write_text(gateway_log(), encoding='utf-8')
            with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': str(log)}):
                local = TestClient(create_app(DSN), base_url='http://127.0.0.1')
            local.cookies.update(admin.cookies)
            first = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(first.status_code, 200, first.text)
            second = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(second.status_code, 200, second.text)
            alert = next(row for row in local.get('/api/operations').json()['analyses']
                         if row['payload'].get('origin') == 'import_window'
                         and row['payload']['result']['status'] == 'ok')
            self.assertEqual(local.post('/api/results/'+alert['id']+'/state',
                                        json={'state': 'reviewing'}).status_code, 200)
            with log.open('a', encoding='utf-8') as output:
                output.write('\n' + gateway_log().splitlines()[-1])
            third = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(third.status_code, 200, third.text)
            updated = next(row for row in local.get('/api/operations').json()['analyses']
                           if row['id'] == alert['id'])
            self.assertEqual(updated['payload']['state'], 'reviewing')
            # Appending one more matching request updates the evidence digest in place without
            # flipping revised when the verdict and routing decision did not change (#290).
            self.assertNotEqual(updated['payload']['input_digest'], alert['payload']['input_digest'])
            self.assertEqual(updated['payload']['rule_result']['observed']['requests'],
                             alert['payload']['rule_result']['observed']['requests'] + 1)
            self.assertFalse(updated['payload']['revised'])

    def _assert_local_retention_preserves_alert(self, boundary):
        from fastapi.testclient import TestClient
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        overview = admin.get('/api/operations').json()
        config = deepcopy(overview['rules'])
        config['rules'] = {'requests_over_15': {
            'enabled': True, 'alert': True,
            'all': [{'metric': 'requests', 'op': 'gt', 'value': 15}]}}
        applied = admin.post('/api/analyzers/rules/apply', json={
            'config': config, 'rules_revision': overview['rules_revision']})
        self.assertEqual(applied.status_code, 200, applied.text)
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'gateway.jsonl'
            original = wide_gateway_log()
            if boundary in ('out_of_order', 'duplicate_out_of_order'):
                lines = original.splitlines()
                if boundary == 'duplicate_out_of_order':
                    lines[40:] = [lines[40]] * 20
                # A late 00:35 request is written between 00:40 requests. After
                # retention it is the first line, not a safe time watermark.
                late = json.loads(lines[50])
                late['time'] = '2026-10-01T00:35:01Z'
                lines.insert(50, json.dumps(late))
                original = '\n'.join(lines)
            log.write_bytes(original.encode('utf-8'))
            with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': str(log)}):
                local = TestClient(create_app(DSN), base_url='http://127.0.0.1')
            local.cookies.update(admin.cookies)
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).status_code, 200)
            batch = event_batch()
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).status_code, 200)
            # #312: the 8 earlier windows are evaluated too; the alert is the 00:40 window.
            alert = next(row for row in local.get('/api/operations').json()['analyses']
                         if row['payload'].get('origin') == 'import_window'
                         and row['payload']['result']['status'] == 'ok'
                         and row['payload']['start'].startswith('2026-10-01T00:40'))
            self.assertEqual((alert['payload']['result']['observed']['requests'],
                              alert['payload']['result']['alert']), (20, True))
            self.assertEqual(local.post('/api/results/' + alert['id'] + '/state',
                                        json={'state': 'reviewing'}).status_code, 200)
            later = {'time': '2026-10-01T00:45:00Z', 'method': 'GET',
                     'path': '/api/records/later', 'status': 200,
                     'request': {'headers': {'authorization': 'source-fingerprint'}}}
            if boundary in ('lines', 'out_of_order', 'duplicate_out_of_order'):
                additional = '\n'.join([json.dumps(later)] * (4990 if boundary == 'lines' else 4989))
            else:
                # Put the two-megabyte cut inside the 11th observed event.
                original_lines = original.splitlines()
                cut = len(('\n'.join(original_lines[:50]) + '\n').encode()) + 20
                padded = {**later, 'query': 'x' * 19000}
                prefix = '\n'.join([json.dumps(padded)] * 99) + '\n'
                last = {**later, 'query': ''}
                overhead = len((original + '\n' + prefix + json.dumps(last)).encode())
                last['query'] = 'x' * (2_000_000 + cut - overhead)
                additional = prefix + json.dumps(last)
            with log.open('ab') as output:
                output.write(('\n' + additional).encode('utf-8'))
            if boundary in ('lines', 'out_of_order', 'duplicate_out_of_order'):
                self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()), 5050)
                self.assertLess(log.stat().st_size, 2_000_000)
            else:
                self.assertEqual(len(log.read_text(encoding='utf-8').splitlines()), 160)
                self.assertEqual(log.stat().st_size, 2_000_000 + cut)
            result = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['parsed'], 109 if boundary == 'bytes' else 5000)
            overview = local.get('/api/operations').json()
            self.assertGreater(overview['input']['traffic']['payload']['min_valid_start'],
                               batch['observed_start'])
            later_results = [row for row in overview['analyses']
                             if row['payload'].get('origin') == 'import_window'
                             and row['payload']['batch_id'] == result.json()['id']]
            self.assertEqual(len(later_results), 1)
            self.assertEqual(later_results[0]['payload']['result']['observed']['requests'],
                             100 if boundary == 'bytes' else 4990 if boundary == 'lines' else 4989)
            stored = next(row for row in overview['analyses']
                          if row['id'] == alert['id'])
            self.assertEqual(stored['payload']['state'], 'reviewing')
            self.assertEqual((stored['payload']['result']['observed']['requests'],
                              stored['payload']['result']['status'],
                              stored['payload']['result']['alert']), (20, 'ok', True))
            repeated = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()['evaluations'], 0)
            unchanged = next(row for row in local.get('/api/operations').json()['analyses']
                             if row['id'] == alert['id'])
            self.assertEqual(unchanged['payload'], stored['payload'])

    def test_local_5000_line_retention_preserves_prior_alert(self):
        self._assert_local_retention_preserves_alert('lines')

    def test_local_2mb_retention_preserves_prior_alert(self):
        self._assert_local_retention_preserves_alert('bytes')

    def test_local_retention_with_out_of_order_timestamps_preserves_prior_alert(self):
        self._assert_local_retention_preserves_alert('out_of_order')

    def test_local_retention_preserves_lost_duplicate_request_counts(self):
        self._assert_local_retention_preserves_alert('duplicate_out_of_order')

    def _assert_retained_windows_can_be_reevaluated(self, boundary):
        from fastapi.testclient import TestClient
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        overview = admin.get('/api/operations').json()
        config = deepcopy(overview['rules'])
        config['rules'] = {'requests_over_15': {
            'enabled': True, 'alert': True,
            'all': [{'metric': 'requests', 'op': 'gt', 'value': 15}]}}
        self.assertEqual(admin.post('/api/analyzers/rules/apply', json={
            'config': config, 'rules_revision': overview['rules_revision']}).status_code, 200)
        filler = {'time': '2026-09-30T23:55:00Z', 'method': 'GET', 'path': '/health', 'status': 200}
        if boundary == 'bytes':
            filler['query'] = 'x' * 20000
        prefix = [json.dumps(filler)] * (4960 if boundary == 'lines' else 100)
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'gateway.jsonl'
            log.write_bytes(('\n'.join(prefix) + '\n' + wide_gateway_log()).encode('utf-8'))
            self.assertEqual(log.stat().st_size > 2_000_000, boundary == 'bytes')
            with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': str(log)}):
                local = TestClient(create_app(DSN), base_url='http://127.0.0.1')
            local.cookies.update(admin.cookies)
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).status_code, 200)
            overview = local.get('/api/operations').json()
            # #312: the 8 earlier windows are evaluated too; the alert is the 00:40 window.
            first = next(row for row in overview['analyses']
                         if row['payload']['start'].startswith('2026-10-01T00:40'))
            self.assertEqual((first['payload']['result']['status'], first['payload']['result']['alert']), ('ok', True))
            boundary_start = overview['input']['traffic']['payload']['min_valid_start']
            alert = first
            self.assertEqual((alert['payload']['result']['observed']['requests'],
                              alert['payload']['result']['alert']), (20, True))
            self.assertEqual(local.post('/api/results/' + alert['id'] + '/state',
                                        json={'state': 'reviewing'}).status_code, 200)
            # Reimporting the same tail stays idempotent and keeps the retention watermark.
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).json()['evaluations'], 0)
            self.assertEqual(local.get('/api/operations').json()['input']['traffic']['payload']['min_valid_start'],
                             boundary_start)
            # A same-window duplicate is still a new request, even above the retention limit.
            with log.open('ab') as output:
                output.write(('\n' + wide_gateway_log().splitlines()[-1]).encode('utf-8'))
            updated = local.post('/api/inputs/gateway-local', json={})
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()['evaluations'], 1)
            row = next(row for row in local.get('/api/operations').json()['analyses']
                       if row['id'] == alert['id'])
            self.assertEqual(row['payload']['result']['observed']['requests'], 21)
            self.assertTrue(row['payload']['result']['alert'])
            self.assertEqual(row['payload']['state'], 'reviewing')
            # A new rule revision must also invalidate a fully retained old alert.
            overview = local.get('/api/operations').json()
            applied = local.post('/api/analyzers/rules/apply', json={
                'config': config, 'rules_revision': overview['rules_revision']})
            self.assertEqual(applied.status_code, 200, applied.text)
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).json()['evaluations'], 1)
            row = next(row for row in local.get('/api/operations').json()['analyses']
                       if row['id'] == alert['id'])
            self.assertEqual(row['payload']['rules_revision'], applied.json()['id'])
            self.assertEqual((row['payload']['result']['status'], row['payload']['result']['alert']), ('ok', True))
            self.assertEqual(row['payload']['state'], 'reviewing')

    def test_local_5000_line_retention_allows_retained_window_reevaluation(self):
        self._assert_retained_windows_can_be_reevaluated('lines')

    def test_local_2mb_retention_allows_retained_window_reevaluation(self):
        self._assert_retained_windows_can_be_reevaluated('bytes')

    @patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})  # request-specific: the default mode is window
    def test_replay_of_a_window_before_the_retention_boundary_is_held_and_never_runs_ml_or_stage2(self):
        def custom(quiet):
            # Custom event variables defer before the boundary.
            quiet['event_variables'] = {**quiet.get('event_variables', {}), 'reads': {'aggregate': 'count'}}
            quiet['rules'] = {'reads_over_9999': {'enabled': True, 'alert': True,
                                                  'all': [{'metric': 'reads', 'op': 'gt', 'value': 9999}]}}
        self._assert_truncated_replay_is_held(custom)

    @patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})  # request-specific: the default mode is window
    def test_builtin_fixed_metric_rules_before_the_retention_boundary_are_held_not_clear(self):
        for metric, op, value in (('requests', 'gt', 9999), ('error_ratio', 'gt', 2)):
            with self.subTest(metric=metric):
                def builtin(quiet, metric=metric, op=op, value=value):
                    quiet['rules'] = {'builtin_quiet': {'enabled': True, 'alert': True,
                                                        'all': [{'metric': metric, 'op': op, 'value': value}]}}
                self._assert_truncated_replay_is_held(builtin)
                self.setUp()

    def _assert_truncated_replay_is_held(self, configure):
        from fastapi.testclient import TestClient
        from ap_eye.tests.test_first_stage_routing import ML_CLEAR
        admin = self.login('root')
        self.assertEqual(admin.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        overview = admin.get('/api/operations').json()
        quiet = deepcopy(overview['rules'])
        configure(quiet)
        self.assertEqual(admin.post('/api/analyzers/rules/apply', json={
            'config': quiet, 'rules_revision': overview['rules_revision']}).status_code, 200)
        # Same API and actor as the wide log, so 4960 older lines are truncated away by the 5000-line cap.
        filler = json.dumps({'time': '2026-09-30T23:55:00Z', 'method': 'GET', 'path': '/api/records/0', 'status': 200,
                             'request': {'headers': {'authorization': 'source-fingerprint'}}})
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'gateway.jsonl'
            log.write_bytes(('\n'.join([filler] * 4960) + '\n' + wide_gateway_log()).encode('utf-8'))
            with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': str(log)}):
                local = TestClient(create_app(DSN), base_url='http://127.0.0.1')
            local.cookies.update(admin.cookies)
            self.assertEqual(local.post('/api/inputs/gateway-local', json={}).status_code, 200)
            overview = local.get('/api/operations').json()
            boundary = overview['input']['traffic']['payload']['min_valid_start']
            group = overview['groups'][0]
            body = {'api_id': group['api_id'], 'actor': group['actor'], 'config': quiet,
                    'observed_start': '2026-09-30T23:55:00Z'}
            utc = lambda value: datetime.fromisoformat(value.replace('Z', '+00:00'))
            self.assertLess(utc(body['observed_start']), utc(boundary))
            with patch('ap_eye.ops.live_analysis.build_request_ml_result', return_value=ML_CLEAR) as producer, \
                    patch('ap_eye.ops.stage2_jobs.analyze_stage2') as stage2:
                replay = local.post('/api/analyzers/replay', json=body)
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertEqual(replay.json()['result']['status'], 'insufficient_data')
                saved = self.saved_analysis(local, replay.json()['id'])
                self.assertEqual((saved['routing']['state'], producer.call_count), ('insufficient', 0))
                self.assertEqual((saved['ml_result'], saved['result']['alert']),
                                 ({'status': 'not_run', 'reason': 'rule_not_clear'}, None))
                current = local.get(f"/api/results/{replay.json()['id']}/stage2").json()['current']
                self.assertEqual((current['state'], current['model_calls']), ('held', 0))
                self.assertEqual(stage2.call_count, 0)
                digest = saved['input_digest']
                # A complete window after the boundary still takes the normal sequential path.
                after = {**body, 'observed_start': '2026-10-01T00:40:00Z'}
                self.assertGreater(utc(after['observed_start']), utc(boundary))
                ok = local.post('/api/analyzers/replay', json=after)
                self.assertEqual(ok.status_code, 200, ok.text)
                self.assertEqual((ok.json()['result']['status'], ok.json()['result']['alert']), ('ok', False))
                self.assertEqual(producer.call_count, 1)
                self.assertNotEqual(self.saved_analysis(local, ok.json()['id'])['input_digest'], digest)
                current = local.get(f"/api/results/{ok.json()['id']}/stage2").json()['current']
                self.assertEqual((current['state'], current['first_stage_state']), ('skipped', 'normal'))
                self.assertEqual(stage2.call_count, 0)

    def test_collected_events_are_scoped_by_both_api_and_actor(self):
        admin, replay = self.prepare()
        last = json.loads(gateway_log().splitlines()[-1])
        other_actor = {**last, 'request': {'headers': {'authorization': 'other-actor'}}}
        other_api = {**last, 'path': '/api/other'}
        mixed = gateway_log() + '\n' + json.dumps(other_actor) + '\n' + json.dumps(other_api)
        imported = admin.post('/api/inputs/gateway', json=real_gateway_body(mixed))
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual((imported.json()['parsed'], imported.json()['analyzable']), (22, 22))
        self.assertEqual(sorted(group['requests'] for group in admin.get('/api/operations').json()['groups']),
                         [1, 1, 20])
        results = [row['payload'] for row in admin.get('/api/operations').json()['analyses']
                   if row['payload'].get('origin') == 'import_window'
                   and row['payload']['batch_id'] == imported.json()['id']]
        self.assertEqual(len(results), 3)
        self.assertEqual(len({(row['api_id'], row['actor'], row['start']) for row in results}), 3)
        observed = {row['result']['observed']['requests']: row['result'] for row in results}
        self.assertEqual((observed[20]['status'], observed[20]['alert']), ('ok', True))
        quiet = [row for row in results if row['result']['observed']['requests'] == 1]
        self.assertEqual(len(quiet), 2)
        # Preserve the detector's own status: one actor lacks enough data, the other is clear.
        self.assertEqual(sorted(row['result']['status'] for row in quiet), ['insufficient_data', 'ok'])
        self.assertTrue(all(row['window_verified'] is False and row['routing']['window_verified'] is False
                            for row in quiet))
        self.assertEqual(sorted(row['routing']['rule_state'] for row in quiet), ['clear', 'insufficient'])

    def test_partial_import_keeps_a_valid_clear_but_records_unverified_window_coverage(self):
        admin, replay = self.prepare()
        observed = [line for line in gateway_log().splitlines()
                    if json.loads(line)['time'] >= replay['observed_start']]
        self.assertGreater(len(observed), 1)
        partial = admin.post('/api/inputs/gateway', json=real_gateway_body(observed[0]))
        self.assertEqual(partial.status_code, 200, partial.text)
        automatic = [row for row in admin.get('/api/operations').json()['analyses']
                     if row['payload'].get('origin') == 'import_window'
                     and row['payload']['batch_id'] == partial.json()['id']]
        self.assertEqual(len(automatic), 1)
        saved = automatic[0]['payload']
        self.assertEqual((saved['result']['status'], saved['result']['alert']), ('ok', False))
        self.assertIs(saved['window_verified'], False)  # never claimed complete
        self.assertEqual((saved['routing']['rule_state'], saved['routing']['window_verified']), ('clear', False))

    def test_role_boundaries_and_unconfirmed_scan_never_sends(self):
        for client, status in ((self.client(),401),(self.login('view'),403)):
            for url, body in (('/api/inputs/spec',{'text':json.dumps(SPEC)}),('/api/inputs/gateway',{'text':gateway_log()})):
                self.assertEqual(client.post(url,json=body).status_code,status)
        analyst = self.login('ana')
        config = configuration()
        with patch('ap_eye.ops.operations.scan_target') as scan:
            self.assertEqual(analyst.post('/api/scans/preview',json={'config':config}).status_code,403)
            admin = self.login('root')
            self.assertEqual(admin.post('/api/scans/run',json={'plan_id':'missing','approved':False}).status_code,400)
            self.assertEqual(admin.post('/api/scans/preview',json={'config':config}).status_code,400)
            scan.assert_not_called()
        self.assertEqual(self.login('view').get('/api/operations').status_code,200)

    def test_query_plan_is_not_persisted_and_server_restart_requires_preview(self):
        config = configuration()
        for account in config['accounts']:
            account['auth']['env'] = 'AP_EYE_TARGET_' + account['name'].upper()
        config['apis'][0]['query'] = {'api_key': 'synthetic-query-secret'}
        admin = self.login('root')
        response = admin.post('/api/scans/preview', json={'config': config})
        self.assertEqual(response.status_code, 200, response.text)
        plan_id = response.json()['plan_id']
        with connect(DSN) as conn:
            stored = conn.execute("SELECT payload FROM ops_records WHERE id=%s AND kind='scan_plan'", (plan_id,)).fetchone()['payload']
            self.assertNotIn('synthetic-query-secret', json.dumps(stored))
            from ap_eye.ops.operations import put
            old_plan = put(conn, 'scan_plan', {'username': 'root'}, {'config': config})
        from fastapi.testclient import TestClient
        restarted = TestClient(create_app(DSN), base_url='http://127.0.0.1')
        restarted.cookies.update(admin.cookies)
        with patch('ap_eye.ops.operations.scan_target') as scan:
            self.assertEqual(restarted.post('/api/scans/run', json={'plan_id': plan_id, 'approved': True}).status_code, 409)
            scan.assert_not_called()
        with patch('ap_eye.ops.operations.scan_target') as scan:
            self.assertEqual(admin.post('/api/scans/run', json={'plan_id': old_plan, 'approved': True}).status_code, 400)
            scan.assert_not_called()
        with connect(DSN) as conn:
            self.assertIsNotNone(conn.execute("SELECT id FROM ops_records WHERE id=%s AND kind='scan_plan'", (old_plan,)).fetchone())

    def test_query_plan_expiry_shutdown_and_other_operator_do_not_execute(self):
        config = configuration()
        for account in config['accounts']:
            account['auth']['env'] = 'AP_EYE_TARGET_' + account['name'].upper()
        config['apis'][0]['query'] = {'token': 'synthetic-secret'}
        admin = self.login('root')
        with connect(DSN) as conn:
            auth.create_user(conn, 'secondadmin', test_ops.PASSWORD, 'admin')
        other = self.login('secondadmin')
        with patch('ap_eye.ops.operations.threading.Timer') as timer:
            plan = admin.post('/api/scans/preview', json={'config':config}).json()['plan_id']
            with patch('ap_eye.ops.operations.scan_target') as scan:
                self.assertEqual(other.post('/api/scans/run', json={'plan_id':plan,'approved':True}).status_code,409)
                callback = timer.call_args.args[1]
                callback(*timer.call_args.kwargs['args'])
                self.assertEqual(admin.post('/api/scans/run', json={'plan_id':plan,'approved':True}).status_code,409)
                scan.assert_not_called()
        plan = admin.post('/api/scans/preview', json={'config':config}).json()['plan_id']
        self.app.state.clear_query_plans()
        with patch('ap_eye.ops.operations.scan_target') as scan:
            self.assertEqual(admin.post('/api/scans/run', json={'plan_id':plan,'approved':True}).status_code,409)
            scan.assert_not_called()

    def test_preview_warns_about_short_protected_values_and_prunes_only_expired_references(self):
        from ap_eye.ops.operations import put
        config = configuration()
        for account in config['accounts']:
            account['auth']['env'] = 'AP_EYE_TARGET_' + account['name'].upper()
        config['apis'][0]['query'] = {'page': '1', 'visibility': 'PRIVATE'}
        admin = self.login('root')
        with patch('ap_eye.ops.operations.scan_target') as scan:
            first = admin.post('/api/scans/preview', json={'config': config}).json()
            self.assertEqual(len(first['warnings']), 2)
            self.assertIn('짧은 보호 쿼리(page)', first['warnings'][1])
            self.assertEqual(first['apis'][0]['public_query_keys'], [])
            with connect(DSN) as conn:
                user = {'username': 'root'}
                live = put(conn, 'scan_plan', user, {'query_plan_in_memory': True})
                legacy = put(conn, 'scan_plan', user, {'config': config})
                history = put(conn, 'scan', user, {'status': 'completed', 'result': {'unchanged': True}})
                audit = put(conn, 'other_kind', user, {'query_plan_in_memory': True})
                for key in (first['plan_id'], legacy, history, audit):
                    conn.execute("UPDATE ops_records SET at=now() - interval '11 minutes' WHERE id=%s", (key,))
                before = {row['id']: row['payload'] for row in conn.execute('SELECT id, payload FROM ops_records')}
            # The next preview after a restart must also clean expired references.
            from fastapi.testclient import TestClient
            restarted = TestClient(create_app(DSN), base_url='http://127.0.0.1')
            self.addCleanup(restarted.app.state.clear_query_plans)
            restarted.cookies.update(admin.cookies)
            config['apis'][0]['public_query_keys'] = ['page', 'visibility']
            second = restarted.post('/api/scans/preview', json={'config': config})
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(second.json()['warnings'], [])
            with connect(DSN) as conn:
                after = {row['id']: row['payload'] for row in conn.execute('SELECT id, payload FROM ops_records')}
            self.assertNotIn(first['plan_id'], after)
            for key in (live, legacy, history, audit):
                self.assertEqual(after[key], before[key])
            self.assertIn(second.json()['plan_id'], after)
            self.assertEqual(admin.post('/api/scans/run', json={'plan_id': first['plan_id'], 'approved': True}).status_code, 409)
            scan.assert_not_called()

    def test_invalid_spec_is_atomic_and_failed_records_are_counted(self):
        admin,_ = self.prepare()
        before = admin.get('/api/inventory').json()['apis']
        self.assertEqual(admin.post('/api/inputs/spec',json={'text':'{"openapi":"3.0.0","paths":{}}'}).status_code,400)
        self.assertEqual(admin.get('/api/inventory').json()['apis'],before)
        result = admin.post('/api/inputs/gateway',json=real_gateway_body(gateway_log()+'\nnot-json')).json()
        self.assertEqual(result['failed'],1)
        self.assertEqual(result['parsed'],20)

    def test_insufficient_data_cannot_be_saved_as_verified_rules(self):
        admin,payload = self.prepare()
        payload['observed_start'] = '2026-10-01T05:00:00+00:00'
        result = admin.post('/api/analyzers/replay',json=payload).json()
        self.assertEqual(result['result']['status'], 'insufficient_data')
        self.assertIsNone(result['result']['alert'])
        self.assertEqual(admin.post('/api/analyzers/rules',json={'verification_id':result['verification_id']}).status_code,409)

    def test_changed_spec_requires_gateway_remapping_before_analysis(self):
        admin, payload = self.prepare()
        spec = json.loads(json.dumps(SPEC))
        spec['paths']['/other/{id}'] = spec['paths'].pop('/api/records/{recordId}')
        self.assertEqual(admin.post('/api/inputs/spec',json={'text':json.dumps(spec)}).status_code,200)
        self.assertTrue(admin.get('/api/operations').json()['input']['traffic']['stale'])
        self.assertEqual(admin.post('/api/analyzers/replay',json=payload).status_code,409)

    def test_local_log_reader_uses_server_path_and_never_stores_raw_content(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(gateway_log(),encoding='utf-8')
            with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
                local = TestClient(create_app(DSN),base_url='http://127.0.0.1')
            local.cookies.update(self.login('ana').cookies)
            result = local.post('/api/inputs/gateway-local',json={})
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()['parsed'],20)
            self.assertEqual(local.post('/api/inputs/gateway-local',json={'path':'other'}).status_code,422)

    def test_request_limit_and_fixed_asset_path(self):
        client=self.client()
        self.assertEqual(client.post('/api/inputs/gateway',content=b'x'*3_000_001).status_code,413)
        with tempfile.TemporaryDirectory() as directory:
            secret=Path(directory)/'secret.txt';secret.write_text('do-not-serve',encoding='utf-8')
            response=client.get('/app.js',params={'file':str(secret)})
            self.assertEqual(response.status_code,200)
            self.assertNotIn('do-not-serve',response.text)

    def test_imported_chart_counts_anonymous_requests_and_requires_login(self):
        self.assertEqual(self.client().get('/api/traffic/chart').status_code,401)
        admin, _ = self.prepare()
        anonymous = json.dumps({'time':'2026-10-01T00:40:00Z','method':'GET','path':'/anonymous','status':503})
        self.assertEqual(admin.post('/api/inputs/gateway',json=real_gateway_body(gateway_log()+'\n'+anonymous)).status_code,200)
        viewer = self.login('view')
        result = viewer.get('/api/traffic/chart?source=imported&minutes=0')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['total'],21)
        self.assertEqual(result.json()['statuses']['5xx'],1)
        self.assertNotIn('source-fingerprint',result.text)
        self.assertNotIn('private-body-never-store',result.text)
        self.assertEqual(viewer.get('/api/traffic/chart?minutes=3').status_code,400)

    def test_local_chart_reads_are_read_only(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'access.log';path.write_text(gateway_log(),encoding='utf-8')
            with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
                client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
            client.cookies.update(self.login('view').cookies)
            with connect(DSN) as conn:
                before=conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n']
            for _ in range(2):
                result=client.get('/api/traffic/chart?source=local&minutes=0')
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json()['total'],20)
            with connect(DSN) as conn:
                self.assertEqual(conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n'],before)

    def test_unverified_history_is_preserved_but_hidden_from_operations(self):
        from fastapi.testclient import TestClient
        from ap_eye.ops.operations import put
        with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':''}):
            client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
        client.cookies.update(self.login('root').cookies)
        with connect(DSN) as conn:
            key=put(conn,'traffic',{'username':'root'},{'events':[], 'chart_events':[], 'parsed':10})
            put(conn,'analysis',{'username':'root'},{'batch_id':key,'result':{'status':'ok','alert':True}})
        chart=client.get('/api/traffic/chart').json()
        self.assertFalse(chart['available'])
        overview=client.get('/api/operations').json()
        self.assertIsNone(overview['input']['traffic'])
        self.assertEqual(overview['analyses'],[])
        self.assertEqual(overview['groups'],[])
        self.assertFalse(overview['local_gateway_available'])
        self.assertEqual(client.post('/api/inputs/gateway',json={'text':gateway_log()}).status_code,400)
        self.assertEqual(client.post('/api/inputs/gateway-local',json={}).status_code,409)
        with connect(DSN) as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM ops_records').fetchone()['n'],2)

    def test_builtin_demo_log_cannot_be_configured_as_actual_traffic(self):
        from fastapi.testclient import TestClient
        path=Path(__file__).resolve().parents[2]/'.runtime/gateway/access.log'
        with patch.dict(os.environ,{'AP_EYE_GATEWAY_LOG':str(path)}):
            client=TestClient(create_app(DSN),base_url='http://127.0.0.1')
        client.cookies.update(self.login('root').cookies)
        self.assertFalse(client.get('/api/operations').json()['local_gateway_available'])
        self.assertFalse(client.get('/api/traffic/chart?source=local').json()['available'])

    def test_approved_scan_sends_exact_gets_and_does_not_repeat_on_refresh(self):
        calls = []
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                body=json.dumps({'data':{'id':9,'creatorId':'42','visibility':False,'sharedWith':[7],
                                        'content':'private-body-never-store'}}).encode()
                self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self,*args): pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Target)
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            config=configuration(server.server_port)
            config['target_revision']='ops-synthetic-v1'
            config['apis'][0]['response']['visibility']='/visibility'
            config['apis'][0]['response']['facts']={'shared_with':{'pointer':'/sharedWith','kind':'identifier_list'}}
            config['apis'][0]['response']['fields']={'content':'/content'}
            config['apis'][0]['query']={'api_key':'query-secret-5928', 'page':'1'}
            config['apis'][0].update(object_type='note',representation='detail')
            for account in config['accounts']: account['role']='member'
            for account in config['accounts']: account.update(tenant_id='tenant-a',groups=['team-a'],assertion_ref='operator:17')
            for account in config['accounts']: account['auth']['env']='AP_EYE_TARGET_'+account['name'].upper()
            from ap_eye.query_evidence import QueryKeys
            from ap_eye.targets import parse_config
            from ap_eye.evidence import capture_context
            from ap_eye.evidence_reuse import assess_reuse
            with patch.dict(os.environ, {'AP_EYE_QUERY_EVIDENCE_KEYS':json.dumps({'testkey':'61'*32}),
                                         'AP_EYE_QUERY_EVIDENCE_ACTIVE':'testkey'}):
                self.app = create_app(DSN)
            admin=self.login('root')
            with patch.dict(os.environ,{'AP_EYE_TARGET_WRITER':'owner-secret-123','AP_EYE_TARGET_READER':'reader-secret-456'}):
                plan=admin.post('/api/scans/preview',json={'config':config}).json()
                self.assertEqual(plan['execution'], {'scanner': 'configured', 'llm_used': False})
                self.assertEqual(calls,[])
                self.assertIn('api_key=query-secret-5928', plan['apis'][0]['path'])
                self.assertIn('짧은 보호 쿼리(page)', plan['warnings'][1])
                with connect(DSN) as conn:
                    stored_plan=conn.execute("SELECT payload FROM ops_records WHERE id=%s", (plan['plan_id'],)).fetchone()['payload']
                self.assertNotIn('query-secret-5928', json.dumps(stored_plan))
                self.assertEqual(plan['apis'][0]['response']['facts'],config['apis'][0]['response']['facts'])
                self.assertEqual(plan['apis'][0]['response']['fields'],{'content':'/content'})
                self.assertEqual(plan['accounts'][0]['verification'],'unverified')
                self.assertEqual(plan['accounts'][0]['groups'],['team-a'])
                run={'plan_id':plan['plan_id'],'approved':True}
                accepted_after = datetime.now(timezone.utc)
                result=admin.post('/api/scans/run',json=run)
                accepted_before = datetime.now(timezone.utc)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual(result.json()['result']['findings'][0]['verdict'],'BOLA')
                self.assertEqual(len(calls),2)
                self.assertTrue(all('api_key=query-secret-5928' in path for path in calls))
                self.assertTrue(all('page=1' in path for path in calls))
                self.assertEqual(admin.post('/api/scans/run',json=run).status_code,409)
                data=admin.get('/api/operations').json()
                self.assertEqual(len(calls),2)
                self.assertEqual(data['scans'][0]['payload']['status'],'completed')
                saved=data['scans'][0]['payload']['result']
                self.assertEqual(saved,result.json()['result'])
                self.assertNotIn('query-secret-5928', json.dumps(saved))
                self.assertEqual(saved['context']['apis'][0]['query'], [['api_key', None], ['page', None]])
                self.assertEqual(saved['context']['target']['origin'], config['base_url'])
                self.assertEqual(saved['context']['apis'][0]['query_proof']['state'], 'recorded')
                self.assertTrue(plan['apis'][0]['query_reuse_ready'])
                expected = capture_context(parse_config(config), redact=lambda value:value,
                                           query_keys=QueryKeys('testkey', (('testkey', b'a'*32),)))
                reuse = assess_reuse(saved, expected_context=expected, api_key='notes', object_id=9,
                                     owner_account='writer', reader_account='reader',
                                     required_types={'record_id':['integer'],'owner':['string'],'visibility':['boolean']},
                                     require_verified_identity=False)
                self.assertTrue(reuse['compatible'], reuse)
                self.assertEqual(saved['execution']['run_id'],data['scans'][0]['id'])
                self.assertEqual(saved['execution']['evidence_version'],3)
                self.assertEqual(saved['execution']['approval']['reference'],plan['plan_id'])
                self.assertEqual(saved['execution']['approval']['source'],'ops')
                self.assertEqual(saved['execution']['approval']['approved_by'],'root')
                approved_at = datetime.fromisoformat(saved['execution']['approval']['approved_at'])
                started_at = datetime.fromisoformat(saved['execution']['started_at'])
                self.assertLessEqual(accepted_after, approved_at)
                self.assertLessEqual(approved_at, started_at)
                self.assertLessEqual(started_at, accepted_before)
                self.assertEqual(saved['findings'][0]['evidence'][0]['visibility'],{'type':'boolean','value':False})
                self.assertEqual(saved['findings'][0]['evidence'][0]['facts'],
                                 [{'name':'shared_with','state':'value','type':'array','value':[7]}])
                self.assertEqual(saved['findings'][0]['evidence'][0]['fields'],
                                 [{'name':'content','state':'value','type':'string'}])
                self.assertEqual(saved['context']['accounts'][0]['role'],
                                 {'value':'member','source':'operator_config','verification':'unverified'})
                with connect(DSN) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='scan_plan'").fetchone()['n'],0)
                # Later preview/config changes cannot rewrite the already saved run.
                config['accounts'][1]['principal']='99'
                config['apis'][0]['response']['visibility']='/new'
                self.assertEqual(admin.post('/api/scans/preview',json={'config':config}).status_code,200)
                self.assertEqual(admin.get('/api/operations').json()['scans'][0]['payload']['result'],saved)
                self.assertEqual(len(calls),2)
                execution = data['scans'][0]['payload']['result']['execution']
                self.assertEqual(execution['scanner'], 'configured')
                self.assertIs(execution['llm_used'], False)
                self.assertNotIn('owner-secret-123',json.dumps(data))
                self.assertNotIn('private-body-never-store',json.dumps(data))
        finally:
            server.shutdown();server.server_close();worker.join()


if __name__ == '__main__': unittest.main()
