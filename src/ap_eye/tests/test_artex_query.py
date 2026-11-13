"""Offline producer parity and historical reuse gates; no target or model traffic."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from ap_eye.evidence import capture_context, evidence_digest, read_evidence
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.guard import ScanBoundary
from ap_eye.query_evidence import QueryKeys
from ap_eye.scanner.artex import ArtexReadRun, now
from ap_eye.targets import parse_config
from ap_eye.tests.test_configured_scan import SECRETS
from ap_eye.tests.test_evidence_v3 import v3_config, responses, extended_scan

KEYS = QueryKeys('fixture', (('fixture', b'q' * 32),))


class ArtexQueryTests(unittest.TestCase):
    def configuration(self, query=None):
        data, bodies = v3_config(), responses()
        data['apis'][0]['query'] = query or {'page': '1'}
        data['apis'][0]['objects'][0].update(id=10, policy={'owner':'10','visibility':'private','allowed_readers':['10']})
        data['accounts'][0]['principal'] = '10'
        for body in bodies.values():
            body.update(id=10, creatorId=10)
        return data, bodies

    def scan(self, data, bodies, keys=KEYS):
        config = parse_config(data)
        replies = []
        def read(_boundary, api, obj, account):
            return {'account':account,'status':200,'error':None,'body':{'data':deepcopy(bodies[account])}}
        with patch.object(ScanBoundary, 'read', read), patch('socket.socket', side_effect=AssertionError('offline')):
            broker = ArtexReadRun(config, run_id='a'*24, approval_ref='fixture:1', approved_at=now(),
                                  approved_by='operator1', environ=SECRETS, query_keys=keys)
            for alias in ('writer', 'reader'):
                status, reply = broker.execute({'api_key':'notes','object_id':10,'account':alias})
                self.assertEqual(status, 200)
                read_evidence(reply['evidence'], evidence_version=1)
                replies.append(reply)
            broker.execution['llm_used'] = True  # Producer metadata fixture, no inference.
            broker.revoke()
            return broker.report(terminal=True), replies

    def assess(self, saved, data, keys=KEYS, **extra):
        return assess_reuse(saved, expected_context=capture_context(parse_config(data), redact=lambda v:v, query_keys=keys),
            api_key='notes', object_id=10, owner_account='writer', reader_account='reader',
            required_types={'record_id':['integer'],'owner':['integer']}, require_roles=False,
            require_verified_identity=False, **extra)

    def test_short_value_preserves_context_and_matches_configured_producer(self):
        data, bodies = self.configuration()
        saved, replies = self.scan(data, bodies)
        configured = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
        self.assertEqual(saved['execution']['runtime_version'], 'artex/2')
        self.assertEqual(configured['execution']['runtime_version'], 'configured/6')
        self.assertEqual(saved['context'], configured['context'])
        self.assertEqual(saved['context']['target']['origin'], data['base_url'])
        self.assertEqual(saved['execution']['approval']['reference'], 'fixture:1')
        for actual, expected in zip(saved['findings'][0]['evidence'], configured['findings'][0]['evidence']):
            self.assertEqual({k:v for k,v in actual.items() if k!='observed_at'},
                             {k:v for k,v in expected.items() if k!='observed_at'})
            self.assertEqual(actual['owner'], 10)
            self.assertEqual(actual['record_id'], 10)
        self.assertEqual(replies[0]['evidence']['owner'], '10')
        self.assertEqual(saved['findings'][0]['path'], '/notes/10')
        self.assertTrue(self.assess(saved, data)['compatible'])

    def test_exact_reflections_are_withheld_in_v3_and_v1(self):
        data, bodies = self.configuration()
        bodies['writer']['creatorId'] = 1
        saved, replies = self.scan(data, bodies)
        row = saved['findings'][0]['evidence'][0]
        self.assertIsNone(row['owner'])
        self.assertEqual(row['extraction']['owner'], 'redacted')
        self.assertEqual(replies[0]['evidence']['owner'], '[REDACTED]')
        self.assertEqual(replies[0]['evidence']['record_id'], 10)
        self.assertFalse(self.assess(saved, data)['compatible'])

    def test_structured_values_and_encoded_url_reflections_are_withheld(self):
        for query, changed, field in (
            ({'visibility':'PRIVATE'}, {'visibility':'PRIVATE'}, 'visibility'),
            ({'token':'reflected value'}, {'state':'https://example.invalid/path?token=reflected%20value'}, 'state'),
            ({'member':'8'}, {'sharedWith':[7,'8']}, 'shared_with')):
            with self.subTest(field=field):
                data, bodies = self.configuration(query)
                bodies['writer'].update(changed)
                saved, _ = self.scan(data, bodies)
                row = saved['findings'][0]['evidence'][0]
                if field == 'visibility':
                    self.assertEqual(row['extraction'][field], 'redacted')
                    self.assertIsNone(row[field])
                else:
                    fact = next(f for f in row['facts'] if f['name'] == field)
                    self.assertEqual(fact['state'], 'redacted')
                    self.assertIsNone(fact['value'])

    def test_public_classification_preserves_exact_value_but_credentials_still_mask(self):
        data, bodies = self.configuration({'visibility':'PRIVATE'})
        data['apis'][0]['public_query_keys'] = ['visibility']
        saved, _ = self.scan(data, bodies, QueryKeys())
        self.assertEqual(saved['findings'][0]['evidence'][0]['visibility'], {'type':'string','value':'PRIVATE'})
        self.assertEqual(saved['context']['apis'][0]['query_proof']['state'], 'empty')
        data['apis'][0].update(query={'visibility':SECRETS['TEST_OWNER']})
        bodies['writer']['visibility'] = SECRETS['TEST_OWNER']
        saved, _ = self.scan(data, bodies, QueryKeys())
        self.assertEqual(saved['findings'][0]['evidence'][0]['extraction']['visibility'], 'redacted')
        self.assertNotIn(SECRETS['TEST_OWNER'], json.dumps(saved))

    def test_old_and_new_artex_producers_never_equate_unavailable_query_proofs(self):
        for runtime in ('artex/1','artex/2'):
            for stored_keys, required_keys in ((QueryKeys(),QueryKeys()),(KEYS,QueryKeys()),(QueryKeys(),KEYS)):
                for changed in (False, True):
                    with self.subTest(runtime=runtime, stored=stored_keys.active_id, expected=required_keys.active_id, changed=changed):
                        data, bodies = self.configuration({'token':'protected-value'})
                        saved, _ = self.scan(data,bodies,stored_keys)
                        saved['execution']['runtime_version'] = runtime
                        saved['evidence_digest'] = evidence_digest(saved)
                        expected = deepcopy(data)
                        if changed:
                            expected['apis'][0]['query']['token'] = 'different-value'
                        self.assertEqual(self.assess(saved,expected,required_keys)['reasons'], ['query_comparison_key_unavailable'])

    def test_old_and_new_artex_accept_matching_keys_and_reject_different_scope(self):
        data, bodies = self.configuration({'token':'protected-value'})
        original, _ = self.scan(data,bodies)
        for runtime in ('artex/1','artex/2'):
            saved = deepcopy(original)
            saved['execution']['runtime_version'] = runtime
            saved['evidence_digest'] = evidence_digest(saved)
            self.assertTrue(self.assess(saved,data)['compatible'])
            candidate = deepcopy(data)
            candidate['apis'][0]['query']['token'] = 'different-value'
            self.assertEqual(self.assess(saved,candidate)['reasons'], ['context_mismatch'])
