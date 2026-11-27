"""Passive planning and receiver-side enforcement counterexamples for #147."""
import copy
import threading
import time
import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from ap_eye.scanner.candidates import discover, build_plan
from ap_eye.targets import parse_config
from ap_eye.guard import ScanBoundary, ScopeDenied
from ap_eye.tests.test_configured_scan import configuration, SECRETS
from ap_eye.tests import test_configured_scan as http_tests
from ap_eye.tests.test_inventory_store import database_up
from ap_eye.tests import test_ops


def scope(port=1):
    data = configuration(port)
    data.pop('apis')
    for i, a in enumerate(data['accounts']):
        a['auth']['env'] = ['AP_EYE_TARGET_OWNER', 'AP_EYE_TARGET_READER'][i]
    return {**data, 'allow_paths': ['/notes/*'], 'exclude_paths': []}


ROWS = [{'api_id': 'GET /notes/{id}', 'path': '/notes/{id}', 'method': 'GET',
         'sources': ['openapi', 'traffic'], 'host': ''}]
EVENTS = [{'api_id': 'GET /notes/{id}', 'record_id': '9', 'status': 200}]


def selection():
    return {'api_id': ROWS[0]['api_id'], 'object': configuration()['apis'][0]['objects'][0],
            'response': configuration()['apis'][0]['response'], 'policy_source': 'fixture private memo setting',
            'policy_confirmed': True}


class CandidateTests(unittest.TestCase):
    def test_passive_sources_and_uncertainty(self):
        with patch('http.client.HTTPConnection') as network:
            result = discover(scope(), ROWS, EVENTS)
        network.assert_not_called()
        self.assertEqual(result['requests_sent'], 0)
        self.assertEqual(result['candidates'][0]['observed_ids'], ['9'])
        self.assertIn('access_policy', result['candidates'][0]['unconfirmed'])

    def test_exclusions_and_side_effects(self):
        rows = ROWS + [{**ROWS[0], 'path': '/notes/resetPassword', 'api_id': 'GET /notes/resetPassword'},
                       {**ROWS[0], 'host': 'evil.example'}]
        result = discover(scope(), rows, EVENTS)
        self.assertEqual(len(result['candidates']), 1)
        self.assertEqual(len(result['excluded']), 2)
        self.assertFalse(discover({**scope(), 'exclude_paths': ['/notes/*']}, ROWS, EVENTS)['candidates'])

    def test_unknown_policy_cannot_become_permission(self):
        for change in ({'policy_confirmed': False}, {'policy_source': ''}):
            selected = {**selection(), **change}
            config, provenance = build_plan(scope(), [selected], discover(scope(), ROWS, EVENTS), 'root')
            self.assertIsNone(parse_config(config).apis[0].objects[0].policy)
            self.assertFalse(provenance[0]['policy_confirmed'])

    def test_substituted_object_path_is_checked_against_exclusions(self):
        excluded = {**scope(), 'exclude_paths': ['/notes/9']}
        available = discover(excluded, ROWS, EVENTS)
        self.assertEqual(len(available['candidates']), 1)  # the template itself is not excluded
        with patch('http.client.HTTPConnection') as network:
            with self.assertRaises(ValueError):
                build_plan(excluded, [selection()], available, 'root')
        network.assert_not_called()
        build_plan({**scope(), 'exclude_paths': ['/notes/8']}, [selection()], available, 'root')
        with self.assertRaises(ValueError):  # a path outside allow_paths is refused too
            build_plan({**scope(), 'allow_paths': ['/notes/1']}, [selection()], available, 'root')

    def test_scope_rejects_foreign_host_write_and_invalid_limits(self):
        for change in ({'base_url': 'https://example.com'}, {'max_requests': 201},
                       {'max_duration_seconds': 61}, {'allow_paths': []}, {'request_interval_ms': -1}):
            with self.assertRaises((ValueError, KeyError)):
                discover({**scope(), **change}, ROWS, EVENTS)
        bad = selection(); bad['api_id'] = 'POST /notes/{id}'
        with self.assertRaises(KeyError):
            build_plan(scope(), [bad], discover(scope(), ROWS, EVENTS), 'root')


