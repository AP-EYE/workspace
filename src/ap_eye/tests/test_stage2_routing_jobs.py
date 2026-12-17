"""Sequential rule-then-ML routing into the durable 2nd-stage queue: bounded evidence, signatures, retries, privacy.

The LLM backend is always the injected fake; no local model is contacted. DB tests use the separate
``*_test`` database only (see test_inventory_store.DSN).
"""
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.model.routing import route_first_stage
from ap_eye.model.stage2 import prepare_routed_input
from ap_eye.ops import stage2_jobs as jobs
from ap_eye.screening.ownership import Ownership
from ap_eye.tests import test_ops
from ap_eye.tests.test_first_stage_routing import ML_CLEAR, ML_HIT, RULE_CLEAR, RULE_HIT
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests.test_stage2_connector import Backend, CONFIG, response

SHA = 'a' * 64
UPLOADED = {'model_source': 'uploaded', 'bundle_sha256': SHA, 'detector_name': 'iforest',
            'model_name': 'SECRET-model-name', 'model_id': 'SECRET-model-id', 'pyod_version': '3.6.8'}
LEAKY_ML = {**ML_HIT, 'detail': UPLOADED, 'error': 'Traceback SECRET token=abc', 'api_id': 'GET /secret/{id}'}


def prepared(rule, ml, verified=True):
    return prepare_routed_input(rule, ml, route_first_stage(rule, ml, window_verified=verified))


def texts(value):
    return {item['source_ref']: json.loads(item['text']) for item in value['evidence']}


