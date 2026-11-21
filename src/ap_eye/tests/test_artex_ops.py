"""Actual HTTP target + PostgreSQL lifecycle tests; runtime fixture performs no inference."""
import json
import os
import threading
import time
import unittest
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests import test_ops
from ap_eye.tests.test_configured_scan import configuration
from ap_eye.evidence import evidence_digest


class RuntimeFixture:
    mode = 'complete'
    confirmed = True
    instances = []
    recovered = []

    def __init__(self, run_id, cancelled, deadline):
        self.run_id, self.cancelled, self.deadline = run_id, cancelled, deadline
        self.snapshots = 0
        self.snapshot_times = []
        self.close_calls = 0
        self.usage = {'admitted_calls': 3, 'input_tokens': None, 'output_tokens': None, 'accounting_complete': False}
        self.instances.append(self)

    def prepare(self, config, max_calls, broker):
        self.broker = broker
        selections = sorted(broker.required, key=lambda s: s[2] != config.apis[0].objects[0].owner_account)
        self.selections = [dict(api_key=a, object_id=o, account=c) for a, o, c in selections]
        if self.mode != 'task_failed_empty':
            self.first = broker.execute(self.selections[0])
            if self.mode == 'repeat_complete':
                assert broker.execute(self.selections[0]) == self.first
        if self.mode == 'fail':
            raise RuntimeError('private-upstream-details-never-save')
        if self.mode == 'complete' or self.mode.endswith('_complete'):
            for selection in self.selections[1:]:
                broker.execute(selection)
        return 'fixture-task'

    def snapshot(self):
        self.snapshots += 1
        self.snapshot_times.append(time.monotonic())
        task, worker = 'running', 'running'
        if self.snapshots > 1 or self.mode.endswith('_complete'):
            if self.mode == 'status_read_failure':
                raise RuntimeError('private-upstream-details-never-save')
            if self.mode.startswith('task_'):
                task = self.mode.split('_')[1]
            if self.mode.startswith('worker_'):
                worker = self.mode.split('_')[1]
        if self.mode == 'cancel_complete':
            self.cancelled.set()
        elif self.mode == 'host_timeout_complete':
            time.sleep(max(0, self.deadline - time.time()) + .01)
        return {'task_id': 'fixture-task', 'task_status': task, 'worker_status': worker, 'usage': self.usage}

    def close(self):
        self.close_calls += 1
        # The gate must already be closed even when native termination cannot be confirmed.
        self.after_stop = self.broker.execute(self.selections[-1])[0]
        return self.confirmed

    @classmethod
    def recover(cls, run_id):
        cls.recovered.append(run_id)
        return cls.confirmed


