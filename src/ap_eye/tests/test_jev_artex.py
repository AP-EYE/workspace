"""Verify external-input projection and honest evaluation of weak ARTEX labels."""
import importlib.util
import json
from pathlib import Path
import unittest

from ap_eye.research.jev_artex import Projection, artex_templates, summarize


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.project = Projection(b'unit-test-only')

    def test_secrets_and_strings_not_exported(self):
        raw = {'password': 'supersecret', 'nested': {'access_token': 'privatejwt',
               'text': 'arbitrary-private-text', 'id': 7}, 'email': 'person@example.com'}
        sanitized = self.project.value(raw)
        wire = json.dumps(sanitized)
        for secret in ('supersecret', 'privatejwt', 'arbitrary-private-text', 'person@example.com'):
            self.assertNotIn(secret, wire)
        self.assertEqual(sanitized['password'], '[REDACTED]')
        self.assertEqual(sanitized['nested']['access_token'], '[REDACTED]')
        self.assertEqual(sanitized['nested']['id'], self.project.value('7', 'id'))

    def test_non_json_does_not_export_raw_text(self):
        body = self.project.body({'content': 'password=privateplaintext', 'bytes': 25, 'logged': True})
        self.assertNotIn('privateplaintext', json.dumps(body))
        self.assertEqual(body['non_json_characters'], 25)

    def test_oversize_arrays_are_marked(self):
        body = self.project.value(list(range(10)))
        self.assertEqual(len(body['items']), 4)
        self.assertEqual(body['omitted_items'], 6)

    def test_artifact_verifier_detects_a_dynamic_path_value_in_history(self):
        root = Path(__file__).resolve().parents[3]
        path = root / 'docs/research/2026-12-04-jev-artex/verify.py'
        spec = importlib.util.spec_from_file_location('verify_jev_artifacts', path)
        verifier = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(verifier)
        raw_path = '/api/user/orders'
        source = {'url': {'path': raw_path}, 'http': {'request': {'method': 'GET'}}, '@timestamp': 't'}
        safe = {'path': self.project.paths.path(raw_path, 'GET'), 'method': 'GET', 'timestamp': 't'}
        previous = {**safe, 'path': raw_path}
        rows = [{'request_id': 'one', 'payload': {'state': {
            'current_request': safe, 'previous_requests_same_run': [previous],
        }}}]
        sources = {'one': (source, [source])}
        templates = artex_templates()
        self.assertEqual(verifier.unsafe_path_observations(rows, sources, templates), 1)
        previous['path'] = safe['path']
        self.assertEqual(verifier.unsafe_path_observations(rows, sources, templates), 0)

    def test_uncertain_labels_not_counted_as_normals(self):
        labels = [{'request_id': 'a', 'app': 'demo', 'outcome': 'confirmed_exposure'},
                  {'request_id': 'b', 'app': 'demo', 'outcome': 'inconclusive'}]
        rows = [{'request_id': 'a', 'choice': 'insufficient', 'review_at_005': True, 'usage': {'input_tokens': 10}},
                {'request_id': 'b', 'choice': 'suspect', 'review_at_005': True, 'usage': {'input_tokens': 20}}]
        summary = summarize(rows, labels)
        self.assertEqual(summary['confirmed_exposure_suspect'], 0)
        self.assertEqual(summary['confirmed_exposure_insufficient'], 1)
        self.assertIsNone(summary['precision'])
        self.assertIsNone(summary['false_positive_rate'])
        self.assertEqual(summary['known_input_tokens'], 30)


if __name__ == '__main__':
    unittest.main()