class CandidateBoundaryTests(unittest.TestCase):
    setUpClass = classmethod(http_tests.ScanHTTPTests.setUpClass.__func__)
    tearDownClass = classmethod(http_tests.ScanHTTPTests.tearDownClass.__func__)
    setUp = http_tests.ScanHTTPTests.setUp

    def test_rate_deadline_and_unknown_policy(self):
        from ap_eye.scan import scan_target
        data = copy.deepcopy(self.data)
        data['request_interval_ms'] = 150
        data['apis'][0]['objects'][0].pop('policy')
        start = time.monotonic()
        result = scan_target(parse_config(data), approved=True, environ=SECRETS)
        self.assertEqual(result['findings'][0]['verdict'], '보류')
        self.assertGreaterEqual(time.monotonic() - start, .14)
        boundary = ScanBoundary(parse_config(data), approved=True, environ=SECRETS)
        boundary.read('notes', 9, 'writer')
        boundary._deadline = time.monotonic() + .02
        with self.assertRaises(ScopeDenied):
            boundary.read('notes', 9, 'reader')
        self.assertEqual(len(self.calls), 3)

    def test_deadline_holds_even_if_rate_wait_wakes_early(self):
        # Coarse OS timers (Windows ~15.6ms) can end the rate-limit wait while the
        # clock still shows budget left; the request after it must still be refused.
        class EarlyWake(threading.Event):
            def wait(self, timeout=None):
                return self.is_set()
        data = {**copy.deepcopy(self.data), 'request_interval_ms': 5000}
        boundary = ScanBoundary(parse_config(data), approved=True, environ=SECRETS)
        boundary.read('notes', 9, 'writer')
        boundary._cancelled = EarlyWake()
        boundary._deadline = time.monotonic() + 1  # next slot (5s) is past the deadline
        with self.assertRaises(ScopeDenied) as denied:
            boundary.read('notes', 9, 'reader')
        self.assertEqual(denied.exception.reason, 'time_budget_exceeded')
        self.assertEqual(len(self.calls), 1)

    def test_request_interval_holds_even_if_rate_wait_wakes_early(self):
        class HalfWake(threading.Event):  # wakes after half the requested time
            def wait(self, timeout=None):
                time.sleep(timeout / 2)
                return self.is_set()
        data = {**copy.deepcopy(self.data), 'request_interval_ms': 200}
        boundary = ScanBoundary(parse_config(data), approved=True, environ=SECRETS)
        boundary.read('notes', 9, 'writer')
        slot = boundary._next_request
        boundary._cancelled = HalfWake()
        boundary.read('notes', 9, 'reader')
        self.assertGreaterEqual(time.monotonic(), slot)
        self.assertEqual(len(self.calls), 2)

    def test_receiver_sees_only_approved_requests(self):
        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS)
        for args, kwargs in [(('notes', 9, 'reader'), {'method': 'POST'}),
                             (('notes', 9, 'unknown'), {}), (('other-host/path', 9, 'reader'), {}),
                             (('notes', 99, 'reader'), {})]:
            with self.assertRaises(ScopeDenied):
                boundary.read(*args, **kwargs)
        self.assertEqual(self.calls, [])
        boundary.read('notes', 9, 'writer'); boundary.read('notes', 9, 'reader')
        with self.assertRaises(ScopeDenied):
            boundary.read('notes', 9, 'reader')
        self.assertEqual(len(self.calls), 2)
        boundary.cancel()
        with self.assertRaises(ScopeDenied):
            boundary.read('notes', 9, 'reader')
        self.assertEqual(len(self.calls), 2)

    def test_cancel_during_last_request_is_not_a_completed_run(self):
        from ap_eye.ops.operations import honor_cancel
        boundary = ScanBoundary(parse_config(self.data), approved=True, environ=SECRETS)
        boundary.read('notes', 9, 'writer'); boundary.read('notes', 9, 'reader')
        done = {'requests_sent': 2, 'execution': {}, 'findings': [{'verdict': 'BOLA'}]}
        self.assertIs(honor_cancel(done, boundary), done)
        boundary.cancel()
        result = honor_cancel(done, boundary)
        self.assertEqual((result['reason'], result['incomplete'], result['findings'], result['requests_sent']),
                         ('run_cancelled', True, [], 2))
        self.assertEqual(len(self.calls), 2)

    def test_cancel_interrupts_rate_wait_and_no_request_after_ack(self):
        boundary = ScanBoundary(parse_config({**self.data, 'request_interval_ms': 3000}), approved=True, environ=SECRETS)
        boundary.read('notes', 9, 'writer')
        errors = []
        def read():
            try: boundary.read('notes', 9, 'reader')
            except ScopeDenied as e: errors.append(e.reason)
        worker = threading.Thread(target=read); worker.start()
        time.sleep(.1); boundary.cancel(); worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ['run_cancelled'])
        self.assertEqual(len(self.calls), 1)


