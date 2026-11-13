"""Filtered security signal integration on a separate test DB."""
import json
import unittest

from ap_eye.tests import test_ops
from ap_eye.tests.test_inventory_store import database_up
from ap_eye.tests.test_ops_integration import SPEC, real_gateway_body


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class SecurityOpsTests(unittest.TestCase):
    def setUp(self):
        test_ops.OpsServerTests.setUp(self)

    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def test_import_exposes_filtered_security_alert_without_raw_fields_or_login(self):
        client = self.login('root')
        self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
        raw = '\n'.join(json.dumps({'time': f'2026-11-13T00:00:0{i}Z', 'method': 'GET',
                                    'path': path, 'query': 'token=private-unique-canary', 'status': 200,
                                    'request': {'headers': {}, 'body': {'logged': 'full',
                                                                        'content': 'private-unique-canary'}}})
                        for i, path in enumerate(('/api/records/123', '/api/records/..')))
        result = client.post('/api/inputs/gateway', json=real_gateway_body(raw))
        self.assertEqual(result.status_code, 200, result.text)
        overview = client.get('/api/operations').json()
        security = overview['input']['traffic']['payload']['security']
        self.assertEqual(security['evaluated'], 2)
        self.assertEqual(security['alert_count'], 1)
        self.assertEqual(security['alerts'][0]['rule_id'], 'path_traversal_attempt')
        self.assertNotIn('private-unique-canary', json.dumps(overview))
        self.assertEqual(overview['input']['traffic']['payload']['anonymous'], 2)
        fresh = client.get('/api/traffic/security')
        self.assertEqual(fresh.status_code, 200, fresh.text)
        self.assertEqual(fresh.json()['security']['alert_count'], 1)
        self.assertFalse(fresh.json()['stale'])
        self.assertEqual(self.client().get('/api/traffic/security').status_code, 401)

    def test_auto_ingest_retains_only_filtered_alert_and_is_idempotent(self):
        import tempfile
        from pathlib import Path
        from ap_eye.inventory.store import connect
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            payload = {'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                       'path': '/unmapped/../private-unique-canary', 'status': 200,
                       'query': 'password=private-unique-canary',
                       'request': {'headers': {}, 'body': {'content': 'private-unique-canary'}}}
            path.write_text(json.dumps(payload) + '\n', encoding='utf-8')
            first = ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')
            self.assertEqual(first['parsed'], 1)
            with connect(test_ops.DSN) as conn:
                row = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic'").fetchone()['payload']
            self.assertEqual(row['security']['alert_count'], 1)
            self.assertNotIn('private-unique-canary', json.dumps(row))
            second = ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')
            self.assertEqual(second['parsed'], 0)
            with connect(test_ops.DSN) as conn:
                latest = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic'").fetchone()['payload']
            self.assertEqual(latest['security']['alert_count'], 1)

    def test_gap_recovery_does_not_reuse_old_security_alerts(self):
        import tempfile
        from pathlib import Path
        from ap_eye.inventory.store import connect
        from ap_eye.ops.auto_ingest import ingest_once, recover_gap, recovery_token, _cursor_id
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            first = {'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                     'path': '/api/../private', 'status': 200}
            path.write_text(json.dumps(first) + '\n', encoding='utf-8')
            self.assertEqual(ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')['parsed'], 1)
            path.write_text(json.dumps({'time': '2026-11-13T00:01:00Z', 'method': 'GET',
                                        'path': '/ok', 'status': 200}) + '\n', encoding='utf-8')
            self.assertEqual(ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')['state'], 'gap')
            with connect(test_ops.DSN) as conn:
                with conn.transaction():
                    recover_gap(conn, path, 'test', recovery_token(path))
                cursor = conn.execute("SELECT payload FROM ops_records WHERE id=%s",
                                      (_cursor_id(path, 'test'),)).fetchone()['payload']
            self.assertEqual(cursor['security']['alert_count'], 0)

    def test_recovered_gap_does_not_show_prior_generation_as_current(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from ap_eye.ops.server import create_app
        from ap_eye.inventory.store import connect
        from ap_eye.ops.auto_ingest import ingest_once, recover_gap, recovery_token
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(json.dumps({'time': '2026-11-13T00:00:00Z', 'method': 'GET',
                                        'path': '//../private', 'status': 200}) + '\n', encoding='utf-8')
            ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')
            with patch.dict(os.environ, {'AP_EYE_AUTO_INGEST': '1', 'AP_EYE_GATEWAY_LOG': str(path),
                                          'AP_EYE_TRAFFIC_SOURCE': 'security-fixture'}):
                self.app = create_app(test_ops.DSN, test_source='security-test')
                admin = self.login('root')
                self.assertEqual(admin.get('/api/operations').json()['input']['traffic']['payload']['security']['alert_count'], 1)
                path.write_text(json.dumps({'time': '2026-11-13T00:01:00Z', 'method': 'GET',
                                            'path': '/ok', 'status': 200}) + '\n', encoding='utf-8')
                self.assertEqual(ingest_once(test_ops.DSN, path, 'security-fixture', test_source='security-test')['state'], 'gap')
                with connect(test_ops.DSN) as conn:
                    with conn.transaction():
                        recover_gap(conn, path, 'test', recovery_token(path))
                overview = admin.get('/api/operations').json()
                self.assertTrue(overview['input']['traffic']['security_stale'])
                self.assertIsNone(overview['input']['traffic']['payload']['security'])
                security = admin.get('/api/traffic/security').json()
                self.assertTrue(security['stale'])
                self.assertIsNone(security['security'])
