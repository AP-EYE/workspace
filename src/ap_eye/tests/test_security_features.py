"""Security-only filtered input contract and request-level candidate tests."""
import unittest
from pathlib import Path
from shutil import which
from subprocess import run

from ap_eye.analyzers.security_features import filter_event, evaluate_filtered


class SecurityFeatureTests(unittest.TestCase):
    def test_raw_request_is_reduced_to_safe_features_before_rule_evaluation(self):
        event = {'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                 'path': '/private/../secret-unique', 'query': 'token=secret-unique',
                 'status': 200, 'actor': None, 'duration_ms': 12.5,
                 'request': {'content_type': 'application/json', 'bytes': 8,
                             'logged': 'full', 'content': {'password': 'secret-unique'}},
                 'response': {'content_type': 'text/html', 'bytes': 4,
                              'logged': 'skipped', 'content': 'secret-unique'}}
        features = filter_event(event)
        self.assertTrue(features['features']['path_traversal'])
        self.assertTrue(features['features']['has_query'])
        self.assertEqual(features['features']['duration_ms'], 12.5)
        self.assertEqual(features['features']['request_body_bytes'], 8)
        self.assertEqual(features['features']['request_body_logged'], 'full')
        self.assertEqual(features['features']['response_body_logged'], 'skipped')
        self.assertNotIn('secret-unique', str(features))
        self.assertNotIn('actor', str(features))
        self.assertEqual(evaluate_filtered(features)['status'], 'alert')

    def test_filtered_rule_refuses_raw_fields(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/../private', 'query': '', 'status': 200})
        data['query'] = 'token=raw-secret'
        with self.assertRaises(ValueError):
            evaluate_filtered(data)

    def test_invalid_path_is_undecided_not_clean(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/%FF', 'query': '', 'status': 400})
        self.assertEqual(evaluate_filtered(data)['status'], 'insufficient_data')
        self.assertIsNone(evaluate_filtered(data)['matched'])

    def test_no_path_marker_is_not_a_security_clear_verdict(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/records/123', 'query': 'id=1', 'status': 200})
        self.assertEqual(evaluate_filtered(data)['status'], 'no_match')

    def test_double_slash_path_does_not_lose_traversal_segment(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '//../private', 'query': '', 'status': 200})
        self.assertTrue(data['features']['path_traversal'])
        self.assertEqual(evaluate_filtered(data)['status'], 'alert')

    def test_forbids_malformed_feature_value(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/../private', 'query': '', 'status': 200})
        data['features']['path_traversal'] = 'true'
        with self.assertRaises(ValueError):
            evaluate_filtered(data)
        data['features']['path_traversal'] = True
        data['features']['request_body_logged'] = ['private']
        with self.assertRaises(ValueError):
            evaluate_filtered(data)

    def test_single_and_double_percent_encoded_traversal_alerts(self):
        for path in ('/api/%2e%2e/x', '/api/%252e%252e/x'):
            data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                                 'path': path, 'query': '', 'status': 200})
            self.assertEqual(evaluate_filtered(data)['status'], 'alert', path)

    def test_triple_percent_encoded_traversal_is_undecided(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/%25252e%25252e/x', 'query': '', 'status': 200})
        self.assertEqual(evaluate_filtered(data)['status'], 'insufficient_data')

    def test_backslash_traversal_is_detected(self):
        data = filter_event({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                             'path': '/api/..\\secret', 'query': '', 'status': 200})
        self.assertTrue(data['features']['path_traversal'])
        self.assertEqual(evaluate_filtered(data)['status'], 'alert')

    @unittest.skipUnless(which('node'), 'Node.js required for security UI')
    def test_security_signal_renders_in_operations_ui(self):
        script = Path(__file__).with_name('security_ui.mjs')
        result = run([which('node'), str(script)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