@unittest.skipUnless(database_up(), 'isolated PostgreSQL required')
class ArtexOpsTests(unittest.TestCase):
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def setUp(self):
        test_ops.OpsServerTests.setUp(self)
        RuntimeFixture.mode, RuntimeFixture.confirmed = 'complete', True
        RuntimeFixture.instances, RuntimeFixture.recovered = [], []
        self.app.state.artex_runs.runtime_factory = RuntimeFixture
        self.calls = []
        calls = self.calls
        self.merchant_keys = []
        merchant_keys = self.merchant_keys
        self.request_ids = []
        request_ids = self.request_ids
        self.target_body = {'data': {'id': 9, 'creatorId': '42', 'visibility': 'PRIVATE',
                                    'content': 'private-response-content'}}
        target_body = self.target_body
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                request_ids.append(self.headers.get('X-Request-ID'))
                merchant_keys.append(self.headers.get('X-Merchant-Api-Key'))
                raw = json.dumps(target_body).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Target)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.config = configuration()
        self.config['base_url'] = f'http://127.0.0.1:{self.server.server_port}'
        self.config['target_revision'] = 'fixture-revision'
        self.config['accounts'][0]['auth']['env'] = 'AP_EYE_TARGET_WRITER'
        self.config['accounts'][1]['auth']['env'] = 'AP_EYE_TARGET_READER'
        self.config['apis'][0]['response']['visibility'] = '/visibility'
        self.config['apis'][0]['query'] = {'token': 'protected-query-fixture'}
        self.environment = patch.dict(os.environ, {'AP_EYE_TARGET_WRITER': 'owner-fixture-token',
                                      'AP_EYE_TARGET_READER': 'reader-fixture-token'})
        self.environment.start()
        self.admin = self.login('root')

    def tearDown(self):
        self.app.state.artex_runs.close()
        self.app.state.clear_query_plans()
        self.environment.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def start(self):
        previous_calls = list(self.calls)
        preview = self.admin.post('/api/scans/preview', json={'config': self.config, 'engine': 'artex', 'max_llm_calls': 7})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(self.calls, previous_calls)
        body = {'plan_id': preview.json()['plan_id'], 'approved': True}
        response = self.admin.post('/api/scans/run', json=body)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.admin.post('/api/scans/run', json=body).status_code, 409)
        return response.json()['id']

    def wait(self, run_id, terminal=True):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            value = self.admin.get('/api/scans/' + run_id).json()
            if value['payload'].get('termination_checked_at') if terminal else value['payload'].get('result', {}).get('requests_sent', 0) > 0:
                return value
            time.sleep(.02)
        self.fail('Run did not reach expected state')

    def test_actual_gets_immutable_references_and_history(self):
        run_id = self.start()
        value = self.wait(run_id)
        payload = value['payload']
        self.assertEqual(payload['status'], 'completed')
        self.assertTrue(payload['termination_confirmed'])
        self.assertEqual(len(self.calls), 2)
        ledger_response = self.login('view').get(f'/api/scans/{run_id}/requests')
        self.assertEqual(ledger_response.status_code, 200)
        events = ledger_response.json()['events']
        self.assertEqual(len(events), 4)
        ids = set(self.request_ids)
        self.assertEqual(len(ids), 2)
        self.assertEqual({event['correlation_id'] for event in events}, ids)
        for request_id in ids:
            self.assertEqual({event['phase'] for event in events
                              if event['correlation_id'] == request_id},
                             {'attempt_started', 'response_received'})
        self.assertEqual({event.get('http_status') for event in events
                          if event['phase'] == 'response_received'}, {200})
        self.assertEqual(self.client().get(f'/api/scans/{run_id}/requests').status_code, 401)
        self.assertNotIn('protected-query-fixture', ledger_response.text)
        self.assertNotIn('owner-fixture-token', ledger_response.text)
        self.assertNotIn('reader-fixture-token', ledger_response.text)

        self.assertTrue(all('token=protected-query-fixture' in p for p in self.calls))
        self.assertEqual(payload['result']['execution']['evidence_version'], 3)
        self.assertEqual(payload['result']['execution']['scanner'], 'artex')
        self.assertEqual(payload['result']['findings'][0]['verdict'], 'BOLA')
        self.assertEqual(RuntimeFixture.instances[0].after_stop, 409)
        self.assertEqual(payload['result']['evidence_digest'], evidence_digest(payload['result']))
        self.assertEqual(len(value['judgments']), 1)
        with connect(DSN) as conn:
            raw = json.dumps([r['payload'] for r in conn.execute('SELECT payload FROM ops_records')])
        for secret in ('protected-query-fixture', 'owner-fixture-token', 'reader-fixture-token', 'private-response-content'):
            self.assertNotIn(secret, raw)
        self.assertEqual(self.login('view').get('/api/scans/' + run_id).status_code, 200)
        self.admin.get('/api/operations')
        self.assertEqual(len(self.calls), 2)

    def test_cached_selection_does_not_add_wire_request_or_ledger_event(self):
        RuntimeFixture.mode = 'repeat_complete'
        run_id = self.start()
        self.assertEqual(self.wait(run_id)['payload']['status'], 'completed')
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.admin.get(f'/api/scans/{run_id}/requests').json()['events']), 4)

    def test_merchant_api_key_auth_reaches_native_artex_boundary(self):
        for account in self.config['accounts']:
            account['auth']['type'] = 'merchant_api_key'
        run_id = self.start()
        self.assertEqual(self.wait(run_id)['payload']['status'], 'completed')
        self.assertEqual(self.merchant_keys, ['owner-fixture-token', 'reader-fixture-token'])
        self.assertEqual(len(set(self.request_ids)), 2)
        ledger = self.admin.get(f'/api/scans/{run_id}/requests')
        self.assertEqual(ledger.status_code, 200)
        self.assertEqual(len(ledger.json()['events']), 4)
        self.assertNotIn('owner-fixture-token', ledger.text)
        self.assertNotIn('reader-fixture-token', ledger.text)

    def test_public_shared_and_missing_policy_survive_storage_and_readback(self):
        for visibility, readers, expected in (
            ('public', ['42'], '정상'), ('shared', ['42', '7'], '정상'), (None, None, '보류')
        ):
            with self.subTest(visibility=visibility):
                obj = self.config['apis'][0]['objects'][0]
                if visibility is None:
                    obj.pop('policy')
                else:
                    obj['policy'] = {'owner': '42', 'visibility': visibility, 'allowed_readers': readers}
                    self.target_body['data']['visibility'] = visibility.upper()
                before = len(self.calls)
                run_id = self.start()
                value = self.wait(run_id)
                payload = value['payload']
                self.assertEqual(payload['status'], 'completed')
                self.assertEqual(payload['result']['findings'][0]['verdict'], expected)
                self.assertEqual(value['judgments'][0]['payload']['findings'][0]['verdict'], expected)
                self.assertEqual(len(value['policies']), 1)
                self.assertTrue(payload['termination_confirmed'])
                self.admin.get('/api/operations')
                self.assertEqual(self.admin.get('/api/scans/' + run_id).json(), value)
                self.assertEqual(len(self.calls) - before, 2)

    def test_changed_model_requires_new_approval_and_external_preview_has_no_key(self):
        settings={'AP_EYE_ARTEX_MODEL_PROVIDER':'openrouter','AP_EYE_ARTEX_MODEL':'vendor/first:free',
                  'OPENROUTER_API_KEY':'private-provider-key'}
        with patch.dict(os.environ,settings):
            preview=self.admin.post('/api/scans/preview',json={'config':self.config,'engine':'artex'})
            self.assertEqual(preview.status_code,200)
            self.assertTrue(preview.json()['model']['external_api'])
            self.assertNotIn('private-provider-key',preview.text)
            os.environ['AP_EYE_ARTEX_MODEL']='vendor/second:free'
            result=self.admin.post('/api/scans/run',json={'plan_id':preview.json()['plan_id'],'approved':True})
            self.assertEqual(result.status_code,409)
        self.assertEqual(self.calls,[])

    def test_short_protected_query_survives_actual_get_storage_and_reuse(self):
        from ap_eye.ops.server import create_app
        from ap_eye.evidence import capture_context
        from ap_eye.evidence_reuse import assess_reuse
        from ap_eye.query_evidence import QueryKeys
        from ap_eye.targets import parse_config
        environment = {'AP_EYE_QUERY_EVIDENCE_KEYS':json.dumps({'fixture':'71'*32}),
                       'AP_EYE_QUERY_EVIDENCE_ACTIVE':'fixture'}
        with patch.dict(os.environ, environment):
            self.app = create_app(DSN)
        self.app.state.artex_runs.runtime_factory = RuntimeFixture
        self.admin = self.login('root')
        self.config['apis'][0]['query'] = {'page':'1'}
        self.config['apis'][0]['objects'][0].update(id=10, policy={'owner':'10','visibility':'private','allowed_readers':['10']})
        self.config['accounts'][0]['principal'] = '10'
        self.target_body['data'].update(id=10, creatorId=10)
        preview = self.admin.post('/api/scans/preview', json={'config':self.config,'engine':'artex','max_llm_calls':7}).json()
        self.assertEqual(preview['execution']['scanner'], 'artex')
        self.assertEqual(preview['max_llm_calls'], 7)
        self.assertEqual(preview['target'], self.config['base_url'])
        self.assertTrue(any('짧은 보호 쿼리(page)' in message for message in preview['warnings']))
        saved = self.wait(self.start())['payload']['result']
        self.assertEqual(saved['execution']['runtime_version'], 'artex/2')
        self.assertEqual(self.calls, ['/notes/10?page=1', '/notes/10?page=1'])
        self.assertEqual(saved['context']['target']['origin'], self.config['base_url'])
        row = saved['findings'][0]['evidence'][0]
        self.assertEqual((row['record_id'], row['owner']), (10,10))
        decision = assess_reuse(saved, expected_context=capture_context(parse_config(self.config),
            redact=lambda v:v, query_keys=QueryKeys.from_environment(environment)), api_key='notes',object_id=10,
            owner_account='writer',reader_account='reader',require_roles=False,require_verified_identity=False,
            required_types={'record_id':['integer'],'owner':['integer']})
        self.assertTrue(decision['compatible'], decision)
        self.assertIsNone(decision['verdict'])
        with connect(DSN) as conn:
            plans = conn.execute("SELECT payload FROM ops_records WHERE kind='scan_plan'").fetchall()
        self.assertTrue(all('config' not in p['payload'] for p in plans))
        self.assertNotIn('page=1', json.dumps(saved))

    def test_expired_artex_plan_reference_cleanup_keeps_current_and_final_records(self):
        from ap_eye.ops.operations import put
        with connect(DSN) as conn:
            user = {'username':'root'}
            old = put(conn,'scan_plan',user,{'query_plan_in_memory':True,'engine':'artex'})
            current = put(conn,'scan_plan',user,{'query_plan_in_memory':True,'engine':'artex'})
            history = put(conn,'scan_judgment',user,{'query_plan_in_memory':True})
            conn.execute("UPDATE ops_records SET at=now()-interval '11 minutes' WHERE id=ANY(%s)",([old,history],))
        self.assertEqual(self.admin.post('/api/scans/preview',json={'config':self.config,'engine':'artex'}).status_code,200)
        with connect(DSN) as conn:
            ids = {r['id'] for r in conn.execute('SELECT id FROM ops_records')}
        self.assertNotIn(old,ids)
        self.assertTrue({current,history} <= ids)

    def test_cancel_partial_idempotent_and_role_checked(self):
        RuntimeFixture.mode = 'partial'
        run_id = self.start()
        self.wait(run_id, terminal=False)
        for username in ('view', 'ana'):
            self.assertEqual(self.login(username).post(f'/api/scans/{run_id}/cancel', json={}).status_code, 403)
        for _ in range(2):
            self.assertEqual(self.admin.post(f'/api/scans/{run_id}/cancel', json={}).status_code, 200)
        value = self.wait(run_id)['payload']
        self.assertEqual(value['status'], 'cancelled')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(value['result']['findings'][0]['evidence']), 1)
        self.assertEqual(value['result']['findings'][0]['verdict'], '보류')
        self.assertIsNotNone(value['cancel_requested_at'])
        self.assertIsNone(value['usage']['output_tokens'])

    def test_deadline_keeps_partial_evidence(self):
        RuntimeFixture.mode = 'partial'
        self.config['max_duration_seconds'] = 1
        run_id = self.start()
        self.assertEqual(self.wait(run_id)['payload']['status'], 'timed_out')
        self.assertEqual(len(self.calls), 1)

    def test_service_shutdown_is_not_attributed_to_operator(self):
        RuntimeFixture.mode = 'partial'
        run_id = self.start()
        self.wait(run_id, terminal=False)
        self.app.state.artex_runs.close()
        payload = self.wait(run_id)['payload']
        self.assertEqual(payload['status'], 'interrupted')
        self.assertEqual(payload['stop_reason'], 'service_shutdown')
        self.assertIsNone(payload['cancel_requested_at'])
        self.assertEqual(len(self.calls), 1)

    def test_runtime_failure_keeps_observed_evidence_and_sanitizes_error(self):
        RuntimeFixture.mode = 'fail'
        value = self.wait(self.start())
        self.assertEqual(value['payload']['status'], 'failed')
        self.assertEqual(len(value['payload']['result']['findings'][0]['evidence']), 1)
        self.assertNotIn('private-upstream-details', json.dumps(value))

    def assert_early_exit(self, mode, expected_status, reason, requests=1):
        RuntimeFixture.mode = mode
        self.config['max_duration_seconds'] = 180
        value = self.wait(self.start())  # Six seconds, far shorter than the approved deadline.
        payload = value['payload']
        runtime = RuntimeFixture.instances[0]
        self.assertGreater(runtime.deadline - time.time(), 160)
        self.assertEqual(payload['status'], expected_status)
        self.assertEqual(payload['stop_reason'], reason)
        if mode.startswith('task_'):
            self.assertEqual(payload['task_status'], mode.split('_')[1])
        elif mode.startswith('worker_'):
            self.assertEqual(payload['worker_status'], mode.split('_')[1])
        self.assertTrue(payload['termination_confirmed'])
        self.assertEqual(runtime.close_calls, 1)
        self.assertEqual(runtime.after_stop, 409)
        self.assertEqual(payload['result']['requests_sent'], requests)
        self.assertEqual(len(self.calls), requests)
        finding = payload['result']['findings'][0]
        self.assertEqual(len(finding['evidence']), requests)
        self.assertEqual(finding['verdict'], '보류' if requests < 2 else 'BOLA')
        self.assertIsNotNone(payload['result']['execution']['completed_at'])
        self.assertEqual(payload['result']['evidence_digest'], evidence_digest(payload['result']))
        self.assertEqual(len(value['policies']), 1)
        self.assertEqual(len(value['judgments']), 1)
        with connect(DSN) as conn:
            saved = conn.execute('SELECT payload FROM ops_records WHERE id=%s', (payload['evidence_ref'],)).fetchone()
            self.assertEqual(saved['payload'], payload['result'])
            self.assertFalse(self.app.state.artex_runs.busy(conn))
        self.assertNotIn('private-upstream-details', json.dumps(value))
        # Termination frees the admission slot without deleting the previous evidence.
        self.calls.clear()
        RuntimeFixture.mode = 'complete'
        self.assertEqual(self.wait(self.start())['payload']['status'], 'completed')
        self.assertEqual(self.admin.get('/api/scans/' + value['id']).json()['payload']['result'], payload['result'])

    def test_task_failure_finalizes_partial_before_deadline(self):
        self.assert_early_exit('task_failed', 'failed', 'artex_task_failed')

    def test_task_failure_without_observations_is_hold(self):
        self.assert_early_exit('task_failed_empty', 'failed', 'artex_task_failed', requests=0)

    def test_task_done_with_only_one_account_is_incomplete(self):
        self.assert_early_exit('task_done', 'failed', 'artex_ended_before_required_observations')

    def test_worker_failure_while_parent_running_finalizes_partial(self):
        self.assert_early_exit('worker_failed', 'failed', 'artex_worker_failed')

    def test_worker_done_while_parent_running_does_not_wait_for_deadline(self):
        self.assert_early_exit('worker_done', 'failed', 'artex_ended_before_required_observations')

    def test_native_timeout_keeps_partial_evidence(self):
        self.assert_early_exit('task_timeout', 'timed_out', 'artex_task_timeout')

    def test_unexpected_native_pause_is_not_operator_cancel(self):
        self.assert_early_exit('task_paused', 'failed', 'artex_task_paused')

    def test_task_status_read_failure_still_cleans_and_saves_partial(self):
        self.assert_early_exit('status_read_failure', 'failed', 'runtime_or_evidence_failure')

    def test_task_done_with_all_observations_is_complete(self):
        self.assert_early_exit('task_done_complete', 'completed', 'required_observations_collected', requests=2)

    def test_worker_failure_after_all_observations_is_complete(self):
        self.assert_early_exit('worker_failed_complete', 'completed', 'required_observations_collected', requests=2)

    def test_task_failure_after_all_observations_is_complete(self):
        self.assert_early_exit('task_failed_complete', 'completed', 'required_observations_collected', requests=2)

    def test_native_timeout_after_all_observations_is_complete(self):
        self.assert_early_exit('task_timeout_complete', 'completed', 'required_observations_collected', requests=2)

    def test_native_pause_after_all_observations_is_complete(self):
        self.assert_early_exit('task_paused_complete', 'completed', 'required_observations_collected', requests=2)

    def test_runtime_polling_is_two_seconds_apart(self):
        RuntimeFixture.mode = 'task_done'
        self.wait(self.start())
        times = RuntimeFixture.instances[0].snapshot_times
        self.assertEqual(len(times), 2)
        self.assertGreaterEqual(times[1] - times[0], 2.0)

    def test_operator_cancellation_still_wins_over_collected_observations(self):
        RuntimeFixture.mode = 'cancel_complete'
        payload = self.wait(self.start())['payload']
        self.assertEqual((payload['status'], payload['stop_reason']), ('cancelled', 'operator_cancelled'))
        self.assertEqual(payload['result']['requests_sent'], 2)
        self.assertTrue(payload['termination_confirmed'])

    def test_host_deadline_still_wins_over_collected_observations(self):
        RuntimeFixture.mode = 'host_timeout_complete'
        self.config['max_duration_seconds'] = 1
        payload = self.wait(self.start())['payload']
        self.assertEqual((payload['status'], payload['stop_reason']), ('timed_out', 'time_budget_exceeded'))
        self.assertEqual(payload['result']['requests_sent'], 2)
        self.assertTrue(payload['termination_confirmed'])

    def test_completion_between_runtime_polls_does_not_wait_two_seconds(self):
        RuntimeFixture.mode = 'partial'
        run_id = self.start()
        self.wait(run_id, terminal=False)
        runtime = RuntimeFixture.instances[0]
        until = time.monotonic() + 2
        while not runtime.snapshots and time.monotonic() < until:
            time.sleep(.01)
        self.assertEqual(runtime.snapshots, 1)
        started = time.monotonic()
        runtime.broker.execute(runtime.selections[-1])
        self.assertEqual(self.wait(run_id)['payload']['status'], 'completed')
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(runtime.snapshots, 1)

    def test_cancellation_between_runtime_polls_is_prompt(self):
        RuntimeFixture.mode = 'partial'
        run_id = self.start()
        self.wait(run_id, terminal=False)
        started = time.monotonic()
        self.admin.post(f'/api/scans/{run_id}/cancel', json={})
        self.assertEqual(self.wait(run_id)['payload']['status'], 'cancelled')
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertLessEqual(RuntimeFixture.instances[0].snapshots, 1)

    def test_early_exit_without_cleanup_confirmation_still_blocks_next_run(self):
        RuntimeFixture.mode, RuntimeFixture.confirmed = 'task_done', False
        self.config['max_duration_seconds'] = 180
        payload = self.wait(self.start())['payload']
        self.assertEqual(payload['status'], 'termination_unconfirmed')
        self.assertEqual(payload['stop_reason'], 'artex_ended_before_required_observations')
        self.assertEqual(payload['result']['requests_sent'], 1)
        self.assertEqual(RuntimeFixture.instances[0].after_stop, 409)
        with connect(DSN) as conn:
            self.assertTrue(self.app.state.artex_runs.busy(conn))

    def test_unconfirmed_termination_blocks_new_run_and_recovery_preserves_budget(self):
        RuntimeFixture.confirmed = False
        run_id = self.start()
        value = self.wait(run_id)['payload']
        self.assertEqual(value['status'], 'termination_unconfirmed')
        plan = self.admin.post('/api/scans/preview', json={'config': self.config, 'engine': 'artex'}).json()
        self.assertEqual(self.admin.post('/api/scans/run', json={'plan_id': plan['plan_id'], 'approved': True}).status_code, 409)
        RuntimeFixture.confirmed = True
        self.app.state.artex_runs.recover()
        recovered = self.admin.get('/api/scans/' + run_id).json()['payload']
        self.assertEqual(recovered['status'], 'interrupted')
        self.assertEqual(recovered['usage'], value['usage'])
        self.assertEqual(recovered['result'], value['result'])
        self.assertEqual(len(self.calls), 2)

    def test_rejudgment_appends_hold_without_target_requests_or_identity_promotion(self):
        self.config['apis'][0]['query'] = {}
        run_id = self.start()
        original = self.wait(run_id)
        body = {'historical_config': self.config, 'policy_id': 'fixture', 'policy_version': 1,
                'source_ref': 'operator:fixture', 'adopt': False}
        self.assertEqual(self.admin.post(f'/api/scans/{run_id}/judgments', json=body).status_code, 400)
        body['adopt'] = True
        response = self.admin.post(f'/api/scans/{run_id}/judgments', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        findings = response.json()['payload']['findings']
        self.assertEqual(findings[0]['verdict'], '보류')
        self.assertEqual(findings[0]['reuse']['reasons'], ['identity_not_verified'])
        after = self.admin.get('/api/scans/' + run_id).json()
        self.assertEqual(len(after['judgments']), 2)
        self.assertEqual(len(after['policies']), 2)
        self.assertEqual(after['payload']['result'], original['payload']['result'])
        self.assertEqual(len(self.calls), 2)
        body['historical_config'] = deepcopy(self.config)
        body['source_ref'] = 'changed-source-same-version'
        self.assertEqual(self.admin.post(f'/api/scans/{run_id}/judgments', json=body).status_code, 409)
        self.assertEqual(len(self.admin.get('/api/scans/' + run_id).json()['judgments']), 2)

    def test_duplicate_and_unapproved_worker_selections_do_not_add_gets(self):
        RuntimeFixture.mode = 'partial'
        run_id = self.start()
        self.wait(run_id, terminal=False)
        runtime = RuntimeFixture.instances[0]
        self.assertEqual(runtime.broker.execute(runtime.selections[0]), runtime.first)
        self.assertEqual(runtime.broker.execute({**runtime.selections[0], 'account': 'unapproved'})[0], 403)
        self.assertEqual(runtime.broker.execute({**runtime.selections[0], 'url': 'http://unapproved'})[0], 400)
        self.assertEqual(len(self.calls), 1)
        self.admin.post(f'/api/scans/{run_id}/cancel', json={})
        self.wait(run_id)

    def test_recovery_freezes_last_partial_without_recreating_runtime(self):
        run_id = self.start()
        original = self.wait(run_id)['payload']
        with connect(DSN) as conn:
            conn.execute("DELETE FROM ops_records WHERE kind IN ('scan_evidence','scan_policy','scan_judgment')")
            partial = deepcopy(original)
            for key in ('evidence_ref', 'policy_ref', 'judgment_ref'):
                partial.pop(key)
            partial.update(status='running', termination_confirmed=False, termination_checked_at=None)
            partial['result']['findings'][0]['evidence'].pop()
            partial['result']['findings'][0].update(verdict='보류', reason='계정 대조 근거 부족')
            partial['result']['execution']['completed_at'] = None
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(partial), run_id))
        self.app.state.artex_runs.recover()
        after = self.admin.get('/api/scans/' + run_id).json()
        self.assertEqual(after['payload']['status'], 'interrupted')
        self.assertEqual(len(after['judgments']), 1)
        self.assertEqual(len(RuntimeFixture.instances), 1)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(after['payload']['result']['evidence_digest'], evidence_digest(after['payload']['result']))

    def test_second_service_cannot_recover_another_live_services_runs(self):
        from ap_eye.ops.artex_runs import RunManager
        self.app.state.artex_runs.recover()
        other = RunManager(DSN, runtime_factory=RuntimeFixture)
        with self.assertRaises(RuntimeError):
            other.recover()
        self.assertEqual(RuntimeFixture.recovered, [])

    def test_no_approval_and_wrong_actor_make_no_requests(self):
        self.assertEqual(self.login('ana').post('/api/scans/preview', json={'config': self.config, 'engine': 'artex'}).status_code, 403)
        plan = self.admin.post('/api/scans/preview', json={'config': self.config, 'engine': 'artex'}).json()
        self.assertEqual(self.admin.post('/api/scans/run', json={'plan_id': plan['plan_id'], 'approved': False}).status_code, 400)
        self.assertEqual(self.calls, [])


