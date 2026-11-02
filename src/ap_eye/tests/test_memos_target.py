"""Fixture source isolation and resource ownership regressions."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from fastapi.testclient import TestClient

from ap_eye.inventory.store import connect
from ap_eye.ops.operations import real_traffic
from ap_eye.ops.server import create_app, serve
from ap_eye.tests import run_memos_target as target, test_ops
from ap_eye.tests.test_inventory_store import DSN, database_up


class ResourceOwnershipTests(unittest.TestCase):
    def test_empty_test_source_and_shared_persistent_database_are_rejected(self):
        with self.assertRaises(ValueError):
            create_app(DSN, test_source='')
        with patch('ap_eye.ops.server.connect') as db:
            with self.assertRaises(ValueError):
                serve('postgresql://localhost/ap_eye_test', test_source='Memos')
            db.assert_not_called()

    def test_test_mode_rejects_an_operational_database_before_connecting(self):
        with patch('ap_eye.ops.server.connect') as db:
            with self.assertRaises(ValueError):
                create_app('postgresql://localhost/ap_eye', test_source='Memos')
            db.assert_not_called()

    def test_cleanup_checks_all_labels_before_removing_anything(self):
        wrong = Mock(returncode=0, stdout=json.dumps([{'Config': {'Labels': {target.LABEL: 'another-run'}}}]))
        with patch.object(target.subprocess, 'run', return_value=wrong), patch.object(target, 'docker') as docker:
            with self.assertRaises(ValueError):
                target.cleanup({'run_id': 'a' * 12})
            docker.assert_not_called()

    def test_a_stopped_container_cannot_reuse_old_credentials(self):
        with patch.object(target, 'owned', return_value={'State': {'Running': False}}):
            with self.assertRaises(ValueError):
                target.active({'run_id': 'a' * 12, 'status': 'ready'})


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class FixtureSourceTests(unittest.TestCase):
    setUp = test_ops.OpsServerTests.setUp

    def client(self, source='Memos 0.9.0'):
        client = TestClient(create_app(DSN, test_source=source), base_url='http://127.0.0.1')
        response = client.post('/api/login', json={'username': 'root', 'password': test_ops.PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertIn('ap_eye_test_session=', response.headers['set-cookie'])
        self.assertNotIn('ap_eye_session=', response.headers['set-cookie'])
        return client

    def test_fixture_source_cannot_be_promoted_and_is_excluded_from_operational_reads(self):
        client = self.client()
        record = {'time': '2026-10-31T00:00:00Z', 'method': 'GET', 'path': '/api/memo/6', 'status': 403}
        body = {'text': json.dumps(record), 'source_name': 'pretend-production', 'confirmed_real': True}
        self.assertEqual(client.post('/api/inputs/gateway', json=body).status_code, 400)
        body['confirmed_real'] = False
        self.assertEqual(client.post('/api/inputs/gateway', json=body).status_code, 200)
        data = client.get('/api/operations').json()
        payload = data['input']['traffic']['payload']
        self.assertEqual((payload['environment'], payload['source_name'], payload['confirmed_real']),
                         ('test', 'Memos 0.9.0', False))
        with connect(DSN) as conn:
            self.assertIsNone(real_traffic(conn))
        chart = client.get('/api/traffic/chart?source=imported').json()
        self.assertEqual((chart['environment'], chart['total']), ('test', 1))

    def test_old_local_observations_are_labelled_and_environment_is_available_before_login(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'access.log'
            path.write_text(json.dumps({'time': '2000-01-01T00:00:00Z', 'method': 'GET', 'path': '/api/status', 'status': 200}) + '\n', encoding='utf-8')
            with patch.dict('os.environ', {'AP_EYE_GATEWAY_LOG': str(path)}):
                app = create_app(DSN, test_source='Memos 0.9.0')
                client = TestClient(app)
                self.assertEqual(client.get('/api/environment').json(), {'kind': 'test', 'source': 'Memos 0.9.0'})
                client.post('/api/login', json={'username': 'root', 'password': test_ops.PASSWORD})
                result = client.get('/api/traffic/chart?source=local').json()
                self.assertTrue(result['observation_stale'])
                self.assertEqual(result['source_name'], 'Memos 0.9.0')
                self.assertEqual(client.post('/api/inputs/gateway-local', json={}).status_code, 200)
                self.assertFalse(client.get('/api/operations').json()['input']['traffic']['payload']['confirmed_real'])


if __name__ == '__main__':
    unittest.main()