class RoutedInputTests(unittest.TestCase):
    def test_semif_owner_observation_allowlists_numbers_and_protects_fixed_fields(self):
        from ap_eye.model.stage2 import SEMIF_OBSERVED_KEYS, render_stage2_prompt
        rule = {**RULE_CLEAR, 'observed': {'requests': 1}}
        semif = {'status': 'ok', 'decision': 'suspect', 'alert': True,
                 'signals': {'owner_is_other': {'observed': {'owner_other_ratio': 0.43, 'owner_id': 8675309,
                           'actor': 12345, 'owner_SECRETOWNER': 1, 'source': 17, 'owner_rule_triggered': 0}}},
                 'detail': {'owner_rule_triggered': True}}
        route = route_first_stage(rule, {'status': 'not_run'}, window_verified=True)
        route['semif_owner_hit'] = True
        prepared_input = prepare_routed_input(rule, {'status': 'not_run'}, route, semif=semif)
        prompt = render_stage2_prompt(prepared_input)
        self.assertEqual(SEMIF_OBSERVED_KEYS, frozenset({'owner_other_ratio'}))
        body = next(json.loads(item['text']) for item in prepared_input['evidence']
                    if item.get('source_ref') == 'first-stage-semif')
        self.assertEqual(set(body), {'source', 'owner_rule_triggered', 'owner_other_ratio'})
        self.assertEqual(body, {'source': 'semif', 'owner_rule_triggered': True, 'owner_other_ratio': 0.43})
        rendered = '\\n'.join(prompt) if isinstance(prompt, tuple) else str(prompt)
        for secret in ('owner_id', '8675309', '12345', 'SECRETOWNER'):
            self.assertNotIn(secret, rendered)

    def test_source_signature_survives_jsonb_normalizing_negative_zero(self):
        payload = {'result': {'status': 'ok', 'alert': False},
                   'rule_result': {'status': 'ok', 'alert': False},
                   'ml_result': {**ML_CLEAR, 'score': -0.0}}
        stored = json.loads(json.dumps(payload).replace('"score": -0.0', '"score": 0.0'))
        self.assertEqual(jobs.source_signature(payload), jobs.source_signature(stored))

    def test_source_signature_and_snapshot_are_bound_to_reviewed_ownership(self):
        first = Ownership({'selves': {'GET /me': {'user': '/id'}}})
        second = Ownership({'selves': {'GET /me': {'user': '/user/id'}}})
        payload = {'result': {'status': 'ok'},
                   'ownership': {'source': 'env', 'revision': first.revision}}
        changed = {**payload, 'ownership': {'source': 'env', 'revision': second.revision}}
        self.assertNotEqual(jobs.source_signature(payload), jobs.source_signature(changed))
        snapshot = jobs._ownership_snapshot(None, payload, first, None)
        self.assertEqual(snapshot['provenance'], payload['ownership'])
        self.assertEqual(jobs._snapshot_ownership(snapshot).to_dict(), first.to_dict())
        with self.assertRaises(ValueError):
            jobs._ownership_snapshot(None, payload, second, None)

    def test_historical_analysis_without_provenance_freezes_no_policy(self):
        class Active:
            def resolve_provenance(self, _conn, _expected):
                raise AssertionError('current policy must not be applied to a historical analysis')

        self.assertEqual(jobs._ownership_snapshot(None, {'result': {'status': 'ok'}}, Active(), None),
                         {'provenance': {'source': 'none'}, 'config': None})
        with patch.object(jobs, 'load_ownership_from_env',
                          side_effect=AssertionError('environment policy must not be applied retroactively')):
            self.assertEqual(jobs._ownership_snapshot(
                None, {'result': {'status': 'ok'}}, jobs._FROM_ENV, None),
                {'provenance': {'source': 'none'}, 'config': None})

    def test_rule_and_ml_are_separate_bounded_observations(self):
        value = prepared(RULE_CLEAR, LEAKY_ML)
        self.assertEqual(value['first_stage_state'], 'suspect')
        ml = texts(value)['first-stage-ml']
        self.assertEqual(ml, {'source': 'ml', 'status': 'ok', 'anomalous': True, 'score': 0.9, 'threshold': 0.5,
                              'detector': 'iforest', 'analyzer': 'ml_screening', 'analyzer_version': '1',
                              'model_source': 'uploaded', 'bundle_sha256': SHA})
        raw = json.dumps(value)
        for secret in ('SECRET', 'Traceback', 'token', '/secret', 'pyod'):
            self.assertNotIn(secret, raw)
        # A rule hit short-circuits ML: a stored ML result (or an explicit not_run marker) adds no ML evidence.
        for stored in (ML_CLEAR, ML_HIT, {'status': 'not_run', 'reason': 'rule_hit'}, None):
            hit = prepared(RULE_HIT, stored)
            self.assertEqual({item['source_ref'] for item in hit['evidence']}, {'first-stage-input'}, stored)
            self.assertEqual(texts(hit)['first-stage-input']['source'], 'rule')
        both = prepared(RULE_CLEAR, ML_CLEAR)
        self.assertEqual(both['first_stage_state'], 'normal')
        self.assertFalse(texts(both)['first-stage-ml']['anomalous'])

    def test_unapproved_detector_provenance_and_non_finite_numbers_are_dropped(self):
        ml = {**ML_HIT, 'detail': {'detector_name': 'os.system', 'model_source': 'rm -rf', 'bundle_sha256': 'zz'},
              'version': 'x' * 80}
        body = texts(prepared(RULE_CLEAR, ml))['first-stage-ml']
        self.assertEqual(body, {'source': 'ml', 'status': 'ok', 'anomalous': True, 'score': 0.9, 'threshold': 0.5,
                                'analyzer': 'ml_screening', 'model_source': 'placeholder'})
        bad = prepared(RULE_HIT, {**ML_CLEAR, 'score': float('nan')})
        self.assertEqual(texts(bad), {'first-stage-input': texts(bad)['first-stage-input']})  # no ML numbers at all

    def test_unusable_ml_contributes_only_its_status(self):
        body = texts(prepared(RULE_CLEAR, {'status': 'error', 'error': 'SECRET boom', 'detail': {'x': 1}}))
        self.assertEqual(body['first-stage-ml'], {'source': 'ml', 'status': 'error'})
        self.assertNotIn('first-stage-ml', texts(prepared(RULE_CLEAR, None)))
        self.assertEqual(prepared(RULE_CLEAR, None)['first_stage_state'], 'insufficient')

    def test_both_valid_clears_are_normal_regardless_of_window_metadata(self):
        self.assertEqual(prepared(RULE_CLEAR, ML_CLEAR)['first_stage_state'], 'normal')
        self.assertEqual(prepared(RULE_CLEAR, ML_CLEAR, verified=False)['first_stage_state'], 'normal')

    def test_uninterpretable_rule_status_fails_registration_and_an_ml_hit_cannot_rescue_it(self):
        from ap_eye.model.contract import Stage2ContractError
        for ml in (ML_CLEAR, ML_HIT):
            with self.assertRaises(Stage2ContractError):
                prepared({'status': 'invalid'}, ml)