class ModelLeaseTests(unittest.TestCase):
    def test_stale_controller_and_deadline_cannot_admit_or_reset_budget(self):
        import tempfile
        from pathlib import Path
        from ap_eye.scanner.artex_model import LeasedBudget
        with tempfile.TemporaryDirectory() as directory:
            budget = LeasedBudget(Path(directory) / 'budget.sqlite3')
            run_id = 'a' * 24
            budget.arm(run_id, 1)
            for lease in ({'deadline': 99, 'heartbeat': 100}, {'deadline': 200, 'heartbeat': 89}):
                with patch('ap_eye.scanner.artex_model.Path.read_text', return_value=json.dumps(lease)), patch('ap_eye.scanner.artex_model.time.time', return_value=100):
                    self.assertEqual(budget.admit(), (False, 'llm_run_not_active'))
            with patch('ap_eye.scanner.artex_model.Path.read_text', return_value='{"deadline":200,"heartbeat":100}'), patch('ap_eye.scanner.artex_model.time.time', return_value=100):
                self.assertTrue(budget.admit()[0])
                self.assertEqual(budget.admit(), (False, 'llm_call_budget_exceeded'))
            with self.assertRaises(ValueError):
                budget.arm(run_id, 1)
            self.assertEqual(budget.snapshot(run_id)['admitted_calls'], 1)
