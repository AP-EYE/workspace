"""Queue, revision, persistence and authenticated API integration in a separate DB."""
from copy import deepcopy
import threading
import unittest
from unittest.mock import patch

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.ops import auth, stage2_jobs as jobs
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests import test_ops
from ap_eye.tests.test_stage2_azure import CONFIG as AZURE_CONFIG, hold_without_evidence
from ap_eye.tests.test_stage2_abstention import SOURCES, SequenceBackend, changed_authorization_ref
from ap_eye.tests.test_stage2_connector import Backend, CONFIG, FIRST, response
from ap_eye.screening.ownership import Ownership


@unittest.skipUnless(database_up(), 'separate PostgreSQL test DB required')
class Stage2JobTests(unittest.TestCase):
    setUp = test_ops.OpsServerTests.setUp
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def test_azure_job_uses_local_session_lookup_even_with_mcp_enabled(self):
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='1'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=AZURE_CONFIG)
            backend = Backend(text=hold_without_evidence())
            with (patch('ap_eye.ops.mcp_context.enrich') as mcp,
                  patch('ap_eye.ops.session_context.enrich',
                        side_effect=lambda prepared, _, *, ownership, evidence_config: prepared) as direct):
                self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))
                direct.assert_called_once()
                self.assertEqual(direct.call_args.kwargs, {'ownership': None, 'evidence_config': ()})
                mcp.assert_not_called()
            saved = jobs.current(conn, 'case-176', payload)
            self.assertEqual((saved['state'], saved['result']['transfer_policy']), ('completed', 'categorical_summary'))
            self.assertEqual(saved['result']['analysis']['decision'], '보류')

    def test_worker_uses_enqueued_ownership_snapshot_for_session_summary(self):
        reviewed = Ownership({'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': True}}})
        provenance = {'source': 'saved', 'version': 'ownership:v1', 'revision': reviewed.revision}
        class ChangedActive:
            def resolve(self, conn):
                raise AssertionError('worker must not read the current ownership policy')
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='0'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            payload['ownership'] = provenance
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=AZURE_CONFIG, ownership=reviewed)
            def enriched(prepared, request_id, *, ownership, evidence_config):
                self.assertEqual(evidence_config, (reviewed.revision[:12],))
                self.assertEqual((ownership.revision, ownership.to_dict()),
                                 (reviewed.revision, reviewed.to_dict()))
                return prepared
            with patch('ap_eye.ops.session_context.enrich', side_effect=enriched) as direct:
                self.assertTrue(jobs.process_one(conn, 'observed', backend=Backend(text=hold_without_evidence()),
                                                 ownership=ChangedActive()))
                direct.assert_called_once()

    def test_mapping_failure_is_terminal_without_model_or_false_empty_result(self):
        from ap_eye.collector.exact_search import CollectionError
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='0'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            backend = Backend()
            with patch('ap_eye.ops.session_context.enrich', side_effect=CollectionError('unsupported exact mapping')):
                jobs.process_one(conn, 'observed', backend=backend)
            saved = jobs.current(conn, 'case-176', payload)
            self.assertEqual((saved['state'], saved['reason']), ('failed', 'session_collection_failed'))
            self.assertEqual(backend.calls, [])

    def test_mcp_failure_is_visible_without_direct_query_or_final_model_fallback(self):
        from ap_eye.ops.mcp_context import MCPContextError
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='1'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            def missing(prepared, anchor, config, trace, *, ownership, evidence_config):
                self.assertIsNone(ownership)
                self.assertEqual(evidence_config, ())
                trace.update(status='mcp_empty', context_model_calls=1)
                raise MCPContextError('mcp_empty')
            backend = Backend()
            with patch('ap_eye.ops.mcp_context.enrich', side_effect=missing), patch('ap_eye.ops.session_context.enrich') as direct:
                jobs.process_one(conn, 'observed', backend=backend)
                direct.assert_not_called()
            saved = jobs.current(conn, 'case-176', payload)
            self.assertEqual((saved['state'], saved['reason']), ('failed', 'mcp_empty'))
            self.assertEqual(saved['mcp']['context_model_calls'], 1)
            self.assertEqual(backend.calls, [])

    def test_mcp_trace_is_saved_before_final_generation_and_retried_on_new_attempt(self):
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='1'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            def enriched(prepared, anchor, config, trace, *, ownership, evidence_config):
                self.assertIsNone(ownership)
                self.assertEqual(evidence_config, ())
                trace.update(status='ok', context_model_calls=1)
                return {**prepared, 'schema_version': 'ap-eye.stage2-input/2',
                        'session': {'schema_version': 'ap-eye.session-summary/1', 'events': []}}
            class Observing(Backend):
                def generate(inner, system, user):
                    with connect(DSN) as other:
                        saved = jobs.current(other, 'case-176', payload)
                        self.assertEqual(saved['mcp']['status'], 'ok')
                        self.assertEqual(saved['state'], 'running')
                    return super().generate(system, user)
            with patch('ap_eye.ops.mcp_context.enrich', side_effect=enriched) as read:
                jobs.process_one(conn, 'observed', backend=Observing())
                self.assertEqual(jobs.current(conn, 'case-176', payload)['state'], 'completed')
                jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG, retry=True)
                jobs.process_one(conn, 'observed', backend=Backend())
                self.assertEqual(read.call_count, 2)

    def test_source_changed_during_session_lookup_supersedes_each_outcome(self):
        from ap_eye.collector.exact_search import CollectionError
        cases = (
            ('success', None, None),
            ('collection', CollectionError(), 'session_collection_failed'),
            ('waiting', LookupError(), 'session_waiting'),
            ('invalid', ValueError(), 'session_invalid'),
        )
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1', AP_EYE_ES_MCP='0'):
            for key, error, reason in cases:
                with self.subTest(outcome=key):
                    payload = self.seed(conn, key)
                    payload['anchor_request_id'] = 'a' * 32
                    conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), key))
                    jobs.enqueue(conn, key, payload, 'ana', config=CONFIG)

                    def change_source(prepared, *args, key=key, error=error, **kwargs):
                        with connect(DSN) as other:
                            other.execute('UPDATE ops_records SET payload=payload || %s WHERE id=%s',
                                          (Jsonb({'input_digest': 'changed'}), key))
                        if error is not None:
                            raise error
                        return prepared

                    backend = Backend()
                    with patch('ap_eye.ops.session_context.enrich', side_effect=change_source):
                        self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))
                    saved = jobs._rows(conn, key)[0]['payload']
                    self.assertEqual((saved['state'], saved['reason']), ('superseded', reason))
                    self.assertEqual(backend.calls, [])

    def test_es_lag_requeues_without_model_call_then_enriches_once(self):
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'a' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            initial = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            backend = Backend()
            progress = self.app.state.progress
            viewer = {'role': 'viewer'}

            def delayed(*args, **kwargs):
                self.assertEqual(progress.snapshot(viewer)[0]['steps'], {'session': 'running'})
                raise LookupError

            with (patch('ap_eye.ops.session_context.enrich', side_effect=delayed),
                  patch.object(jobs, 'time', return_value=100)):
                self.assertTrue(jobs.process_one(conn, 'observed', backend=backend, progress=progress))
                self.assertFalse(jobs.process_one(conn, 'observed', backend=backend))
            self.assertEqual(progress.snapshot(viewer)[0]['steps'], {'session': 'waiting'})
            self.assertEqual(jobs._rows(conn, 'case-176')[0]['payload']['retry_after'], 105)
            self.assertEqual(backend.calls, [])
            self.assertEqual(jobs.current(conn, 'case-176', payload)['reason'], 'session_waiting')
            conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s", (Jsonb({'retry_after': 0}), initial['id']))
            def enriched(prepared, request_id, *, ownership, evidence_config):
                self.assertEqual(request_id, 'a' * 32)
                self.assertIsNone(ownership)
                self.assertEqual(evidence_config, ())
                return {**prepared, 'schema_version': 'ap-eye.stage2-input/2',
                        'session': {'schema_version': 'ap-eye.session-summary/1', 'events': []}}
            with patch('ap_eye.ops.session_context.enrich', side_effect=enriched):
                jobs.process_one(conn, 'observed', backend=backend)
            saved = jobs.current(conn, 'case-176', payload)
            self.assertEqual((saved['state'], len(backend.calls)), ('completed', 1))
            self.assertIn('session', saved)
            self.assertEqual(jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)['id'], initial['id'])

    def test_es_deadline_fails_without_model_fallback(self):
        with connect(DSN) as conn, patch.dict('os.environ', AP_EYE_SESSION_ENRICHMENT='1'):
            payload = self.seed(conn)
            payload['anchor_request_id'] = 'b' * 32
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            job = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id=%s", (Jsonb({'session_deadline': 0}), job['id']))
            backend = Backend()
            with patch('ap_eye.ops.session_context.enrich', side_effect=OSError):
                jobs.process_one(conn, 'observed', backend=backend)
            self.assertEqual(jobs.current(conn, 'case-176', payload)['reason'], 'session_unavailable')
            self.assertEqual(backend.calls, [])

    def seed(self, conn, key='case-176', result=None, environment='observed'):
        batch = 'traffic-' + key
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'traffic','ana',%s) ON CONFLICT DO NOTHING",
                     (batch, Jsonb({'confirmed_real': True, 'source_name': 'queue-fixture', 'environment': environment})))
        payload = {'result': deepcopy(result or FIRST), 'rule_result': deepcopy(result or FIRST), 'input_digest': 'input1', 'rules_digest': 'rules1',
                   'batch_id': batch, 'environment': environment, 'state': 'open'}
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis','ana',%s)", (key, Jsonb(payload)))
        return payload

    def test_duplicate_import_and_concurrent_retry_do_not_duplicate_call(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            first = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            self.assertEqual(jobs.enqueue(conn, 'case-176', payload, 'ana', retry=True, config=CONFIG)['id'], first['id'])
            backend = Backend()
            self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))
            self.assertFalse(jobs.process_one(conn, 'observed', backend=backend))
            result = jobs.current(conn, 'case-176', payload)
            self.assertEqual((result['state'], result['model_calls'], len(backend.calls)), ('completed', 1, 1))
            self.assertEqual(result['model_call_telemetry'][0]['outcome'], 'accepted')
            self.assertGreaterEqual(result['worker_elapsed_seconds'], result['analysis_elapsed_seconds'])
        with connect(DSN) as conn:
            self.assertEqual(jobs.current(conn, 'case-176', payload)['result']['analysis']['decision'], '보류')

    def test_three_way_gate_is_persisted_and_disagreement_is_held(self):
        repeated = {**CONFIG, 'decision_repetitions': 3}
        with connect(DSN) as conn:
            accepted_payload = self.seed(conn, key='case-accepted')
            jobs.enqueue(conn, 'case-accepted', accepted_payload, 'ana', config=repeated, evidence=SOURCES)
            jobs.process_one(conn, 'observed', backend=SequenceBackend(*[response('정상')] * 3))
            accepted = jobs.current(conn, 'case-accepted', accepted_payload)
            self.assertEqual((accepted['state'], accepted['model_calls'], accepted['result']['analysis']['decision']),
                             ('completed', 3, '정상'))
            self.assertEqual(accepted['decision_gate']['outcome'], 'accepted')

            held_payload = self.seed(conn, key='case-held')
            jobs.enqueue(conn, 'case-held', held_payload, 'ana', config=repeated, evidence=SOURCES)
            replies = SequenceBackend(response('정상'), changed_authorization_ref(), response('정상'))
            jobs.process_one(conn, 'observed', backend=replies)
            held = jobs.current(conn, 'case-held', held_payload)
            self.assertEqual((held['state'], held['reason'], held['result']['status'],
                              held['result']['error_code'], held['result']['analysis']),
                             ('held', 'decision_disagreement', 'skipped', 'decision_disagreement', None))
            self.assertEqual(held['decision_gate']['outcome'], 'disagreement')

    def test_terminal_retry_preserves_previous_result(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            jobs.process_one(conn, 'observed', backend=Backend(text='{'))
            self.assertEqual(jobs.current(conn, 'case-176', payload)['state'], 'failed')
            jobs.enqueue(conn, 'case-176', payload, 'ana', retry=True, config=CONFIG)
            jobs.process_one(conn, 'observed', backend=Backend())
            self.assertEqual([r['payload']['state'] for r in jobs._rows(conn, 'case-176')], ['completed', 'failed'])

    def test_input_preparation_failure_is_idempotent_and_can_be_retried(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            invalid_evidence = [{'text': 'incomplete evidence fixture'}]
            failed = jobs.enqueue(conn, 'case-176', payload, 'ana', evidence=invalid_evidence, config=CONFIG)
            self.assertEqual((failed['state'], failed['reason'], failed['model_calls']), ('failed', 'invalid_input', 0))
            duplicate = jobs.enqueue(conn, 'case-176', payload, 'ana', evidence=invalid_evidence, config=CONFIG)
            self.assertEqual(duplicate['id'], failed['id'])
            self.assertIsNone(jobs._rows(conn, 'case-176')[0]['payload']['input'])
            self.assertFalse(jobs.process_one(conn, 'observed', backend=Backend()))
            queued = jobs.enqueue(conn, 'case-176', payload, 'ana', retry=True, config=CONFIG)
            self.assertEqual((queued['attempt'], queued['state']), (2, 'pending'))
            self.assertEqual([r['id'] for r in jobs._rows(conn, 'case-176')], [queued['id'], failed['id']])

    def test_analyzer_revision_invalidates_reuse_and_preserves_validation_location(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            jobs.process_one(conn, 'observed', backend=Backend(text='{'))
            first = jobs.current(conn, 'case-176', payload)
            self.assertEqual(first['validation_error'], {'code': 'invalid_stage2_json', 'path': '$'})
            with patch.object(jobs, 'ANALYZER_VERSION', 'test-next-analyzer'):
                second = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            self.assertEqual(second['attempt'], 2)
            self.assertNotEqual(first['id'], second['id'])
            self.assertEqual(jobs._rows(conn, 'case-176')[1]['payload']['result'], first['result'])

    def test_old_completion_does_not_hide_new_config_attempt(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            class NewConfig(Backend):
                def generate(self, system, user):
                    with connect(DSN) as other:
                        jobs.enqueue(other, 'case-176', payload, 'ana', retry=True,
                                     config={**CONFIG, 'model': 'next-model'})
                    return super().generate(system, user)
            jobs.process_one(conn, 'observed', backend=NewConfig())
            current = jobs.current(conn, 'case-176', payload)
            self.assertEqual((current['attempt'], current['state']), (2, 'pending'))

    def test_changed_input_supersedes_old_pending_work(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            old = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            payload['input_digest'] = 'input2'
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            backend = Backend()
            jobs.process_one(conn, 'observed', backend=backend)
            jobs.process_one(conn, 'observed', backend=backend)
            self.assertEqual(len(backend.calls), 1)
            old_state = conn.execute('SELECT payload FROM ops_records WHERE id=%s', (old['id'],)).fetchone()['payload']['state']
            self.assertEqual(old_state, 'superseded')

    def test_input_changed_during_generation_is_not_published_as_current(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            class Changing(Backend):
                def generate(self, system, user):
                    with connect(DSN) as other:
                        other.execute("UPDATE ops_records SET payload=payload || %s WHERE id='case-176'",
                                      (Jsonb({'input_digest': 'new-input'}),))
                    return super().generate(system, user)
            jobs.process_one(conn, 'observed', backend=Changing())
            updated = conn.execute("SELECT payload FROM ops_records WHERE id='case-176'").fetchone()['payload']
            self.assertIsNone(jobs.current(conn, 'case-176', updated))
            self.assertEqual(jobs._rows(conn, 'case-176')[0]['payload']['state'], 'superseded')

    def test_recovery_marks_interrupted_and_keeps_pending(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            job = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            conn.execute('UPDATE ops_records SET payload=payload || %s WHERE id=%s', (Jsonb({'state': 'running'}), job['id']))
            jobs.recover(conn, 'observed')
            self.assertEqual(jobs.current(conn, 'case-176', payload)['state'], 'interrupted')
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG, retry=True)
            jobs.recover(conn, 'observed')
            self.assertEqual(jobs.current(conn, 'case-176', payload)['state'], 'pending')

    def test_retry_preserves_reviewed_sources_but_new_input_does_not_inherit_them(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            sources = [{'ref': 'ev:authorization:1', 'kind': 'authorization',
                        'text': 'Independent intended-read specification.', 'source_ref': 'reviewed:revision1'}]
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG, evidence=sources)
            job = jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG, retry=True)
            self.assertEqual(len(jobs._rows(conn, 'case-176')[0]['payload']['input']['evidence']), 2)
            self.assertEqual(job['attempt'], 1)
            payload['input_digest'] = 'different-evidence-revision'
            conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), 'case-176'))
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
            self.assertEqual(len(jobs._rows(conn, 'case-176')[0]['payload']['input']['evidence']), 1)

    def test_worker_resumes_pending_and_stops(self):
        with connect(DSN) as conn:
            payload = self.seed(conn)
            jobs.enqueue(conn, 'case-176', payload, 'ana', config=CONFIG)
        stopped, generated = threading.Event(), threading.Event()
        class Observed(Backend):
            def generate(self, system, user):
                generated.set()
                return super().generate(system, user)
        worker = threading.Thread(target=jobs.run_worker, args=(DSN, stopped), kwargs={'backend': Observed(), 'interval': .01})
        worker.start()
        try:
            self.assertTrue(generated.wait(5))
        finally:
            stopped.set(); worker.join(5)
        self.assertFalse(worker.is_alive())
        with connect(DSN) as conn:
            self.assertEqual(jobs.current(conn, 'case-176', payload)['state'], 'completed')

    def test_only_a_rule_and_ml_clear_does_not_call_model(self):
        # Rule/ML OR routing: two valid clears are skipped, even without a verified window; a missing or
        # disabled branch is held without a model call.
        clear = {'status': 'ok', 'analyzer': 'ml_screening', 'version': '1', 'anomalous': False, 'score': .1, 'threshold': .5}
        with connect(DSN) as conn:
            payload = self.seed(conn, 'normal', {'status': 'ok', 'decision': 'normal'})
            payload.update(ml_result=clear, window_verified=False)
            self.assertEqual(jobs.enqueue(conn, 'normal', payload, 'ana', config=CONFIG)['state'], 'skipped')
            self.assertFalse(jobs.process_one(conn, 'observed', backend=Backend()))
            for key, result in [('no-ml', {'status': 'ok', 'decision': 'normal'}), ('disabled', {'status': 'disabled'})]:
                payload = self.seed(conn, key, result)
                held = jobs.enqueue(conn, key, payload, 'ana', config=CONFIG)
                self.assertEqual((held['state'], held['first_stage_state'], held['model_calls']), ('held', 'insufficient', 0))

    def test_api_roles_unknown_id_and_environment_boundary(self):
        with connect(DSN) as conn:
            self.seed(conn)
            self.seed(conn, 'test-only', environment='test')
        endpoint = '/api/results/case-176/stage2'
        self.assertEqual(self.client().get(endpoint).status_code, 401)
        viewer = self.login('view')
        self.assertEqual(viewer.get(endpoint).status_code, 200)
        self.assertEqual(viewer.post(endpoint, json={}).status_code, 403)
        analyst = self.login('ana')
        self.assertEqual(analyst.get('/api/results/test-only/stage2').status_code, 404)
        self.assertEqual(analyst.post('/api/results/unknown/stage2', json={}).status_code, 404)
        self.assertEqual(analyst.post(endpoint, json={'evidence': []}).status_code, 422)
        accepted = analyst.post(endpoint, json={})
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(accepted.json()['ownership'], {'source': 'none'})
        self.assertEqual(accepted.json()['id'], analyst.post(endpoint, json={}).json()['id'])


if __name__ == '__main__':
    unittest.main()
