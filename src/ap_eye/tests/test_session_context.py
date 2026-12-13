"""The operations adapter binds a real ES anchor and sends a bounded, private summary."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.ops.session_context import enrich
from ap_eye.model.stage2 import prepare_input
from ap_eye.screening.ownership import Ownership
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

    def test_enrich_uses_env_or_startup_ownership_snapshot(self):
        request_id = 'c' * 32
        cfg = {
            'owners': {'GET /api/docs/{id}': {'owner': '/writer'}},
            'logins': {'POST /api/signin': {'token': '/jwt', 'user': '/memberNo'}},
        }
        search = FakeES([
            doc(10, '/api/signin', 'login', method='POST', body={'jwt': JOHN, 'memberNo': 10}),
            doc(11, '/api/docs/2', request_id, auth=JOHN, body={'id': 2, 'writer': 20}),
        ])
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / 'ownership.json'
            cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
            snapshot = Ownership(cfg)
            with patch.dict(os.environ, {'AP_EYE_OWNERSHIP': str(cfg_path)}), \
                 patch('ap_eye.ops.session_context.es_search', return_value=search):
                from_env = enrich(prepared, request_id)
                from_none = enrich(prepared, request_id, ownership=None)
        # 파일이 삭제된 뒤에도 기동 시점 Ownership 스냅샷으로 동일하게 동작한다(#244 패턴)
        with patch('ap_eye.ops.session_context.es_search', return_value=search):
            from_snapshot = enrich(prepared, request_id, ownership=snapshot)

        self.assertEqual(from_env['session']['events'][1]['resp']['owner_source'], 'config')
        self.assertEqual(from_env['session']['events'][1]['resp']['owner_is_other'], 1)
        self.assertEqual(from_snapshot['session']['actors']['A1']['source'], 'config')
        self.assertEqual(from_snapshot['session']['events'][1]['resp']['owner_source'], 'config')
        self.assertNotIn('owners', from_none['session']['events'][1].get('resp', {}))