@unittest.skipUnless(database_up(), 'separate PostgreSQL test DB required')
class RoutedQueueTests(unittest.TestCase):
    setUp = test_ops.OpsServerTests.setUp

    def seed(self, conn, key='route-1', rule=RULE_CLEAR, ml=ML_CLEAR, verified=True, **extra):
        batch = 'traffic-' + key
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'traffic','ana',%s) ON CONFLICT DO NOTHING",
                     (batch, Jsonb({'confirmed_real': True, 'source_name': 'queue-fixture', 'environment': 'observed'})))
        payload = {'result': deepcopy(rule), 'rule_result': deepcopy(rule), 'ml_result': deepcopy(ml),
                   'window_verified': verified, 'first_stage_selector': 'rules', 'input_digest': 'i1',
                   'rules_digest': 'r1', 'batch_id': batch, 'environment': 'observed', 'state': 'open', **extra}
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis','ana',%s)", (key, Jsonb(payload)))
        return payload

    def store(self, conn, key, payload):
        conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(payload), key))

    def run_case(self, rule, ml, verified=True):
        # The canned answer cites the only observation the case really has.
        cited = 'ev:observation:1' if isinstance(rule, dict) and rule.get('signals') else 'ev:observation:2'
        with connect(DSN) as conn:
            payload = self.seed(conn, rule=rule, ml=ml, verified=verified)
            job = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            backend = Backend(text=response().replace('ev:observation:1', cited))
            while jobs.process_one(conn, 'observed', backend=backend):
                pass
            return job, backend, jobs.current(conn, 'route-1', payload)

    def test_semif_owner_hit_is_enqueued_and_revalidated_for_stage_two(self):
        owner_semif = {'status': 'ok', 'decision': 'suspect', 'alert': True,
                       'signals': {'owner_is_other': {'observed': {'owner_other_ratio': 1.0}}},
                       'detail': {'owner_rule_triggered': True, 'owner_id': 'SECRET_OWNER', 'actor': 'SECRET_ACTOR'}}
        not_run = {'status': 'not_run', 'reason': 'semif_owner_hit'}
        with connect(DSN) as conn:
            payload = self.seed(conn, rule={**RULE_CLEAR, 'observed': {'requests': 1}}, ml=not_run,
                                first_stage_selector='semif', result=owner_semif)
            job = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            backend = Backend()
            while jobs.process_one(conn, 'observed', backend=backend):
                pass
            current = jobs.current(conn, 'route-1', payload)
        self.assertEqual((job['first_stage_state'], len(backend.calls), current['state']), ('suspect', 1, 'completed'),
                         msg=f"reason={current.get('reason')!r}, validation_error={current.get('validation_error')!r}")
        self.assertNotIn('first-stage-ml', backend.calls[0][1])
        user_prompt = json.loads(backend.calls[0][1])
        semif_evidence = [item for item in user_prompt['input']['evidence'] if item.get('source_ref') == 'first-stage-semif']
        self.assertEqual(len(semif_evidence), 1)
        semif_text = json.loads(semif_evidence[0]['text'])
        self.assertEqual(semif_text, {'source': 'semif', 'owner_rule_triggered': True, 'owner_other_ratio': 1.0})
        self.assertNotIn('SECRET_OWNER', backend.calls[0][1])
        self.assertNotIn('SECRET_ACTOR', backend.calls[0][1])

    def test_live_progress_is_bound_to_the_running_attempt(self):
        viewer = {'role': 'viewer'}
        progress = self.app.state.progress
        seen = []

        class ObservedBackend(Backend):
            def generate(self, system, user):
                seen.extend(progress.snapshot(viewer))
                return super().generate(system, user)

        with connect(DSN) as conn:
            payload = self.seed(conn, rule=RULE_HIT)
            job = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            backend = ObservedBackend(text=response())
            self.assertTrue(jobs.process_one(conn, 'observed', backend=backend, progress=progress))
        self.assertEqual(seen[0]['job_id'], job['id'])
        self.assertEqual(seen[0]['steps'], {'rules': 'done', 'llm': 'running'})
        self.assertEqual(progress.snapshot(viewer)[0]['steps'], {'rules': 'done', 'llm': 'done'})
        self.assertEqual(progress.snapshot(viewer)[0]['state'], 'completed')

    def test_rule_hit_without_ml_and_rule_clear_with_ml_hit_reach_the_fake_model(self):

        not_run = {'status': 'not_run', 'reason': 'rule_hit'}
        for rule, ml, has_ml_evidence in ((RULE_HIT, not_run, False), (RULE_CLEAR, ML_HIT, True)):
            with self.subTest(rule=rule['alert'], ml=ml.get('anomalous')):
                job, backend, current = self.run_case(rule, ml)
                self.assertEqual((job['first_stage_state'], len(backend.calls), current['state']), ('suspect', 1, 'completed'))
                self.assertEqual('first-stage-ml' in backend.calls[0][1], has_ml_evidence)
            self.setUp()

    def test_rule_hit_is_pending_with_no_ml_evidence_even_when_a_stale_ml_result_is_stored(self):
        for ml in (ML_CLEAR, ML_HIT, None):
            with self.subTest(ml=ml), connect(DSN) as conn:
                payload = self.seed(conn, rule=RULE_HIT, ml=ml)
                job = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
                refs = {item['source_ref'] for item in jobs._rows(conn, 'route-1')[0]['payload']['input']['evidence']}
                self.assertEqual((job['state'], job['first_stage_state'], refs), ('pending', 'suspect', {'first-stage-input'}))
            self.setUp()

    def test_both_valid_clear_makes_no_model_call_even_when_the_window_is_unverified(self):
        for verified in (True, False):
            job, backend, current = self.run_case(RULE_CLEAR, ML_CLEAR, verified)
            self.assertEqual((job['state'], job['reason'], backend.calls, current['model_calls']),
                             ('skipped', 'first_stage_normal', [], 0), verified)
            self.setUp()

    def test_unsupported_missing_and_invalid_branches_are_held_without_model_calls(self):
        cases = {'unsupported api': (RULE_CLEAR, {**ML_HIT, 'status': 'unavailable', 'anomalous': None, 'score': None,
                                                  'error': 'api_id mismatch'}, True),
                 'absent': (RULE_CLEAR, None, True), 'weird status': (RULE_CLEAR, {'status': 'weird'}, True),
                 'string bool': (RULE_CLEAR, {**ML_CLEAR, 'anomalous': 'false'}, True),
                 'rule invalid': ({'status': 'ok', 'alert': 'false'}, ML_CLEAR, True),
                 'rule invalid, ml hit': ({'status': 'ok', 'alert': 'false'}, ML_HIT, True),
                 'rule error, ml hit': ({'status': 'error'}, ML_HIT, True),
                 'rule clear but ml not run': (RULE_CLEAR, {'status': 'not_run', 'reason': 'rule_hit'}, True),
                 'unverified and ml error': (RULE_CLEAR, {'status': 'error', 'error': 'x'}, False)}
        for name, (rule, ml, verified) in cases.items():
            with self.subTest(name):
                job, backend, _ = self.run_case(rule, ml, verified)
                self.assertEqual((job['first_stage_state'], job['state'], len(backend.calls)), ('insufficient', 'held', 0))
            self.setUp()

    def test_ml_result_selector_and_model_changes_make_a_new_source_revision(self):
        with connect(DSN) as conn:
            payload = self.seed(conn, ml={**ML_HIT, 'detail': {'model_source': 'uploaded', 'bundle_sha256': 'b' * 64}})
            old = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            changes = {'model changed, same score': {'ml_result': {**payload['ml_result'],
                                                                     'detail': {'model_source': 'uploaded', 'bundle_sha256': 'c' * 64}}},
                       'ml verdict': {'ml_result': ML_CLEAR}, 'selector': {'first_stage_selector': 'semif'},
                       'window': {'window_verified': False}, 'rule result': {'rule_result': RULE_HIT}}
            seen = {jobs.source_signature(payload)}
            for name, change in changes.items():
                changed = {**payload, **change}
                self.assertNotIn(jobs.source_signature(changed), seen, name)
                seen.add(jobs.source_signature(changed))
            self.store(conn, 'route-1', {**payload, 'ml_result': ML_CLEAR})
            new = jobs.enqueue(conn, 'route-1', {**payload, 'ml_result': ML_CLEAR}, 'ana', config=CONFIG)
            self.assertNotEqual(new['id'], old['id'])
            backend = Backend()
            self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))  # the stale job is superseded, not run
            self.assertEqual(backend.calls, [])
            self.assertEqual(conn.execute('SELECT payload->>%s AS s FROM ops_records WHERE id=%s', ('state', old['id'])).fetchone()['s'],
                             'superseded')

    def test_retry_replaces_generated_evidence_but_keeps_reviewed_sources(self):
        reviewed = [{'ref': 'ev:authorization:1', 'kind': 'authorization', 'text': 'Reviewed intended-read policy.',
                     'source_ref': 'reviewed:r1'}]
        with connect(DSN) as conn:
            payload = self.seed(conn, rule=RULE_CLEAR, ml=ML_HIT)
            first = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG, evidence=reviewed)
            self.assertEqual(first['state'], 'pending')
            retry = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG, retry=True)
            self.assertEqual((retry['state'], retry['attempt']), ('pending', 1))  # identical input: idempotent
            jobs.process_one(conn, 'observed', backend=Backend(text='{'))
            retry = jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG, retry=True)
            self.assertEqual((retry['state'], retry['attempt']), ('pending', 2))
            refs = [item['source_ref'] for item in jobs._rows(conn, 'route-1')[0]['payload']['input']['evidence']]
            self.assertEqual(sorted(refs), ['first-stage-ml', 'reviewed:r1'])

    def test_client_supplied_routing_or_first_stage_cannot_downgrade_the_server_route(self):
        with connect(DSN) as conn:
            payload = self.seed(conn, rule=RULE_CLEAR, ml=ML_HIT,
                                routing={'state': 'no_signal'}, first_stage={'status': 'ok', 'decision': 'normal'})
            self.assertEqual(jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)['first_stage_state'], 'suspect')

    def test_prompt_contains_no_stored_secret(self):
        with connect(DSN) as conn:
            payload = self.seed(conn, rule=RULE_CLEAR, ml=LEAKY_ML)
            jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            backend = Backend()
            jobs.process_one(conn, 'observed', backend=backend)
        for secret in ('SECRET', 'Traceback', 'token=abc'):
            self.assertNotIn(secret, backend.calls[0][1])


