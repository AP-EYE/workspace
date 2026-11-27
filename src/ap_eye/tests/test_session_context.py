"""The operations adapter binds a real ES anchor and sends a bounded, private summary."""
import json
import unittest
from unittest.mock import patch

from ap_eye.ops.session_context import enrich
from ap_eye.model.stage2 import prepare_input
from ap_eye.tests.test_collector_session import FakeES, JOHN, doc


class SessionContextTests(unittest.TestCase):
    def test_anchor_login_own_and_foreign_reach_model_without_raw_identifiers(self):
        request_id = 'a' * 32
        search = FakeES([
            doc(10, '/api/products', 'recon'),
            doc(11, '/api/auth/login', 'login', method='POST', body={'token': JOHN, 'user': {'id': 2}}),
            doc(12, '/api/users/2', 'own', auth=JOHN, body={'user': {'id': 2}}),
            doc(13, '/api/users/1', request_id, auth=JOHN, body={'user': {'id': 1, 'email': 'secret@example.com'}}),
        ])
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})
        with patch('ap_eye.ops.session_context.es_search', return_value=search):
            result = enrich(prepared, request_id)
        self.assertEqual(result['schema_version'], 'ap-eye.stage2-input/2')
        self.assertTrue(any(event.get('anchor') for event in result['session']['events']))
        self.assertTrue(any(event['phase'] == 'auth' for event in result['session']['events']))
        raw = json.dumps(result, ensure_ascii=False)
        self.assertNotIn('secret@example.com', raw)
        self.assertNotIn('hmac:', raw)
        self.assertLessEqual(len(raw.encode()), 32768)

    def test_missing_anchor_waits_instead_of_sending_partial_input(self):
        with patch('ap_eye.ops.session_context.es_search', return_value=FakeES([])):
            with self.assertRaises(LookupError):
                enrich(prepare_input({'status': 'ok', 'decision': 'suspect'}), 'b' * 32)
