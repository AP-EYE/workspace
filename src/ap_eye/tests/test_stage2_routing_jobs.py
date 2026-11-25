"""Sequential rule-then-ML routing into the durable 2nd-stage queue: bounded evidence, signatures, retries, privacy.

The LLM backend is always the injected fake; no local model is contacted. DB tests use the separate
``*_test`` database only (see test_inventory_store.DSN).
"""
from copy import deepcopy
import json
import unittest

from psycopg.types.json import Jsonb

from ap_eye.inventory.store import connect
from ap_eye.model.routing import route_first_stage
from ap_eye.model.stage2 import prepare_routed_input
from ap_eye.ops import stage2_jobs as jobs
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
    def test_source_signature_survives_jsonb_normalizing_negative_zero(self):
        payload = {'result': {'status': 'ok', 'alert': False},
                   'rule_result': {'status': 'ok', 'alert': False},
                   'ml_result': {**ML_CLEAR, 'score': -0.0}}
        stored = json.loads(json.dumps(payload).replace('"score": -0.0', '"score": 0.0'))
        self.assertEqual(jobs.source_signature(payload), jobs.source_signature(stored))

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

    def test_both_valid_clears_are_normal_with_or_without_a_verified_window(self):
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


if __name__ == '__main__':
    unittest.main()
