"""Query scope equality without persisting protected values; synthetic keys only."""
from copy import deepcopy
import json
from pathlib import Path
import unittest
import tempfile
import shutil
import subprocess
import sys
from unittest.mock import patch

from ap_eye.evidence import capture_context, evidence_digest
from ap_eye.evidence_reuse import assess_reuse
from ap_eye.query_evidence import QueryKeys
from ap_eye.targets import parse_config
from ap_eye.tests.test_evidence_v3 import extended_scan, v3_config, requirements_v3, responses, entries

KEYS = QueryKeys("key1", (("key1", b"a" * 32),))


class QueryEvidenceTests(unittest.TestCase):
    def config(self):
        data = v3_config()
        data['apis'][0].update(query={'view': 'detail', 'token': 'protected-query-value'}, public_query_keys=['view'])
        return data

    def expected(self, data, keys=KEYS, key_id=None):
        return capture_context(parse_config(data), redact=lambda v: v, query_keys=keys, query_key_id=key_id)

    def test_same_scope_survives_restart_without_plaintext(self):
        data = self.config()
        saved = json.loads(json.dumps(extended_scan(data=data, query_keys=KEYS)))
        fresh = QueryKeys.from_environment({'AP_EYE_QUERY_EVIDENCE_KEYS': json.dumps({'key1': '61'*32}),
                                           'AP_EYE_QUERY_EVIDENCE_ACTIVE': 'key1'})
        request = requirements_v3(saved)
        request['expected_context'] = self.expected(data, fresh)
        self.assertTrue(assess_reuse(saved, **request)['compatible'])
        self.assertNotIn('protected-query-value', json.dumps(saved))
        self.assertNotIn('61'*32, json.dumps(saved))
        self.assertEqual(saved['context']['apis'][0]['query'], [['view','detail'], ['token',None]])
        self.assertIsNone(assess_reuse(saved, **request)['verdict'])

    def test_changed_query_order_value_scope_key_and_visibility_are_not_reused(self):
        data = self.config()
        saved = extended_scan(data=data, query_keys=KEYS)
        for change in (lambda d: d['apis'][0]['query'].update(token='other'),
                       lambda d: d['apis'][0]['query'].update(view='summary'),
                       lambda d: d['apis'][0].update(query={'token':'protected-query-value','view':'detail'}),
                       lambda d: d.update(target_revision='different'),
                       lambda d: d['apis'][0].update(public_query_keys=['view','token'])):
            candidate = deepcopy(data)
            change(candidate)
            request = requirements_v3(saved)
            request['expected_context'] = self.expected(candidate)
            self.assertFalse(assess_reuse(saved, **request)['compatible'])
        request['expected_context'] = self.expected(data, QueryKeys('key1', (('key1', b'b'*32),)))
        self.assertFalse(assess_reuse(saved, **request)['compatible'])

    def test_rotation_selects_original_key_and_missing_key_holds(self):
        data = self.config()
        saved = extended_scan(data=data, query_keys=KEYS)
        rotated = QueryKeys('key2', KEYS.keys + (('key2', b'b'*32),))
        request = requirements_v3(saved)
        request['expected_context'] = self.expected(data, rotated, 'key1')
        self.assertTrue(assess_reuse(saved, **request)['compatible'])
        request['expected_context'] = self.expected(data, QueryKeys('key2', (('key2', b'b'*32),)), 'key1')
        self.assertEqual(assess_reuse(saved, **request)['reasons'], ['query_comparison_key_unavailable'])

    def test_all_hmac_context_versions_hold_when_either_comparison_key_is_missing(self):
        # runtime 5 and 6 share context 4. Losing a key must never turn the
        # identical null query placeholders into evidence of equal conditions.
        for runtime in ('configured/5', 'configured/6'):
            for stored_keys, expected_keys in ((QueryKeys(), QueryKeys()),
                                               (KEYS, QueryKeys()), (QueryKeys(), KEYS)):
                for same_query in (True, False):
                    with self.subTest(runtime=runtime, stored_key=stored_keys.active_id,
                                      expected_key=expected_keys.active_id, same_query=same_query):
                        data = self.config()
                        saved = extended_scan(data=data, query_keys=stored_keys)
                        saved['execution']['runtime_version'] = runtime
                        saved['evidence_digest'] = evidence_digest(saved)
                        candidate = deepcopy(data)
                        if not same_query:
                            candidate['apis'][0]['query']['token'] = 'different-protected-query'
                        request = requirements_v3(saved)
                        request['expected_context'] = self.expected(candidate, expected_keys)
                        result = assess_reuse(saved, **request)
                        self.assertFalse(result['compatible'])
                        self.assertEqual(result['reasons'], ['query_comparison_key_unavailable'])

    def test_all_hmac_context_versions_compare_available_keys_and_allow_public_queries(self):
        for runtime in ('configured/5', 'configured/6'):
            for public in (False, True):
                data = self.config()
                keys = QueryKeys() if public else KEYS
                if public:
                    data['apis'][0]['public_query_keys'] = ['view', 'token']
                saved = extended_scan(data=data, query_keys=keys)
                saved['execution']['runtime_version'] = runtime
                saved['evidence_digest'] = evidence_digest(saved)
                request = requirements_v3(saved)
                request['expected_context'] = self.expected(data, keys)
                self.assertTrue(assess_reuse(saved, **request)['compatible'])
                data['apis'][0]['query']['token'] = 'different-query'
                request['expected_context'] = self.expected(data, keys)
                self.assertEqual(assess_reuse(saved, **request)['reasons'], ['context_mismatch'])

    def test_public_filter_preserves_observed_policy_field(self):
        data = self.config()
        data['apis'][0].update(query={'visibility':'PRIVATE', 'creatorId':'42'}, public_query_keys=['visibility','creatorId'])
        saved = extended_scan(data=data, query_keys=QueryKeys())
        self.assertEqual(saved['findings'][0]['evidence'][0]['visibility']['value'], 'PRIVATE')
        request = requirements_v3(saved)
        request['expected_context'] = self.expected(data, QueryKeys())
        self.assertTrue(assess_reuse(saved, **request)['compatible'])

    def test_short_protected_query_preserves_metadata_and_unrelated_observations(self):
        data = self.config()
        data['base_url'] = 'http://127.0.0.1:18754'
        api = data['apis'][0]
        api.update(path='/api/memo/{id}', query={'page': '1'}, public_query_keys=[])
        api['objects'][0]['id'] = '10'
        data['accounts'][0]['principal'] = '10'
        bodies = responses()
        for body in bodies.values():
            body.update(id='10', creatorId=10, state='version 10')
        saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
        self.assertEqual(saved['context'], self.expected(data))
        self.assertEqual(saved['context']['target']['origin'], data['base_url'])
        self.assertEqual(saved['findings'][0]['path'], '/api/memo/10')
        self.assertEqual(saved['findings'][0]['record_id'], '10')
        self.assertEqual(saved['findings'][0]['evidence'][0]['owner'], 10)
        self.assertEqual(entries(saved)['state']['value'], 'version 10')
        request = requirements_v3(saved)
        request.update(object_id='10', expected_context=self.expected(data))
        for fields in request['required_by_subject'].values():
            fields['record_id'] = ['string']
        self.assertTrue(assess_reuse(saved, **request)['compatible'])

    def test_exact_short_reflection_and_query_url_are_withheld(self):
        data = self.config()
        data['apis'][0].update(query={'page': '1'}, public_query_keys=[])
        for value in ('1', 1, 'http://127.0.0.1/item/10?page=1', '/item/10?page=%31',
                      'next: /item/10?token=prefix1suffix'):
            with self.subTest(value=value):
                bodies = responses()
                bodies['writer']['state'] = value
                saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
                self.assertEqual(entries(saved)['state']['state'], 'redacted')
                self.assertIsNone(entries(saved)['state']['value'])
                self.assertEqual(saved['context'], self.expected(data))
        # A URL without query material is not a reflected query value.
        bodies['writer']['state'] = 'http://127.0.0.1/item/10'
        saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
        self.assertEqual(entries(saved)['state']['value'], bodies['writer']['state'])

    def test_protected_exact_policy_value_requires_explicit_public_classification(self):
        data = self.config()
        data['apis'][0].update(query={'visibility': 'PRIVATE'}, public_query_keys=[])
        saved = extended_scan(data=data, query_keys=KEYS)
        self.assertEqual(saved['findings'][0]['evidence'][0]['extraction']['visibility'], 'redacted')
        self.assertEqual(saved['context'], self.expected(data))
        self.assertEqual(assess_reuse(saved, **requirements_v3(saved))['reasons'], ['required_value_unavailable'])
        data['apis'][0]['public_query_keys'] = ['visibility']
        saved = extended_scan(data=data, query_keys=KEYS)
        self.assertTrue(assess_reuse(saved, **requirements_v3(saved))['compatible'])

    def test_encoded_query_reflection_and_list_items_are_protected(self):
        data = self.config()
        data['apis'][0]['query']['token'] = 'a+b 비밀'
        for value in ('/note?token=a%2Bb+%EB%B9%84%EB%B0%80', '/note?token=a+b 비밀'):
            bodies = responses()
            bodies['writer']['state'] = value
            saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
            self.assertEqual(entries(saved)['state']['state'], 'redacted')
        data['apis'][0]['query']['token'] = '1'
        bodies = responses()
        bodies['writer']['sharedWith'] = [10, '1']
        saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
        self.assertEqual(entries(saved)['shared_with']['state'], 'redacted')

    def test_protected_reflection_and_missing_key_do_not_become_facts(self):
        data = self.config()
        bodies = responses()
        bodies['writer']['state'] = 'protected-query-value'
        saved = extended_scan(data=data, bodies=bodies, query_keys=KEYS)
        self.assertEqual(entries(saved)['state']['state'], 'redacted')
        request = requirements_v3(saved)
        request['required_by_subject']['owner']['facts.state'] = ['string']
        self.assertFalse(assess_reuse(saved, **request)['compatible'])
        saved = extended_scan(data=data, query_keys=QueryKeys())
        self.assertEqual(assess_reuse(saved, **requirements_v3(saved))['reasons'], ['query_comparison_key_unavailable'])

    def test_invalid_keys_mappings_and_proofs_fail_closed(self):
        for env in ({'AP_EYE_QUERY_EVIDENCE_KEYS':'not-json'},
                    {'AP_EYE_QUERY_EVIDENCE_KEYS':'{"key1":"secret"}', 'AP_EYE_QUERY_EVIDENCE_ACTIVE':'key1'},
                    {'AP_EYE_QUERY_EVIDENCE_KEYS':json.dumps({'key1':'61'*32}), 'AP_EYE_QUERY_EVIDENCE_ACTIVE':'absent'}):
            with self.assertRaisesRegex(ValueError, '^Invalid query evidence key configuration$'):
                QueryKeys.from_environment(env)
        for names in (['absent'], ['view','view'], 'view'):
            data = self.config()
            data['apis'][0]['public_query_keys'] = names
            with self.assertRaises(ValueError):
                parse_config(data)
        saved = extended_scan(data=self.config(), query_keys=KEYS)
        for change in (lambda p: p.update(state='empty',digest=None,key_id=None),
                       lambda p: p.update(algorithm='sha256'), lambda p: p.update(digest='invalid')):
            broken = deepcopy(saved)
            change(broken['context']['apis'][0]['query_proof'])
            broken['evidence_digest'] = evidence_digest(broken)
            self.assertFalse(assess_reuse(broken, **requirements_v3(broken))['compatible'])

    def test_old_contexts_are_not_upgraded(self):
        root = Path(__file__).resolve().parents[3] / 'docs/research/2026-11-13-policy-contract/runs'
        for folder, file in (('product-v2','fixture-v2.json'), ('product-v3','fixture-v3.json'),
                             ('review-final','fixture-v3.json'), ('review-final','query-fixture.json')):
            fixture = json.loads((root/folder/file).read_text(encoding='utf-8'))
            self.assertEqual(assess_reuse(fixture['scan'], **fixture['requirements']), fixture['expected'])
        saved = extended_scan(data=self.config(), query_keys=KEYS)
        saved['execution']['runtime_version'] = 'configured/4'
        saved['context']['version'] = 3
        for api in saved['context']['apis']:
            api.pop('query_proof')
            api['query'] = [[key, None] for key, _ in api['query']]
        saved['evidence_digest'] = evidence_digest(saved)
        self.assertEqual(assess_reuse(saved, **requirements_v3(saved))['reasons'], ['query_values_not_preserved'])

    def test_legacy_bundle_imports_without_query_module(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            for name in ('__init__.py','targets.py','evidence.py','guard/__init__.py','guard/boundary.py',
                         'scanner/__init__.py','scanner/run.py','scanner/http.py'):
                dest = Path(directory) / 'ap_eye' / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root/name, dest)
            code = 'import sys; sys.path.insert(0, sys.argv[1]); from ap_eye.scanner.run import ApprovedReadRun; from ap_eye.evidence import serialize_evidence'
            result = subprocess.run([sys.executable,'-I','-B','-c',code,directory], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