@unittest.skipUnless(database_up(), 'separate test PostgreSQL required')
class CandidateApiTests(unittest.TestCase):
    setUp = test_ops.OpsServerTests.setUp
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def test_background_ack_arrives_while_execution_is_blocked(self):
        import socket
        import httpx
        import uvicorn
        admin = self.login('root')
        config = configuration(); config['accounts'] = scope()['accounts']
        key = admin.post('/api/scans/preview', json={'config':config}).json()['plan_id']
        entered, release = threading.Event(), threading.Event()
        def execute(*args, **kwargs):
            entered.set()
            if not release.wait(10): raise AssertionError('execution gate timed out')
            return {'requests_sent':2, 'execution':{}, 'findings':[]}
        listener = socket.socket(); listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(self.app, log_level='error', lifespan='off'))
        worker = threading.Thread(target=lambda:server.run(sockets=[listener]), daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started:
                self.assertLess(time.monotonic(), deadline); time.sleep(.02)
            with patch('ap_eye.ops.operations.scan_target', side_effect=execute), patch.dict('os.environ', {'AP_EYE_TARGET_OWNER':'one', 'AP_EYE_TARGET_READER':'two'}), httpx.Client(base_url=f'http://127.0.0.1:{port}', cookies=dict(admin.cookies), timeout=3) as client:
                response = client.post('/api/scans/run', json={'plan_id':key, 'approved':True, 'background':True})
                self.assertEqual(response.status_code, 202)
                self.assertTrue(entered.wait(3))
                self.assertFalse(release.is_set())
                run_id = response.json()['id']
                records = client.get('/api/scans').json()['scans']
                self.assertEqual(next(r for r in records if r['id'] == run_id)['payload']['status'], 'running')
                self.assertEqual(client.post('/api/scans/run', json={'plan_id':key, 'approved':True, 'background':True}).status_code, 409)
                release.set()
                deadline = time.monotonic() + 5
                while True:
                    records = client.get('/api/scans').json()['scans']
                    record = next(r for r in records if r['id'] == run_id)
                    if record['payload']['status'] == 'completed': break
                    self.assertLess(time.monotonic(), deadline); time.sleep(.02)
                self.assertEqual(sum(r['id'] == run_id for r in records), 1)
        finally:
            release.set(); server.should_exit = True; worker.join(10); listener.close()

    def test_cancel_accepted_during_last_request_is_stored_as_cancelled(self):
        admin = self.login('root')
        config = configuration(); config['accounts'] = scope()['accounts']
        key = admin.post('/api/scans/preview', json={'config': config}).json()['plan_id']
        def execute(*args, **kwargs):
            kwargs['boundary'].cancel()  # cancel arrives while the last request is in flight
            return {'requests_sent': 2, 'execution': {}, 'findings': [{'verdict': 'BOLA'}]}
        with patch('ap_eye.ops.operations.scan_target', side_effect=execute), patch.dict('os.environ', {'AP_EYE_TARGET_OWNER': 'one', 'AP_EYE_TARGET_READER': 'two'}):
            response = admin.post('/api/scans/run', json={'plan_id': key, 'approved': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()['status'], response.json()['result']['incomplete'],
                          response.json()['result']['findings']), ('cancelled', True, []))
        row = next(r for r in admin.get('/api/scans').json()['scans'] if r['payload'].get('plan_id') == key)
        self.assertEqual((row['payload']['status'], row['payload']['result']['incomplete']), ('cancelled', True))

    def test_history_exposes_running_then_terminal_status_on_the_same_record(self):
        admin = self.login('root')
        viewer = self.login('view')
        self.assertEqual(self.client().get('/api/scans').status_code, 401)
        config = configuration()
        config['accounts'] = scope()['accounts']
        for failed in (False, True):
            key = admin.post('/api/scans/preview', json={'config':config}).json()['plan_id']
            entered, release = threading.Event(), threading.Event()
            responses = []
            def execute(*args, **kwargs):
                entered.set()
                if not release.wait(5):
                    raise AssertionError('test did not release scan')
                if failed:
                    raise ValueError('private transport detail')
                return {'requests_sent':2, 'execution':{}, 'findings':[]}
            with patch('ap_eye.ops.operations.scan_target', side_effect=execute), patch.dict('os.environ', {'AP_EYE_TARGET_OWNER':'one', 'AP_EYE_TARGET_READER':'two'}):
                worker = threading.Thread(target=lambda: responses.append(admin.post('/api/scans/run', json={'plan_id':key, 'approved':True})))
                worker.start()
                try:
                    self.assertTrue(entered.wait(5))
                    running = next(r for r in viewer.get('/api/scans').json()['scans'] if r['payload'].get('plan_id') == key)
                    self.assertEqual(running['payload']['status'], 'running')
                    self.assertEqual(running['payload']['expected_requests'], 2)
                finally:
                    release.set(); worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(responses[0].status_code, 400 if failed else 200)
            rows = [r for r in viewer.get('/api/scans').json()['scans'] if r['payload'].get('plan_id') == key]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['id'], running['id'])
            self.assertEqual(rows[0]['payload']['status'], 'failed' if failed else 'completed')
            self.assertNotIn('private transport detail', str(rows))

    def test_registered_targets_are_admin_only_and_never_return_credentials(self):
        admin = self.login('root')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'target.json'
            data = configuration()
            data['accounts'] = scope()['accounts']
            path.write_text(json.dumps(data), encoding='utf-8')
            with patch.dict('os.environ', {'AP_EYE_TARGET_PROFILE':str(path), 'AP_EYE_TARGET_OWNER':'never-expose-this-cookie'}):
                self.assertEqual(self.login('view').get('/api/scans/targets').status_code, 403)
                response = admin.get('/api/scans/targets')
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn('never-expose-this-cookie', response.text)
                target = response.json()['targets'][0]
                self.assertEqual(target['base_url'], data['base_url'])
                self.assertTrue(target['accounts'][0]['configured'])
                self.assertFalse(target['accounts'][1]['configured'])
                self.assertEqual(target['accounts'][0]['principal'], '42')
            with patch.dict('os.environ', {'AP_EYE_TARGET_PROFILE':''}):
                self.assertEqual(admin.get('/api/scans/targets').json(), {'targets':[]})

    def test_admin_preview_policy_hold_and_single_use(self):
        admin = self.login('root')
        payload = {'scope': {**scope(), 'allow_paths': ['/a']}}
        self.assertEqual(self.login('view').post('/api/scans/candidates', json=payload).status_code, 403)
        discovery = admin.post('/api/scans/candidates', json=payload)
        self.assertEqual(discovery.status_code, 200, discovery.text)
        selected = {**selection(), 'api_id': 'GET /a', 'policy_confirmed': False}
        preview = admin.post('/api/scans/candidates/preview', json={**payload, 'selections': [selected]})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIsNone(preview.json()['apis'][0]['policy'])
        key = preview.json()['plan_id']
        self.assertEqual(admin.post('/api/scans/run', json={'plan_id': key}).status_code, 400)
        with patch('ap_eye.ops.operations.scan_target', return_value={'requests_sent': 2, 'execution': {}, 'findings': []}), patch.dict('os.environ', {'AP_EYE_TARGET_OWNER':'one', 'AP_EYE_TARGET_READER':'two'}):
            result = admin.post('/api/scans/run', json={'plan_id': key, 'approved': True})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['result']['execution']['scanner'], 'candidate-discovery')
        self.assertEqual(admin.post('/api/scans/run', json={'plan_id': key, 'approved': True}).status_code, 409)