def legacy_signature(payload):
    """Independent copy of the pre-#238 (base b86ba2b) signature; no -0.0 canonicalization."""
    keys = ('result', 'first_stage', 'input_digest', 'rules_digest', 'rules_revision', 'environment', 'batch_id')
    return hashlib.sha256(json.dumps({key: payload.get(key) for key in keys}, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


@unittest.skipUnless(database_up(), 'separate PostgreSQL test DB required')
class LegacyQueueCompatibilityTests(unittest.TestCase):
    """Rows are inserted directly in the shape written before #238; the new enqueue never creates them."""
    setUp = test_ops.OpsServerTests.setUp

    def legacy(self, conn, key='old-1', state='completed', result=RULE_HIT, **change):
        batch = 'traffic-' + key
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'traffic','ana',%s) ON CONFLICT DO NOTHING",
                     (batch, Jsonb({'confirmed_real': True, 'source_name': 'legacy', 'environment': 'observed'})))
        payload = {'result': deepcopy(result), 'input_digest': 'i1', 'rules_digest': 'r1', 'rules_revision': 'rev1',
                   'batch_id': batch, 'environment': 'observed', 'state': 'open', **change}
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'analysis','ana',%s)", (key, Jsonb(payload)))
        stored = prepared(result, None)
        job = {'analysis_id': key, 'source_signature': legacy_signature(payload), 'fingerprint': 'f' * 64,
               'environment': 'observed', 'input': stored, 'input_digest': jobs.digest(stored), 'config': CONFIG,
               'attempt': 1, 'first_stage_state': 'suspect', 'state': state, 'reason': None, 'result': None,
               'model_calls': 0, 'elapsed_seconds': 0, 'analyzer_version': jobs.ANALYZER_VERSION, 'validation_error': None}
        if state == 'completed':
            job.update(model_calls=1, result={'status': 'ok', 'error_code': None, 'analysis': {'decision': '보류'}})
        conn.execute("INSERT INTO ops_records(id,kind,username,payload) VALUES (%s,'stage2_job','ana',%s)",
                     ('stage2:legacy-' + key, Jsonb(job)))
        return payload

    def count(self, conn):
        return conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='stage2_job'").fetchone()['n']

    def stored(self, conn):
        return conn.execute("SELECT payload FROM ops_records WHERE id='stage2:legacy-old-1'").fetchone()['payload']

    def test_legacy_completed_job_stays_current_and_is_not_rewritten_or_duplicated(self):
        with connect(DSN) as conn:
            payload = self.legacy(conn)
            before = self.stored(conn)
            current = jobs.current(conn, 'old-1', payload)
            self.assertEqual((current['state'], current['model_calls']), ('completed', 1))
            again = jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG)
            self.assertEqual(again['id'], 'stage2:legacy-old-1')
            backend = Backend()
            self.assertFalse(jobs.process_one(conn, 'observed', backend=backend))
            self.assertEqual((backend.calls, self.count(conn), self.stored(conn)), ([], 1, before))

    def test_legacy_pending_job_runs_exactly_once_from_its_stored_input(self):
        with connect(DSN) as conn:
            payload = self.legacy(conn, state='pending')
            self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG)['id'], 'stage2:legacy-old-1')
            backend = Backend()
            self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))
            self.assertFalse(jobs.process_one(conn, 'observed', backend=backend))
            self.assertEqual((len(backend.calls), self.count(conn), self.stored(conn)['state']), (1, 1, 'completed'))
            self.assertEqual(jobs.current(conn, 'old-1', payload)['state'], 'completed')

    def test_legacy_job_is_not_reused_when_routing_fields_or_old_inputs_change(self):
        changes = {'rule branch added': {'rule_result': RULE_HIT}, 'ml added': {'ml_result': ML_CLEAR},
                   'selector added': {'first_stage_selector': 'rules'}, 'window flag added': {'window_verified': False},
                   'source changed': {'input_digest': 'i2'}, 'revision changed': {'rules_revision': 'rev2'}}
        for name, change in changes.items():
            with self.subTest(name), connect(DSN) as conn:
                payload = self.legacy(conn, state='pending')
                changed = {**payload, **change}
                conn.execute("UPDATE ops_records SET payload=%s WHERE id='old-1'", (Jsonb(changed),))
                self.assertIsNone(jobs.current(conn, 'old-1', changed))
                backend = Backend()
                self.assertTrue(jobs.process_one(conn, 'observed', backend=backend))  # stale: superseded, not run
                self.assertEqual((backend.calls, self.stored(conn)['state']), ([], 'superseded'))
                new = jobs.enqueue(conn, 'old-1', changed, 'ana', config=CONFIG)
                self.assertNotEqual(new['id'], 'stage2:legacy-old-1')
                self.assertEqual(self.count(conn), 2)
            self.setUp()

    def test_legacy_job_is_not_reused_for_changed_config_or_reviewed_evidence_but_identical_content_reuses(self):
        other = {**CONFIG, 'timeout_seconds': CONFIG.get('timeout_seconds', 30) + 1}
        note = {'ref': 'ev:authorization:1', 'kind': 'authorization', 'text': 'Independent intended-read specification.',
                'source_ref': 'reviewed:revision1'}
        with connect(DSN) as conn:
            payload = self.legacy(conn)
            before = self.stored(conn)
            self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG)['id'], 'stage2:legacy-old-1')
            changed = jobs.enqueue(conn, 'old-1', payload, 'ana', config=other)
            self.assertNotEqual(changed['id'], 'stage2:legacy-old-1')
            self.assertEqual((changed['attempt'], changed['state']), (2, 'held'))  # SemIf-only source: no rule branch
            self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=other)['id'], changed['id'])
            reviewed = jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG, evidence=[note])
            self.assertNotIn(reviewed['id'], ('stage2:legacy-old-1', changed['id']))
            self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG, evidence=[note])['id'], reviewed['id'])
            self.assertEqual((self.stored(conn), self.count(conn)), (before, 3))
            # Evidence of the new attempt is not silently inherited by a config-only change or dropped on retry.
            self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG)['id'], reviewed['id'])

    def test_legacy_job_uses_default_stage2_config_when_none_is_passed(self):
        from unittest.mock import patch
        with connect(DSN) as conn:
            payload = self.legacy(conn)
            with patch.object(jobs, 'load_stage2_config', return_value=CONFIG):
                self.assertEqual(jobs.enqueue(conn, 'old-1', payload, 'ana')['id'], 'stage2:legacy-old-1')
            with patch.object(jobs, 'load_stage2_config', return_value={**CONFIG, 'timeout_seconds': 299}):
                self.assertNotEqual(jobs.enqueue(conn, 'old-1', payload, 'ana')['id'], 'stage2:legacy-old-1')

    def test_explicit_null_routing_fields_are_new_shaped_and_never_reuse_a_legacy_job(self):
        for field in jobs.ROUTING_FIELDS:
            with self.subTest(field), connect(DSN) as conn:
                payload = self.legacy(conn, **{field: None})
                self.assertIsNone(jobs.current(conn, 'old-1', payload))
                self.assertNotEqual(jobs.enqueue(conn, 'old-1', payload, 'ana', config=CONFIG)['id'], 'stage2:legacy-old-1')
            self.setUp()

    def test_unrecognized_signature_without_version_is_not_treated_as_legacy(self):
        with connect(DSN) as conn:
            payload = self.legacy(conn)
            conn.execute("UPDATE ops_records SET payload=payload || %s WHERE id='stage2:legacy-old-1'",
                         (Jsonb({'source_signature': 'not-a-signature'}),))
            self.assertIsNone(jobs.current(conn, 'old-1', payload))

    def test_new_jobs_are_version_tagged_and_current_across_the_worker(self):
        with connect(DSN) as conn:
            payload = RoutedQueueTests.seed(self, conn, rule=RULE_HIT, ml=None)
            jobs.enqueue(conn, 'route-1', payload, 'ana', config=CONFIG)
            self.assertEqual(jobs._rows(conn, 'route-1')[0]['payload']['signature_version'], jobs.SIGNATURE_VERSION)
            backend = Backend()
            jobs.process_one(conn, 'observed', backend=backend)
            self.assertEqual((len(backend.calls), jobs.current(conn, 'route-1', payload)['state']), (1, 'completed'))

    def test_historical_semif_only_payload_is_held_with_no_rule_evidence_or_model_call(self):
        with connect(DSN) as conn:
            payload = self.legacy(conn, key='semif-1')
            conn.execute("DELETE FROM ops_records WHERE kind='stage2_job'")
            # No actual rule branch and no ML: the displayed SemIf-style result must not stand in for the rule.
            job = jobs.enqueue(conn, 'semif-1', payload, 'ana', config=CONFIG)
            self.assertEqual((job['state'], job['first_stage_state']), ('held', 'insufficient'))
            stored = jobs._rows(conn, 'semif-1')[0]['payload']
            self.assertEqual([item['source_ref'] for item in (stored['input'] or {}).get('evidence', [])], [])
            backend = Backend()
            self.assertFalse(jobs.process_one(conn, 'observed', backend=backend))
            self.assertEqual(backend.calls, [])

    def test_semif_owner_hit_routes_from_stored_semif_result_without_changing_rule_branch(self):
        owner_semif = {'status': 'ok', 'decision': 'suspect', 'alert': True,
                       'detail': {'owner_rule_triggered': True}}
        payload = {'result': owner_semif, 'first_stage_selector': 'semif', 'rule_result': RULE_CLEAR,
                   'ml_result': {'status': 'not_run', 'reason': 'semif_owner_hit'}, 'window_verified': False}
        rule, ml, route = jobs.routing_inputs(payload)
        self.assertEqual(rule, RULE_CLEAR)
        self.assertEqual(ml, {'status': 'not_run', 'reason': 'semif_owner_hit'})
        self.assertEqual((route['state'], route['reason'], route['rule_state'], route['ml_state']),
                         ('suspect', 'semif_owner_hit', 'clear', 'not_run'))

    def test_routing_inputs_never_borrow_first_stage_or_result_for_the_rule_branch(self):
        for extra in ({'result': RULE_HIT}, {'first_stage': RULE_HIT}, {'result': RULE_HIT, 'first_stage': RULE_HIT}):
            rule, ml, route = jobs.routing_inputs(extra)
            self.assertIsNone(rule)
            self.assertNotEqual(route['state'], 'suspect')


if __name__ == '__main__':
    unittest.main()
