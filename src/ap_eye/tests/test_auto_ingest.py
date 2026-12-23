"""#117: unattended ingestion must not be driven by dashboard reads."""
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

from ap_eye.inventory.store import connect, upsert_api
from ap_eye.ops.server import create_app
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests import test_ops
from ap_eye.tests.sample_rules import fixed_rules as legacy_rules
from unittest.mock import Mock, patch
import unittest


def line(at, record_id):
    return (json.dumps({'time': at, 'method': 'GET', 'path': f'/api/records/{record_id}',
                        'status': 200, 'request': {'headers': {'authorization': 'hmac:person'},
                                                   'body': {'content': 'do-not-store-me'}}}) + '\n').encode()


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class AutomaticIngestTests(unittest.TestCase):
    def setUp(self):
        self._legacy_defaults = patch('ap_eye.ops.operations.load_rules', legacy_rules)
        self._legacy_defaults.start()
        self.addCleanup(self._legacy_defaults.stop)
        test_ops.OpsServerTests.setUp(self)
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def test_uploaded_log_replays_the_pipeline_without_replacing_observed_results(self):
        from fastapi.testclient import TestClient
        from ap_eye.screening.jev import JevPolicy, Projection
        from ap_eye.screening.prefilter import Prefilter

        api = TestClient(create_app(DSN, test_source='replay-test'), base_url='http://127.0.0.1')
        path = '/api/traffic/progress'
        self.assertEqual(api.get(path).status_code, 401)
        upload = 'upload-' + 'a' * 32
        progress = []
        self.assertEqual(api.post('/api/login', json={'username': 'ana', 'password': test_ops.PASSWORD}).status_code, 200)
        with connect(DSN) as conn:
            upsert_api(conn, 'GET', '/api/records/{id}', 'openapi')
        order = []

        def score(*args, **kwargs):
            if not order:
                progress.append(api.get(path, params={'replay': upload}).json()[0]['steps'])
            order.append('ml')
            return {'status': 'ok', 'anomalous': True, 'score': 2, 'threshold': 1}

        def jev(payload):
            if len(order) == 1:
                progress.append(api.get(path, params={'replay': upload}).json()[0]['steps'])
            order.append('jev')
            self.assertRegex(payload['state']['current_request']['path'], r'^/api/records/\{ref_[a-f0-9]{20}\}$')
            return {'choice': 'normal', 'probabilities': {'normal': 1}}

        client = Mock()
        client.screen.side_effect = jev
        screening = {'prefilter': Prefilter(), 'jev': (JevPolicy(), client),
                     'projection': Projection(), 'users': {}, 'history': {}}
        text = (line('2026-11-03T01:00:00Z', 1)
                + line('2026-11-03T01:05:00Z', 2).replace(b'"status": 200', b'"status": 403')).decode()
        endpoint = '/api/traffic/log-replays'
        with patch.dict('os.environ', {'AP_EYE_FIRST_STAGE': 'rules', 'AP_EYE_ML_MODE': 'window'}), \
             patch('ap_eye.ops.operations.screening_config', return_value=screening), \
             patch('ap_eye.ops.live_analysis.build_ml_result', side_effect=score):
            first = api.post(endpoint, json={'text': text, 'upload': upload})
            self.assertEqual(progress, [{'filter': 'done', 'ml': 'running'},
                                        {'filter': 'done', 'ml': 'done', 'jev': 'running'}])
            self.assertEqual(api.get(path).json(), [])
            self.assertEqual(api.get(path, params={'replay': 'unrelated'}).json(), [])
            latest = api.get(path, params={'replay': first.json()['id']}).json()
            self.assertEqual(len(latest), 2)
            self.assertEqual(latest[0]['steps'], {'filter': 'done', 'ml': 'skipped', 'jev': 'skipped'})
            self.assertEqual(set(latest[0]), {'analysis_id', 'job_id', 'run', 'steps', 'state'})
            viewer = TestClient(api.app, base_url='http://127.0.0.1')
            self.assertEqual(viewer.post('/api/login', json={'username': 'view', 'password': test_ops.PASSWORD}).status_code, 200)
            self.assertEqual(viewer.get(path, params={'replay': upload}).json(), [])
            second = api.post(endpoint, json={'text': text})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertNotEqual(first.json()['id'], second.json()['id'])
        self.assertEqual(order, ['ml', 'jev', 'ml', 'jev'])
        run = api.get(endpoint + '/' + first.json()['id'], params={'history': 'true'}).json()
        self.assertEqual((run['parsed'], run['evaluated']), (2, 2))
        self.assertEqual([row['payload']['routing']['reason'] for row in run['analyses']],
                         ['prefilter_drop', 'jev_normal'])
        self.assertEqual(run['analyses'][1]['payload']['screen']['anchor_jev']['choice'], 'normal')
        self.assertEqual(set(run['history']), {row['id'] for row in run['analyses']})
        self.assertEqual(api.get('/api/operations').json()['analyses'], [])
        with connect(DSN) as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='ingest_cursor'").fetchone()['n'], 0)

    def test_jev_runs_after_ml_and_only_for_remaining_requests(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.screening.jev import JevPolicy, Projection
        from ap_eye.screening.prefilter import Prefilter

        order = []

        def ml_result(*args, **kwargs):
            order.append('ml')
            score = 0 if len(order) == 1 else 2
            return {'status': 'ok', 'anomalous': score > 1, 'score': score, 'threshold': 1}

        def jev_result(payload):
            order.append('jev')
            self.assertEqual(payload['state']['current_request']['timestamp'], '2026-11-03T01:10:00Z')
            return {'choice': 'normal', 'probabilities': {'normal': 1}}

        client = Mock()
        client.screen.side_effect = jev_result
        screening = {'prefilter': Prefilter(), 'jev': (JevPolicy(), client),
                     'projection': Projection(), 'users': {}, 'history': {}}
        with connect(DSN) as conn:
            upsert_api(conn, 'GET', '/api/records/{id}', 'openapi')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(
                b''.join(line('2026-11-03T01:00:00Z', i) for i in range(1, 11))
                + line('2026-11-03T01:05:00Z', 11)
                + line('2026-11-03T01:10:00Z', 12)
                + line('2026-11-03T01:15:00Z', 13).replace(b'"status": 200', b'"status": 403')
            )
            with patch.dict('os.environ', {'AP_EYE_FIRST_STAGE': 'rules', 'AP_EYE_ML_MODE': 'window'}), \
                 patch('ap_eye.ops.live_analysis.build_ml_result', side_effect=ml_result):
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test', screening=screening)
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test', screening=screening)
        self.assertEqual(order, ['ml', 'ml', 'jev'])
        self.assertEqual(client.screen.call_count, 1)
        with connect(DSN) as conn:
            reasons = conn.execute(
                "SELECT payload->'routing'->>'reason' AS reason FROM ops_records "
                "WHERE kind='analysis' ORDER BY payload->>'start'").fetchall()
            self.assertEqual([r['reason'] for r in reasons], ['rule_hit', 'both_clear', 'jev_normal', 'prefilter_drop'])
            for kind in ('traffic', 'ingest_cursor'):
                stored = conn.execute('SELECT payload FROM ops_records WHERE kind=%s', (kind,)).fetchone()['payload']
                self.assertEqual([event.get('jev') for event in stored['events']], [None] * 11 + ['normal', None])
                self.assertNotIn('previous_requests_same_run', str(stored))

    def test_incremental_ingest_survives_restart_and_partial_line(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            first = line('2026-11-03T01:00:00Z', 1)
            second = line('2026-11-03T01:06:00Z', 2)
            path.write_bytes(first + second[:20])
            one = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(one['parsed'], 1)
            self.assertEqual(one['pending_bytes'], 20)
            with connect(DSN) as conn:
                row = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()
                self.assertEqual(len(row['payload']['events']), 1)
                self.assertNotIn('do-not-store-me', str(row))
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 0)
            with path.open('ab') as output:
                output.write(second[20:])
            two = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(two['parsed'], 1)
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 0)
            with connect(DSN) as conn:
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 1)
                latest = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC, id DESC LIMIT 1").fetchone()['payload']
                self.assertEqual(len(latest['events']), 2)
                self.assertEqual(latest['source_name'], 'trusted-gateway')
                self.assertEqual(latest['environment'], 'test')
                self.assertNotIn('hmac:person', str(latest))

    def test_origin_is_stored_only_as_rehashed_fingerprints(self):
        """#188·#234: 새 client 형식도 반영되고, 운영 저장에는 다시 해시한 지문과 종류만 남는다.

        #234부터 운영 1차 선별(semif)이 IP·UA 피처를 쓰므로 저장 이벤트에 출처를 남긴다.
        게이트웨이 지문 원문은 남기지 않는다(요청자처럼 다시 해시).
        """
        from ap_eye.ops.auto_ingest import ingest_once
        client = {'ip': 'hmac:ip-fingerprint', 'ip_kind': 'private', 'ua': 'hmac:ua-fingerprint', 'ua_kind': 'tool'}
        record = json.loads(line('2026-11-03T01:00:00Z', 1))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(json.dumps({**record, 'client': client}) + '\n', encoding='utf-8')
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual((result['parsed'], result['failed']), (1, 0))
            with connect(DSN) as conn:
                payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
            for value in ('ip-fingerprint', 'ua-fingerprint'):
                self.assertNotIn(value, str(payload))
            event = payload['events'][0]
            self.assertEqual((event['ip_kind'], event['ua_kind']), ('private', 'tool'))
            self.assertEqual((len(event['ip']), len(event['ua'])), (24, 24))

    def test_owner_link_survives_between_reads(self):
        """#233: the login is in one read, someone else's object in the next. Stored rows carry only
        fingerprinted owners, and the token -> user link is kept in the cursor between reads."""
        from ap_eye.ops.auto_ingest import ingest_once
        config = {"owners": {"GET /api/users/{id}": {"owner": "/user/id"}},
                  "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}

        def gateway(at, method, path, body, token=None):
            headers = {'authorization': token} if token else {}
            return (json.dumps({'time': at, 'method': method, 'path': path, 'status': 200,
                                'request': {'headers': headers},
                                'response': {'headers': {'content-type': 'application/json'},
                                             'body': {'bytes': 60, 'logged': 'full', 'content': body}}}) + '\n').encode()
        with tempfile.TemporaryDirectory() as directory:
            path, settings = Path(directory) / 'access.log', Path(directory) / 'ownership.json'
            settings.write_text(json.dumps(config), encoding='utf-8')
            path.write_bytes(gateway('2026-11-03T01:00:00Z', 'POST', '/api/auth/login',
                                     {'token': 'hmac:alice-token', 'user': {'id': 5}}))
            with patch.dict('os.environ', {'AP_EYE_OWNERSHIP': str(settings)}):
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with path.open('ab') as output:
                    output.write(gateway('2026-11-03T01:00:10Z', 'GET', '/api/users/6',
                                         {'user': {'id': 6, 'email': 'bob@x.test'}}, 'hmac:alice-token'))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
                cursor = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' ORDER BY at DESC LIMIT 1").fetchone()['payload']
            (event,) = payload['events']
            self.assertEqual((event['owner_status'], event['owner_is_other'], len(event['owners'][0])), ('ok', 1, 24))
            self.assertEqual(len(cursor['owner_logins']), 1)
            self.assertIn(':', cursor['file_id'])  # the file identity is untouched
            for raw in ('alice-token', 'bob@x.test'):
                self.assertNotIn(raw, str(payload) + str(cursor))

    def test_request_projection_and_rule_rows_share_one_derivation_across_reads(self):
        """/2: gateway-evidence lines (no body content) -> ONE stateful derivation yields the rule rows and the ML
        projections. The login is in read 1, the foreign read in read 2; flags agree row by row, nothing raw is stored."""
        from ap_eye.analyzers.ml_request_adapter import EXTRA_FEATURES, REQUEST_FEATURES, request_row
        from ap_eye.ops.auto_ingest import ingest_once
        config = {"owners": {"GET /api/users/{id}": {"owner": "/user/id"}},
                  "logins": {"POST /api/auth/login": {"token": "/token", "user": "/user/id"}}}
        alice, bob = 'hmac:00000000000000a1', 'hmac:00000000000000b0'

        def gateway(at, method, path, token=None, login=None, owner=None, rid=None):
            owners = {'status': 'ok' if owner else 'not_configured', 'ids': [owner] if owner else []}
            headers = {'authorization': token} if token else {}
            return (json.dumps({'time': at, 'method': method, 'path': path, 'status': 200, 'duration_ms': 9,
                                'request_id': rid,
                                'request': {'headers': headers, 'body': {'bytes': 0, 'logged': 'derived'}},
                                'response': {'body': {'bytes': 80, 'logged': 'derived'}},
                                'evidence': {'schema': 'ap-eye.request-evidence/1', 'request': {'query_params': 0},
                                             'response': {'objects': 1}, 'owners': owners, 'login': login}}) + '\n').encode()
        with tempfile.TemporaryDirectory() as directory:
            path, settings = Path(directory) / 'access.log', Path(directory) / 'ownership.json'
            settings.write_text(json.dumps(config), encoding='utf-8')
            path.write_bytes(gateway('2026-11-03T01:00:00Z', 'POST', '/api/auth/login', login={'token': 'hmac:00000000000000cc', 'user': alice}))
            with patch.dict('os.environ', {'AP_EYE_OWNERSHIP': str(settings)}):
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with path.open('ab') as output:  # the login linked 'hmac:...cc' -> alice; this is a later read
                    output.write(gateway('2026-11-03T01:00:10Z', 'GET', '/api/users/5', 'hmac:00000000000000cc', owner=alice, rid='a' * 32))
                    output.write(gateway('2026-11-03T01:00:20Z', 'GET', '/api/users/6', 'hmac:00000000000000cc', owner=bob, rid='b' * 32))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
        events, projected = payload['events'], payload['ml_requests']
        self.assertEqual(2, len(events))
        self.assertEqual(len(events), len(projected))
        self.assertEqual([0, 1], [item['features']['owner_is_other'] for item in projected])
        for row, item in zip(events, projected):
            self.assertEqual((row['timestamp'], row['api_id'], row['actor']), (item['timestamp'], item['api_id'], item['actor']))
            self.assertEqual((row['owner_is_other'], row['record_sequential']),
                             (item['features']['owner_is_other'], item['features']['record_sequential']))
            self.assertEqual(set(REQUEST_FEATURES) | set(EXTRA_FEATURES), set(item['features']))
            self.assertIsNotNone(request_row(item['features']))  # 80 B response, status 2xx, 0 query params, 0 B request
        # no OpenAPI spec is registered here, so auto-ingest masks the path ('/unmapped') and the object id is unknown: -1,
        # never a guess (test_sequential_flag_spans_reads_without_storing_numbers covers the registered-route case)
        self.assertEqual([-1, -1], [item['features']['record_sequential'] for item in projected])
        for raw in (alice, bob, '00000000000000cc'):  # gateway pseudonyms and token fingerprint
            self.assertNotIn(raw, str(payload))
        # Gateway-issued opaque request IDs (32 hex) are deliberately kept: they are random, carry no user data and are the
        # ES/session correlation anchor (anchor_request_id). They may appear ONLY as the request_id field, nowhere else.
        self.assertEqual(['a' * 32, 'b' * 32], [event['request_id'] for event in payload['events']])
        self.assertEqual(2, str(payload).count('a' * 32) + str(payload).count('b' * 32))

    def test_only_opaque_request_ids_are_persisted_hostile_ones_are_dropped(self):
        """Adversarial: request_id is user-influenced text on the wire. Only gateway-style opaque IDs (32 hex or lowercase
        UUID) may reach the stored traffic payload as request_id; tokens, emails, header text, case/length/newline
        variants and non-strings are dropped without leaving the raw text anywhere in the payload."""
        from ap_eye.ops.auto_ingest import ingest_once
        good = ['c' * 32, '3f2b8c1e-5a7d-4e0f-9b6a-1c2d3e4f5a6b']
        hostile = ['Bearer eyJhbGciOi.secretpayload.sig', 'alice@x.test', 'hmac:00000000000000cc', 'A' * 32, 'a' * 31,
                   'a' * 33, 'd' * 32 + chr(10), 'e' * 31 + 'g', '../../etc/passwd', 'X' * 5000,
                   '3F2B8C1E-5A7D-4E0F-9B6A-1C2D3E4F5A6B']
        lines = []
        for index, rid in enumerate(good + hostile):
            lines.append(json.dumps({'time': f'2026-11-03T01:00:{index:02d}Z', 'method': 'GET', 'path': '/api/users/5',
                                     'status': 200, 'request_id': rid,
                                     'request': {'headers': {'authorization': 'hmac:00000000000000cc'}}}) + chr(10))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(''.join(lines), encoding='utf-8')
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
        events = payload['events']
        self.assertEqual(len(good) + len(hostile), len(events))
        self.assertEqual(good, [event['request_id'] for event in events if 'request_id' in event])
        text = str(payload)
        for raw in ('secretpayload', 'alice@x.test', 'passwd', 'X' * 50, 'A' * 32, 'a' * 31, 'e' * 31, 'd' * 32,
                    '3F2B8C1E'):
            self.assertNotIn(raw, text)
        # non-string IDs are malformed gateway lines: the whole line is rejected (counted failed), never coerced
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'odd.log'
            path.write_text(''.join(json.dumps({'time': '2026-11-03T02:00:00Z', 'method': 'GET', 'path': '/api/users/5', 'status': 200,
                                                 'request_id': odd}) + chr(10) for odd in (123, ['f' * 32], {'id': '1' * 32})),
                            encoding='utf-8')
            result = ingest_once(DSN, path, 'trusted-gateway-odd', test_source='auto-test')
        self.assertEqual((0, 3), (result['parsed'], result['failed']))

    def test_sequential_flag_spans_reads_without_storing_numbers(self):
        """#234: users 3 then 4, 5 in the next read are an enumeration. Stored rows keep only the flag and
        hashed IDs; the raw numbers carried between reads live in memory, so a restart starts at -1."""
        from ap_eye.ops import auto_ingest
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
        self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
        spec = {'openapi': '3.0.0', 'info': {'title': 'users', 'version': '1'},
                'paths': {'/api/users/{id}': {'get': {'responses': {'200': {'description': 'ok'}}}}}}
        self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(spec)}).status_code, 200)

        def read(at, user):
            return (json.dumps({'time': at, 'method': 'GET', 'path': f'/api/users/{user}', 'status': 200,
                                'request': {'headers': {'authorization': 'hmac:john'}}}) + '\n').encode()
        with tempfile.TemporaryDirectory() as directory, patch.dict(auto_ingest._SEQUENCES, clear=True):
            path = Path(directory) / 'access.log'
            path.write_bytes(read('2026-11-03T01:00:00Z', 3))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with path.open('ab') as output:
                output.write(read('2026-11-03T01:00:10Z', 4) + read('2026-11-03T01:00:20Z', 5))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            auto_ingest._SEQUENCES.clear()  # a restarted worker remembers nothing
            with path.open('ab') as output:
                output.write(read('2026-11-03T01:00:30Z', 6))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
        with connect(DSN) as conn:
            payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
            cursor = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor' ORDER BY at DESC LIMIT 1").fetchone()['payload']
        self.assertEqual([event['record_sequential'] for event in payload['events']], [-1, 1, 1, -1])
        self.assertTrue(all(len(event['record_id']) == 64 for event in payload['events']))  # hashed
        for raw in ('"3"', '"4"', '"5"', '"6"'):
            self.assertNotIn(raw, json.dumps(payload) + json.dumps(cursor))

    def test_failed_read_does_not_change_sequential_flags_when_read_again(self):
        """#246 리뷰: 트랜잭션이 롤백된 읽기는 메모리 번호도 남기지 않는다. 같은 줄을 다시 읽어도
        4, 5가 직전 시도의 자기 자신(차이 0)을 만나 0이 되지 않고 1로 남는다."""
        from ap_eye.ops import auto_ingest
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
        self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
        spec = {'openapi': '3.0.0', 'info': {'title': 'users', 'version': '1'},
                'paths': {'/api/users/{id}': {'get': {'responses': {'200': {'description': 'ok'}}}}}}
        self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(spec)}).status_code, 200)

        def read(at, user):
            return (json.dumps({'time': at, 'method': 'GET', 'path': f'/api/users/{user}', 'status': 200,
                                'request': {'headers': {'authorization': 'hmac:john'}}}) + '\n').encode()
        with tempfile.TemporaryDirectory() as directory, patch.dict(auto_ingest._SEQUENCES, clear=True):
            path = Path(directory) / 'access.log'
            path.write_bytes(read('2026-11-03T01:00:00Z', 3))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with path.open('ab') as output:
                output.write(read('2026-11-03T01:00:10Z', 4) + read('2026-11-03T01:00:20Z', 5))
            with patch.object(auto_ingest, 'evaluate_import', side_effect=RuntimeError('db down')):
                with self.assertRaises(RuntimeError):
                    ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 2)
        with connect(DSN) as conn:
            payload = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC LIMIT 1").fetchone()['payload']
        self.assertEqual([event['record_sequential'] for event in payload['events']], [-1, 1, 1])

    def test_cursor_rollback_does_not_publish_in_memory_state(self):
        from ap_eye.ops import auto_ingest
        from ap_eye.screening.jev import Projection

        with (tempfile.TemporaryDirectory() as directory,
              patch.dict(auto_ingest._SEQUENCES, clear=True),
              patch.dict(auto_ingest._SCREENING, clear=True)):
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            key = auto_ingest._cursor_id(path, 'test')
            screening = {'prefilter': None, 'jev': None, 'projection': Projection()}
            conn = connect(DSN)
            transaction = conn.transaction

            @contextmanager
            def fail_before_commit():
                with transaction():
                    yield
                    self.assertIsNotNone(conn.execute('SELECT id FROM ops_records WHERE id=%s', (key,)).fetchone())
                    raise RuntimeError('abort before commit')

            with (patch.object(auto_ingest, 'connect', return_value=conn),
                  patch.object(auto_ingest, 'evaluate_import', return_value=0),
                  patch.object(conn, 'transaction', fail_before_commit),
                  self.assertRaisesRegex(RuntimeError, 'abort before commit')):
                auto_ingest.ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test', screening=screening)
            self.assertNotIn(key, auto_ingest._SEQUENCES)
            self.assertNotIn(key, auto_ingest._SCREENING)
            with connect(DSN) as check:
                rows = check.execute("SELECT id FROM ops_records WHERE kind IN ('ingest_cursor', 'traffic')")
                self.assertIsNone(rows.fetchone())
            result = auto_ingest.ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test', screening=screening)
            self.assertEqual(result['parsed'], 1)
            self.assertIn(key, auto_ingest._SEQUENCES)
            self.assertIn(key, auto_ingest._SCREENING)

    def test_gap_recovery_forgets_numbers_from_before_the_gap(self):
        """#246 리뷰: 손실 구간 앞의 번호가 새 generation의 순차 표시에 쓰이지 않는다."""
        from ap_eye.ops import auto_ingest
        from ap_eye.ops.auto_ingest import ingest_once, recover_gap, recovery_token, _cursor_id
        with tempfile.TemporaryDirectory() as directory, patch.dict(auto_ingest._SEQUENCES, clear=True):
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertIn(_cursor_id(path, 'test'), auto_ingest._SEQUENCES)
            path.write_bytes(line('2026-11-03T01:01:00Z', 2))  # truncated and rewritten: a gap
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['state'], 'gap')
            with connect(DSN) as conn:
                with conn.transaction():
                    recover_gap(conn, path, 'test', recovery_token(path))
            self.assertNotIn(_cursor_id(path, 'test'), auto_ingest._SEQUENCES)

    def test_unknown_origin_kind_does_not_stop_ingest(self):
        """#190 리뷰: origin.js에 종류를 더하고 수집기 목록을 못 고쳐도 자동 수집은 계속된다."""
        from ap_eye.ops.auto_ingest import ingest_once
        record = json.loads(line('2026-11-03T01:00:00Z', 1))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_text(json.dumps({**record, 'client': {'ua_kind': 'robot'}}) + '\n', encoding='utf-8')
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual((result['parsed'], result['failed']), (1, 0))
            with connect(DSN) as conn:
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 1)

    def test_background_worker_ingests_without_any_dashboard_request(self):
        from ap_eye.ops.auto_ingest import run_worker
        from threading import Event, Thread
        from time import monotonic, sleep
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            stopped = Event()
            worker = Thread(target=run_worker, args=(DSN, path, 'trusted-gateway', stopped),
                            kwargs={'test_source': 'auto-test', 'interval': 0.05})
            worker.start()
            try:
                deadline = monotonic() + 5
                count = 0
                while monotonic() < deadline:
                    with connect(DSN) as conn:
                        count = conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n']
                    if count:
                        break
                    sleep(0.05)
                self.assertEqual(count, 1)
                with path.open('ab') as output:
                    output.write(line('2026-11-03T01:06:00Z', 2))
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    with connect(DSN) as conn:
                        row = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic'").fetchone()
                        count = len(row['payload']['events']) if row else 0
                    if count == 2:
                        break
                    sleep(0.05)
                self.assertEqual(count, 2)
            finally:
                stopped.set()
                worker.join(timeout=5)
            self.assertFalse(worker.is_alive())

    def test_server_lifespan_starts_worker_only_when_explicitly_configured(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from time import monotonic, sleep
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                         'AP_EYE_GATEWAY_LOG': str(path),
                                         'AP_EYE_TRAFFIC_SOURCE': 'trusted-gateway'}):
                with TestClient(create_app(DSN, test_source='auto-test')):
                    deadline = monotonic() + 5
                    while monotonic() < deadline:
                        with connect(DSN) as conn:
                            count = conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n']
                        if count:
                            break
                        sleep(0.05)
                    self.assertEqual(count, 1)

    def test_idle_tick_evaluates_the_in_progress_window_immediately_then_revises_it_on_close(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.ops import live_analysis
        from datetime import datetime, timezone
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            start = int(datetime.now(timezone.utc).timestamp() // 300) * 300
            path.write_bytes(line(datetime.fromtimestamp(start + 1, timezone.utc).isoformat(), 1))
            class Clock(datetime):
                current = start + 20
                @classmethod
                def now(cls, tz=None):
                    return datetime.fromtimestamp(cls.current, tz or timezone.utc)
            with patch.object(live_analysis, 'datetime', Clock):
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    rows = conn.execute("SELECT payload FROM ops_records WHERE kind='analysis'").fetchall()
                # The window is still open (only 20s of 300s elapsed), but it is evaluated right
                # away with whatever has arrived so far rather than held back until it closes.
                self.assertEqual(len(rows), 1)
                self.assertFalse(rows[0]['payload']['window_complete'])
                Clock.current = start + 301
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                rows = conn.execute("SELECT payload FROM ops_records WHERE kind='analysis'").fetchall()
            # Same window key, so the in-progress record is revised in place rather than
            # duplicated once the window actually closes.
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]['payload']['window_complete'])
            self.assertIsNone(rows[0]['payload']['result']['alert'])
            self.assertFalse(rows[0]['payload']['revised'])

    def test_continuous_traffic_closes_prior_in_progress_window_and_enqueues_stage2_once(self):
        """#290: in-progress updates never enqueue stage2; when window A closes at the same time
        window B starts, B is shown immediately (0 jobs) and A is finalized in place with 1 job,
        preserving A's review state and keeping revised=False when verdicts did not change."""
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.ops import live_analysis
        from ap_eye.tests.test_ops_integration import SPEC
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        from datetime import datetime, timezone
        from psycopg.types.json import Jsonb
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            start_a = int(datetime.now(timezone.utc).timestamp() // 300) * 300 - 300
            start_b = start_a + 300

            class Clock(datetime):
                current = start_a + 20

                @classmethod
                def now(cls, tz=None):
                    return datetime.fromtimestamp(cls.current, tz or timezone.utc)

            # 1) Window A opens with 20 requests -> rule hit, window_complete=False, 0 stage2 jobs, revised=False.
            path.write_bytes(b''.join(
                line(datetime.fromtimestamp(start_a + i, timezone.utc).isoformat(), i + 1) for i in range(20)
            ))
            with patch.object(live_analysis, 'datetime', Clock):
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    analyses = conn.execute("SELECT id, payload FROM ops_records WHERE kind='analysis'").fetchall()
                    jobs = conn.execute("SELECT id, payload FROM ops_records WHERE kind='stage2_job'").fetchall()
                self.assertEqual(len(analyses), 1)
                self.assertEqual(len(jobs), 0)
                a_id = analyses[0]['id']
                self.assertFalse(analyses[0]['payload']['window_complete'])
                self.assertFalse(analyses[0]['payload']['revised'])
                self.assertIs(analyses[0]['payload']['rule_result']['alert'], True)
                # Operator starts reviewing A while it is still open.
                with connect(DSN) as conn:
                    reviewed = {**analyses[0]['payload'], 'state': 'reviewing'}
                    conn.execute("UPDATE ops_records SET payload=%s WHERE id=%s", (Jsonb(reviewed), a_id))

                # 2) More requests arrive in A -> same hit verdict -> updated in place, still 0 jobs, revised=False.
                Clock.current = start_a + 60
                with path.open('ab') as output:
                    output.write(line(datetime.fromtimestamp(start_a + 50, timezone.utc).isoformat(), 21))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    a_row = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (a_id,)).fetchone()['payload']
                    jobs = conn.execute("SELECT id FROM ops_records WHERE kind='stage2_job'").fetchall()
                self.assertEqual(a_row['rule_result']['observed']['requests'], 21)
                self.assertFalse(a_row['window_complete'])
                self.assertFalse(a_row['revised'])
                self.assertEqual(a_row['state'], 'reviewing')
                self.assertEqual(len(jobs), 0)

                # 3) Time passes past A's end AND B's first request arrives simultaneously.
                Clock.current = start_b + 10
                with path.open('ab') as output:
                    output.write(line(datetime.fromtimestamp(start_b + 5, timezone.utc).isoformat(), 101))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    by_start = {r['payload']['start']: r for r in conn.execute(
                        "SELECT id, payload FROM ops_records WHERE kind='analysis'").fetchall()}
                    jobs = conn.execute("SELECT payload FROM ops_records WHERE kind='stage2_job'").fetchall()
                a_iso = datetime.fromtimestamp(start_a, timezone.utc).isoformat().replace('+00:00', 'Z')
                b_iso = datetime.fromtimestamp(start_b, timezone.utc).isoformat().replace('+00:00', 'Z')
                self.assertEqual(set(by_start), {a_iso, b_iso})
                # A closed in place with same id, review state preserved, 1 stage2 job, A-specific coverage.
                self.assertEqual(by_start[a_iso]['id'], a_id)
                self.assertTrue(by_start[a_iso]['payload']['window_complete'])
                self.assertEqual(by_start[a_iso]['payload']['state'], 'reviewing')
                self.assertFalse(by_start[a_iso]['payload']['revised'])
                self.assertEqual(by_start[a_iso]['payload']['request_coverage']['evaluated_requests'], 21)
                self.assertEqual(by_start[a_iso]['payload']['request_coverage']['omitted_windows'], 0)
                # B evaluated immediately as in-progress with 0 jobs and A counted in omitted.
                self.assertFalse(by_start[b_iso]['payload']['window_complete'])
                self.assertEqual(by_start[b_iso]['payload']['request_coverage']['evaluated_requests'], 1)
                self.assertEqual(by_start[b_iso]['payload']['request_coverage']['omitted_windows'], 1)
                self.assertEqual(by_start[b_iso]['payload']['request_coverage']['omitted_requests'], 21)
                self.assertEqual(len(jobs), 1)
                self.assertEqual(jobs[0]['payload']['analysis_id'], a_id)

                # 4) Idle tick repeats: no new changes, stage2 job count stays 1.
                Clock.current = start_b + 30
                idle = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                self.assertEqual(idle['evaluations_changed'], 0)
                with connect(DSN) as conn:
                    jobs_after = conn.execute("SELECT id FROM ops_records WHERE kind='stage2_job'").fetchall()
                self.assertEqual(len(jobs_after), 1)

    def test_cutoff_evicted_in_progress_window_is_not_finalized_or_enqueued(self):
        """#290: if a previously saved in-progress window falls behind min_valid_start / retention,
        it cannot be reconstructed and must not be finalized or enqueued with synthetic evidence."""
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.ops import live_analysis
        from datetime import datetime, timezone
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            start_a = int(datetime.now(timezone.utc).timestamp() // 300) * 300 - 600
            start_b = start_a + 300

            class Clock(datetime):
                current = start_a + 20

                @classmethod
                def now(cls, tz=None):
                    return datetime.fromtimestamp(cls.current, tz or timezone.utc)

            with patch('ap_eye.ops.auto_ingest.MAX_EVENTS', 2), patch.object(live_analysis, 'datetime', Clock):
                path.write_bytes(line(datetime.fromtimestamp(start_a + 1, timezone.utc).isoformat(), 1))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    a_id = conn.execute("SELECT id FROM ops_records WHERE kind='analysis'").fetchone()['id']
                # Push 2 events in B so MAX_EVENTS=2 evicts A's evidence and advances min_valid_start past A.
                Clock.current = start_b + 20
                with path.open('ab') as output:
                    output.write(line(datetime.fromtimestamp(start_b + 1, timezone.utc).isoformat(), 2))
                    output.write(line(datetime.fromtimestamp(start_b + 2, timezone.utc).isoformat(), 3))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    a_row = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (a_id,)).fetchone()['payload']
                    jobs = conn.execute("SELECT payload FROM ops_records WHERE kind='stage2_job'").fetchall()
                self.assertFalse(a_row['window_complete'])
                self.assertEqual(len(jobs), 0)

    def test_semantic_revised_transitions_and_legacy_row_without_summary(self):
        """#290: revised flips True only on meaningful decision/routing changes, not growth or missing summary."""
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.ops import live_analysis
        from ap_eye.tests.test_ops_integration import SPEC
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        from datetime import datetime, timezone
        from psycopg.types.json import Jsonb
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            start_a = int(datetime.now(timezone.utc).timestamp() // 300) * 300 - 300

            class Clock(datetime):
                current = start_a + 20

                @classmethod
                def now(cls, tz=None):
                    return datetime.fromtimestamp(cls.current, tz or timezone.utc)

            with patch.object(live_analysis, 'datetime', Clock):
                # Start with 2 requests (clear, alert=False).
                path.write_bytes(b''.join(
                    line(datetime.fromtimestamp(start_a + i, timezone.utc).isoformat(), i + 1) for i in range(2)
                ))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    row = conn.execute("SELECT id, payload FROM ops_records WHERE kind='analysis'").fetchone()
                    a_id = row['id']
                    # Simulate a legacy row stored before decision_summary existed, with same clear decision.
                    legacy_payload = {k: v for k, v in row['payload'].items() if k != 'decision_summary'}
                    legacy_payload['state'] = 'reviewing'
                    conn.execute("UPDATE ops_records SET payload=%s WHERE id=%s", (Jsonb(legacy_payload), a_id))

                # Add 1 more request (3 total -> still clear). Legacy row missing decision_summary must NOT flip revised!
                Clock.current = start_a + 40
                with path.open('ab') as output:
                    output.write(line(datetime.fromtimestamp(start_a + 30, timezone.utc).isoformat(), 3))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    after_growth = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (a_id,)).fetchone()['payload']
                self.assertFalse(after_growth['revised'])
                self.assertEqual(after_growth['state'], 'reviewing')
                self.assertIn('decision_summary', after_growth)

                # Now add enough distinct-id requests to flip clear -> hit: revised MUST become True!
                Clock.current = start_a + 80
                with path.open('ab') as output:
                    for i in range(3, 22):
                        output.write(line(datetime.fromtimestamp(start_a + 50 + i, timezone.utc).isoformat(), i + 1))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    after_flip = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (a_id,)).fetchone()['payload']
                self.assertIs(after_flip['rule_result']['alert'], True)
                self.assertTrue(after_flip['revised'])
                self.assertEqual(after_flip['state'], 'reviewing')

                # Window closes with the SAME hit verdict: revised becomes False again (this update didn't change verdict).
                Clock.current = start_a + 305
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                with connect(DSN) as conn:
                    after_close = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (a_id,)).fetchone()['payload']
                self.assertTrue(after_close['window_complete'])
                self.assertFalse(after_close['revised'])
                self.assertEqual(after_close['state'], 'reviewing')

    def test_auto_source_never_persists_raw_path_tokens(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        token = 'PRIVATE-RESET-TOKEN-DO-NOT-STORE'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            spec = {'openapi': '3.0.0', 'info': {'title': 'routes', 'version': '1'},
                    'paths': {'/api/reset/{token}': {'get': {'responses': {'200': {'description': 'ok'}}}}}}
            self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(spec)}).status_code, 200)
            events = [{'time':'2026-11-03T01:00:00Z', 'method':'GET', 'path':f'/api/reset/{token}',
                       'status':200, 'request':{'headers':{'authorization':'hmac:person'}}},
                      {'time':'2026-11-03T01:01:00Z', 'method':'GET', 'path':f'/unknown/{token}',
                       'status':200, 'request':{'headers':{'authorization':'hmac:person'}}}]
            path.write_bytes(b''.join((json.dumps(event) + '\n').encode() for event in events))
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 2)
            with connect(DSN) as conn:
                rows = conn.execute("SELECT kind, payload FROM ops_records WHERE kind IN ('traffic','ingest_cursor','analysis')").fetchall()
                inventory = conn.execute('SELECT api_id FROM apis').fetchall()
            self.assertNotIn(token, json.dumps(rows, default=str))
            self.assertNotIn(token, json.dumps(inventory, default=str))
            snapshot = next(row['payload'] for row in rows if row['kind'] == 'traffic')
            self.assertEqual(snapshot['events'][0]['api_id'], 'GET /api/reset/{token}')
            self.assertNotEqual(snapshot['events'][0]['record_id'], token)

    def test_auto_ingested_gateway_events_evaluate_and_appear_in_authenticated_results(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops_integration import gateway_log, SPEC
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            current = client.get('/api/operations').json()
            current['rules']['rules']['burst']['description'] = '요청 폭증 감시'
            applied = client.post('/api/analyzers/rules/apply', json={
                'config': current['rules'], 'rules_revision': current['rules_revision']})
            self.assertEqual(applied.status_code, 200, applied.text)
            path.write_bytes((gateway_log() + '\n').encode())
            # Fixed-value rules evaluate the observed window directly; no baseline selection step.
            first = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(first['parsed'], 20)
            self.assertGreater(first['evaluations_changed'], 0)
            result = client.get('/api/operations').json()['analyses']
            self.assertTrue(result)
            self.assertTrue(all(row['payload']['origin'] == 'auto_window' for row in result))
            self.assertTrue(all(row['payload']['source_name'] == 'trusted-gateway' for row in result))
            self.assertTrue(all({key: row['payload']['rule_info']['burst'][key]
                                 for key in ('name', 'enabled', 'alert')} ==
                                {'name': '요청 폭증 감시', 'enabled': True, 'alert': False}
                                for row in result))
            self.assertTrue(all(row['payload']['rule_info']['burst']['all'] == current['rules']['rules']['burst']['all']
                                for row in result))
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['evaluations_changed'], 0)

    def test_idle_recomputes_a_stale_decision_without_resetting_review_state(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops_integration import gateway_log, SPEC
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        from psycopg.types.json import Jsonb
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.post('/api/inputs/spec', json={'text': json.dumps(SPEC)}).status_code, 200)
            path.write_bytes((gateway_log() + '\n').encode())
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 20)
            with connect(DSN) as conn:
                row = conn.execute("SELECT id,payload FROM ops_records WHERE kind='analysis' LIMIT 1").fetchone()
                self.assertIsNotNone(row)
                good = row['payload']['result']
                stale = {**row['payload'], 'state': 'reviewing',
                         'result': {**good, 'status': 'ok', 'alert': not good['alert'],
                                    'reason': 'old evaluator invented a wrong verdict'}}
                conn.execute('UPDATE ops_records SET payload=%s WHERE id=%s', (Jsonb(stale), row['id']))
            self.assertGreater(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['evaluations_changed'], 0)
            with connect(DSN) as conn:
                corrected = conn.execute('SELECT payload FROM ops_records WHERE id=%s', (row['id'],)).fetchone()['payload']
                self.assertEqual((corrected['result']['status'], corrected['result']['alert']),
                                 (good['status'], good['alert']))
                self.assertEqual(corrected['state'], 'reviewing')
                self.assertTrue(corrected['revised'])
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['evaluations_changed'], 0)

    def test_capacity_trims_old_windows_without_stopping_new_requests(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            with patch('ap_eye.ops.auto_ingest.MAX_EVENTS', 2):
                path.write_bytes(line('2026-11-03T01:00:00Z', 1) + line('2026-11-03T01:06:00Z', 2))
                self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 2)
                with path.open('ab') as output:
                    output.write(line('2026-11-03T01:12:00Z', 3))
                latest = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                self.assertEqual(latest['parsed'], 1)
                self.assertEqual(latest['state'], 'running')
                self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 0)
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                snapshots = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic'").fetchall()
            self.assertTrue(all(len(row['payload']['events']) <= 2 for row in snapshots))
            self.assertEqual(len(state['events']), 2)
            self.assertEqual(state['parsed'], 3)
            self.assertIsNotNone(state['min_valid_start'])

    def test_large_single_tick_retains_recent_events_and_advances_cursor(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(b''.join(line(f'2026-11-03T01:{i * 6:02d}:00Z', i) for i in range(3)))
            with patch('ap_eye.ops.auto_ingest.MAX_EVENTS', 2):
                first = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
                second = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(first['parsed'], 3)
            self.assertEqual(second['parsed'], 0)
            with connect(DSN) as conn:
                cursor = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                snapshot = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic'").fetchone()['payload']
                self.assertEqual(cursor['parsed'], 3)
                self.assertEqual(len(snapshot['events']), 2)
                self.assertEqual(snapshot['events_retained'], 2)
                self.assertEqual(len(snapshot['chart_events']), 2)
                self.assertIsNotNone(snapshot['min_valid_start'])
                # #312: both retained windows are evaluated, not only the newest; the dropped one is not.
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='analysis'").fetchone()['n'], 2)

    def test_real_read_bound_handles_more_than_five_thousand_short_requests(self):
        from ap_eye.ops.auto_ingest import ingest_once, MAX_READ, MAX_EVENTS
        import datetime
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            base = datetime.datetime(2026, 11, 3, 1, tzinfo=datetime.timezone.utc)
            with path.open('wb') as output:
                for i in range(MAX_EVENTS + 1):
                    event = {'time': (base + datetime.timedelta(seconds=i)).isoformat(),
                             'method': 'GET', 'path': '/api/records/1', 'status': 200,
                             'request': {'headers': {'authorization': 'hmac:person'}}}
                    output.write((json.dumps(event, separators=(',', ':')) + '\n').encode())
            self.assertLess(path.stat().st_size, MAX_READ)
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['parsed'], MAX_EVENTS + 1)
            with connect(DSN) as conn:
                cursor = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                self.assertEqual(cursor['parsed'], MAX_EVENTS + 1)
                self.assertEqual(conn.execute("SELECT payload->>'events_retained' AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], str(MAX_EVENTS))
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 0)

    def test_dropped_partial_window_is_not_evaluated_as_clean(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.ops.live_analysis import evaluate_import
        from ap_eye.ops.operations import rule_snapshot
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                batch = conn.execute("SELECT id,payload FROM ops_records WHERE kind='traffic'").fetchone()
                partial = {**batch['payload'], 'source_name': 'other-source',
                           'min_valid_start': '2027-01-01T00:00:00+00:00'}
                with conn.transaction():
                    rules, revision = rule_snapshot(conn)
                    self.assertEqual(evaluate_import(conn, batch['id'], partial,
                                                     'gateway-worker', rules, revision), 0)

    def test_chart_read_does_not_trigger_automatic_ingest(self):
        from unittest.mock import patch
        with patch('ap_eye.ops.auto_ingest.ingest_once') as ingest:
            response = self.login('view').get('/api/traffic/chart')
            self.assertEqual(response.status_code, 200)
            ingest.assert_not_called()

    def test_waiting_cursor_reports_stopped_or_stalled_when_worker_not_live(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(b'partial')
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['state'], 'waiting')
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '', 'AP_EYE_GATEWAY_LOG': str(path)}):
                disabled = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            disabled.post('/api/login', json={'username': 'view', 'password': PASSWORD})
            self.assertEqual(disabled.get('/api/traffic/ingest-status').json()['state'], 'stopped')
            with connect(DSN) as conn:
                from psycopg.types.json import Jsonb
                conn.execute("UPDATE ops_records SET payload=jsonb_set(payload, '{checked_at}', %s) "
                             "WHERE kind='ingest_cursor'", (Jsonb('2020-01-01T00:00:00Z'),))
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                         'AP_EYE_GATEWAY_LOG': str(path),
                                         'AP_EYE_TRAFFIC_SOURCE': 'trusted-gateway'}):
                enabled = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            enabled.post('/api/login', json={'username': 'view', 'password': PASSWORD})
            self.assertEqual(enabled.get('/api/traffic/ingest-status').json()['state'], 'stalled')

    def test_stopped_server_does_not_report_old_cursor_as_running(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': ''}):
                client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            from ap_eye.tests.test_ops import PASSWORD
            self.assertEqual(client.post('/api/login', json={'username': 'view', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.get('/api/traffic/ingest-status').json()['state'], 'stopped')

    def test_authenticated_status_reads_cursor_without_exposing_path(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'private-access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            from unittest.mock import patch
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                        'AP_EYE_GATEWAY_LOG': str(path),
                                        'AP_EYE_TRAFFIC_SOURCE': 'trusted-gateway'}):
                client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.get('/api/traffic/ingest-status').status_code, 401)
            from ap_eye.tests.test_ops import PASSWORD
            self.assertEqual(client.post('/api/login', json={'username': 'view', 'password': PASSWORD}).status_code, 200)
            status = client.get('/api/traffic/ingest-status')
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()['state'], 'running')
            self.assertEqual(status.json()['parsed'], 1)
            overview = client.get('/api/operations')
            self.assertEqual(overview.status_code, 200)
            self.assertEqual(overview.json()['ingest']['state'], 'running')
            self.assertEqual(overview.json()['ingest']['source_name'], 'trusted-gateway')
            self.assertNotIn(str(path), status.text)
            self.assertNotIn('hmac:person', status.text)

    def test_truncate_reports_gap_instead_of_silent_clean(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            path.write_bytes(b'')
            status = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(status['state'], 'gap')
            self.assertEqual(status['parsed'], 0)

    def test_missing_source_recovers_when_log_appears(self):
        from ap_eye.ops.auto_ingest import run_worker
        from threading import Event, Thread
        from time import monotonic, sleep
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            stopped = Event()
            worker = Thread(target=run_worker, args=(DSN, path, 'trusted-gateway', stopped),
                            kwargs={'test_source': 'auto-test', 'interval': 0.05})
            worker.start()
            try:
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    with connect(DSN) as conn:
                        row = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()
                    if row and row['payload']['state'] == 'error':
                        break
                    sleep(0.05)
                self.assertIsNotNone(row)
                path.write_bytes(line('2026-11-03T01:00:00Z', 1))
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    with connect(DSN) as conn:
                        state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                    if state.get('parsed') == 1:
                        break
                    sleep(0.05)
                self.assertEqual(state['parsed'], 1)
                self.assertEqual(state['state'], 'running')
            finally:
                stopped.set()
                worker.join(timeout=5)

    def test_automatic_source_rename_keeps_cursor_and_no_duplicate_snapshot(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            self.assertEqual(ingest_once(DSN, path, 'old-label', test_source='auto-test')['parsed'], 1)
            self.assertEqual(ingest_once(DSN, path, 'new-label', test_source='auto-test')['parsed'], 0)
            with connect(DSN) as conn:
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='ingest_cursor'").fetchone()['n'], 1)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 1)

    def test_successive_ticks_retain_one_bounded_traffic_snapshot(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            for value in range(2, 6):
                with path.open('ab') as output:
                    output.write(line('2026-11-03T01:06:00Z', value))
                ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 1)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='ingest_cursor'").fetchone()['n'], 1)

    def test_malformed_complete_line_halts_without_acknowledging_or_reporting_clean(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1) + b'{invalid-line}\n')
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['state'], 'gap')
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                self.assertEqual(state['offset'], 0)
                self.assertEqual(state['failed'], 1)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 0)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='analysis'").fetchone()['n'], 0)

    def test_failure_and_worker_shutdown_preserve_the_entire_gap_cursor(self):
        from ap_eye.ops.auto_ingest import _cursor_id, _record_failure, ingest_once
        with tempfile.TemporaryDirectory() as directory, connect(DSN) as conn:
            path = Path(directory) / 'access.log'
            path.write_bytes(b'{invalid-line}\n')
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['state'], 'gap')
            key = _cursor_id(path, 'test')
            query = "SELECT payload FROM ops_records WHERE kind='ingest_cursor' AND id=%s"
            gap = conn.execute(query, (key,)).fetchone()['payload']
            for reason in ('processing_failed', 'source_unavailable', 'stopped'):
                with self.subTest(reason=reason):
                    _record_failure(DSN, path, 'trusted-gateway', 'test', reason)
                    self.assertEqual(conn.execute(query, (key,)).fetchone()['payload'], gap)

    def test_oversized_line_halts_as_recoverable_gap(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(b'x' * 33)
            with patch('ap_eye.ops.auto_ingest.MAX_READ', 32):
                result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['state'], 'gap')
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                self.assertEqual(state['offset'], 0)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 0)

    def test_invalid_utf8_halts_as_recoverable_gap(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1) + b'\xff\n')
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['state'], 'gap')
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                self.assertEqual(state['offset'], 0)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 0)

    def test_only_admin_can_acknowledge_gap_and_resume_at_checked_file_end(self):
        from ap_eye.ops.auto_ingest import ingest_once
        from ap_eye.tests.test_ops import PASSWORD
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with connect(DSN) as conn:
                original = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']['source_id']
            path.write_bytes(b'')
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['state'], 'gap')
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                         'AP_EYE_GATEWAY_LOG': str(path),
                                         'AP_EYE_TRAFFIC_SOURCE': 'trusted-gateway'}):
                client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            self.assertEqual(client.post('/api/login', json={'username': 'view', 'password': PASSWORD}).status_code, 200)
            status = client.get('/api/traffic/ingest-status').json()
            self.assertEqual(status['state'], 'gap')
            self.assertIsNotNone(status.get('recovery_token'))
            body = {'recovery_token': status['recovery_token'], 'acknowledge_lost_requests': True}
            self.assertEqual(client.post('/api/traffic/ingest-recover', json=body).status_code, 403)
            client.post('/api/logout')
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': PASSWORD}).status_code, 200)
            self.assertEqual(client.post('/api/traffic/ingest-recover', json={**body, 'acknowledge_lost_requests': False}).status_code, 400)
            recovered = client.post('/api/traffic/ingest-recover', json=body)
            self.assertEqual(recovered.status_code, 200, recovered.text)
            with path.open('ab') as output:
                output.write(line('2026-11-03T01:06:00Z', 2))
            self.assertEqual(ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')['parsed'], 1)
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()['payload']
                self.assertNotEqual(state['source_id'], original)
                self.assertEqual(state['parsed'], 2)
                self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records WHERE kind='traffic'").fetchone()['n'], 2)

    def test_same_inode_rewrite_that_grows_is_detected_as_gap(self):
        from ap_eye.ops.auto_ingest import ingest_once
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(line('2026-11-03T01:00:00Z', 1))
            ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            with path.open('r+b') as output:
                output.seek(0)
                output.write(line('2026-11-03T01:00:00Z', 9) + line('2026-11-03T01:06:00Z', 10))
                output.truncate()
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['state'], 'gap')
            with connect(DSN) as conn:
                self.assertEqual(conn.execute("SELECT payload->>'parsed' AS n FROM ops_records WHERE kind='ingest_cursor'").fetchone()['n'], '1')

    def test_empty_or_partial_log_is_waiting_not_unconfigured(self):
        from fastapi.testclient import TestClient
        from ap_eye.ops.auto_ingest import ingest_once
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'access.log'
            path.write_bytes(b'{"partial":')
            result = ingest_once(DSN, path, 'trusted-gateway', test_source='auto-test')
            self.assertEqual(result['state'], 'waiting')
            self.assertEqual(result['pending_bytes'], len(path.read_bytes()))
            with connect(DSN) as conn:
                state = conn.execute("SELECT payload FROM ops_records WHERE kind='ingest_cursor'").fetchone()
                self.assertIsNotNone(state)
                self.assertEqual(state['payload']['state'], 'waiting')
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                         'AP_EYE_GATEWAY_LOG': str(path),
                                         'AP_EYE_TRAFFIC_SOURCE': 'trusted-gateway'}):
                client = TestClient(create_app(DSN, test_source='auto-test'), base_url='http://127.0.0.1')
            from ap_eye.tests.test_ops import PASSWORD
            client.post('/api/login', json={'username': 'view', 'password': PASSWORD})
            self.assertEqual(client.get('/api/traffic/ingest-status').json()['state'], 'waiting')

    def test_builtin_demo_log_from_another_checkout_cannot_be_observed_source(self):
        from psycopg.conninfo import make_conninfo
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / '.runtime/gateway/access.log'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'')
            with patch.dict('os.environ', {'AP_EYE_AUTO_INGEST': '1',
                                         'AP_EYE_GATEWAY_LOG': str(path),
                                         'AP_EYE_TRAFFIC_SOURCE': 'mislabelled-live'}):
                with self.assertRaises(ValueError):
                    create_app(make_conninfo(DSN, dbname='ap_eye'))
