"""Named ML model storage and admin API (#175) against the separate *_test PostgreSQL database."""
import base64
import io
import os
import pickle
import threading
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ap_eye.analyzers import ml_bundle
from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, SYNTHETIC_BASELINE_WINDOWS
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
from ap_eye.inventory.store import connect
from ap_eye.ops import auth, ml_models
from ap_eye.ops.server import create_app
from ap_eye.tests import test_ops
from ap_eye.tests.test_inventory_store import DSN, database_up
from fastapi.testclient import TestClient

BASE = '/api/analyzers/ml-models'
_CACHE: dict = {}


def make_bundle(detector='iforest', features=None, api_id=DEFAULT_API_ID, estimators=10) -> bytes:
    """Real, freshly trained skops bundle bytes (small IForest so tests stay fast)."""
    key = (detector, tuple(features or ()), api_id, estimators)
    if key not in _CACHE:
        from ap_eye.analyzers.train_ml_screening import train_bundle
        feats = list(features or WINDOW_FEATURES)
        rows = [list(row) for row in SYNTHETIC_BASELINE_WINDOWS]
        rows = [row[:len(feats)] + [row[i % 4] + i for i in range(max(0, len(feats) - 4))] for row in rows]
        params = ({'contamination': 0.1, 'random_state': 0, 'n_estimators': estimators} if detector == 'iforest'
                  else {'contamination': 0.1})
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'm.skops'
            train_bundle(detector_name=detector, features=feats, api_id=api_id, baseline_windows=rows,
                         params=params, output_path=path)
            _CACHE[key] = path.read_bytes()
    return _CACHE[key]


def make_request_bundle(detector='iforest', api_id='GET /notes/{id}') -> bytes:
    """A real per-request (schema 2) bundle: the only kind that may be activated."""
    key = ('request', detector, api_id)
    if key not in _CACHE:
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        from ap_eye.tests.test_ml_request_unit import synthetic_training
        params = ({'contamination': 0.1, 'random_state': 0, 'n_estimators': 10} if detector == 'iforest'
                  else {'contamination': 0.1})
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'r.skops'
            train_request_bundle(detector_name=detector, api_id=api_id, requests=synthetic_training(api_id), params=params,
                                 output_path=path)
            _CACHE[key] = path.read_bytes()
    return _CACHE[key]


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def upload_body(name='모델 A', detector='iforest', data=None):
    return {'name': name, 'detector_name': detector, 'bundle_b64': b64(data if data is not None else make_bundle(detector))}


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class MlModelApiTests(unittest.TestCase):
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def setUp(self):
        test_ops.OpsServerTests.setUp(self)
        self.admin = self.login('root')

    def audit(self):
        with connect(DSN) as conn:
            return [(r['username'], r['action'], r['result'], r['target']) for r in reversed(auth.list_audit(conn))]

    def upload(self, client=None, request=False, **kw):
        if request:  # activation needs a per-request bundle; plain uploads may stay legacy window bundles
            kw.setdefault('data', make_request_bundle(kw.get('detector', 'iforest')))
        response = (client or self.admin).post(BASE, json=upload_body(**kw))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['model']

    def listing(self, client=None, **params):
        response = (client or self.admin).get(BASE, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    # --- permissions ---
    def test_only_admin_may_use_every_endpoint(self):
        model = self.upload()
        calls = [('get', BASE, None), ('post', BASE, upload_body()), ('post', f'{BASE}/default', {'active_revision': None}),
                 ('post', f"{BASE}/{model['id']}/activate", {'active_revision': None}), ('delete', f"{BASE}/{model['id']}", None)]
        for who in ('ana', 'view'):
            client = self.login(who)
            for method, url, body in calls:
                response = getattr(client, method)(url, **({'json': body} if body is not None else {}))
                self.assertEqual(response.status_code, 403, (who, method, url))
        anonymous = self.client()
        for method, url, body in calls:
            response = getattr(anonymous, method)(url, **({'json': body} if body is not None else {}))
            self.assertEqual(response.status_code, 401, (method, url))
        self.assertEqual(self.listing()['models'][0]['id'], model['id'])
        self.assertEqual(self.client().get('/analyzers/ml-models').status_code, 302)
        self.assertEqual(self.admin.get('/analyzers/ml-models').status_code, 200)

    # --- lifecycle ---
    def test_upload_list_activate_default_delete_with_audit(self):
        self.assertEqual(self.listing(), {'models': [], 'active_model_id': None, 'active_revision': None, 'next_offset': None})
        first = self.upload(name='같은 이름', request=True)
        second = self.upload(name='같은 이름', detector='hbos', request=True)
        self.assertNotEqual(first['id'], second['id'])
        for model in (first, second):
            self.assertFalse(model['active'])
        from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA
        self.assertEqual(first['features'], list(ESTIMATOR_FEATURES))
        self.assertEqual((first['unit'], first['feature_schema']), ('request', REQUEST_FEATURE_SCHEMA))
        self.assertEqual((first['api_id'], first['detector_name']), ('GET /notes/{id}', 'iforest'))
        self.assertEqual(second['detector_name'], 'hbos')
        self.assertIs(first['threshold_validated'], False)
        self.assertIsInstance(first['threshold'], float)
        listed = self.listing()
        self.assertEqual({m['id'] for m in listed['models']}, {first['id'], second['id']})
        self.assertIsNone(listed['active_model_id'])  # upload alone never activates
        self.assertNotIn('bundle_b64', str(listed))
        # activate
        activated = self.admin.post(f"{BASE}/{first['id']}/activate", json={'active_revision': None})
        self.assertEqual(activated.status_code, 200, activated.text)
        revision = activated.json()['active_revision']
        self.assertTrue(activated.json()['model']['active'])
        after = self.listing()
        self.assertEqual((after['active_model_id'], after['active_revision']), (first['id'], revision))
        # active delete refused, stale revision refused, no-op keeps revision
        self.assertEqual(self.admin.delete(f"{BASE}/{first['id']}").status_code, 409)
        self.assertEqual(self.admin.post(f"{BASE}/{second['id']}/activate", json={'active_revision': 'stale'}).status_code, 409)
        noop = self.admin.post(f"{BASE}/{first['id']}/activate", json={'active_revision': revision})
        self.assertEqual(noop.json()['active_revision'], revision)
        # switch to the second model, then back to default
        switched = self.admin.post(f"{BASE}/{second['id']}/activate", json={'active_revision': revision}).json()
        self.assertNotEqual(switched['active_revision'], revision)
        default = self.admin.post(f'{BASE}/default', json={'active_revision': switched['active_revision']})
        self.assertEqual(default.status_code, 200, default.text)
        self.assertIsNone(default.json()['active_model_id'])
        self.assertEqual(self.listing()['active_model_id'], None)
        repeated = self.admin.post(f'{BASE}/default', json={'active_revision': default.json()['active_revision']})
        self.assertEqual(repeated.json(), default.json())
        self.assertEqual(self.admin.post(f'{BASE}/default', json={'active_revision': 'stale'}).status_code, 409)
        self.assertEqual(self.admin.delete(f"{BASE}/{first['id']}").json(), {'deleted': first['id']})
        self.assertEqual(self.admin.delete(f"{BASE}/{first['id']}").status_code, 404)
        self.assertEqual([m['id'] for m in self.listing()['models']], [second['id']])
        actions = [(u, a, r, t) for u, a, r, t in self.audit() if a.startswith('ml_model.')]
        self.assertEqual(actions, [('root', 'ml_model.upload', 'ok', first['id']), ('root', 'ml_model.upload', 'ok', second['id']),
                                   ('root', 'ml_model.activate', 'ok', first['id']), ('root', 'ml_model.activate', 'ok', second['id']),
                                   ('root', 'ml_model.deactivate', 'ok', second['id']), ('root', 'ml_model.delete', 'ok', first['id'])])

    def test_activate_and_default_with_same_revision_only_commit_one_change(self):
        first = self.upload(request=True)['id']
        second = self.upload(request=True)['id']
        initial = self.admin.post(f'{BASE}/{first}/activate', json={'active_revision': None}).json()
        other = self.login('root')
        ready = threading.Barrier(2)

        def switch(client, endpoint):
            ready.wait(timeout=10)
            return client.post(endpoint, json={'active_revision': initial['active_revision']})

        with ThreadPoolExecutor(max_workers=2) as workers:
            activate = workers.submit(switch, self.admin, f'{BASE}/{second}/activate')
            restore = workers.submit(switch, other, f'{BASE}/default')
            responses = [activate.result(), restore.result()]

        self.assertCountEqual([r.status_code for r in responses], [200, 409])
        winner = next(r.json() for r in responses if r.status_code == 200)
        selected = self.listing()
        self.assertNotEqual(selected['active_revision'], initial['active_revision'])
        self.assertEqual((selected['active_model_id'], selected['active_revision']),
                         (winner['active_model_id'], winner['active_revision']))
        actions = [(action, target) for _, action, _, target in self.audit()
                   if action in ('ml_model.activate', 'ml_model.deactivate')]
        expected = ('ml_model.activate', second) if responses[0].status_code == 200 else ('ml_model.deactivate', first)
        self.assertEqual(actions, [('ml_model.activate', first), expected])

    def test_every_registry_detector_can_be_uploaded_and_a_foreign_label_is_rejected(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES
        for detector in DETECTOR_NAMES:
            with self.subTest(detector=detector):
                model = self.upload(name=f'd-{detector}', detector=detector)
                self.assertEqual((model['detector_name'], model['features']), (detector, list(WINDOW_FEATURES)))
                self.assertIs(model['threshold_validated'], False)
        other = 'hbos'
        for detector in ('gmm', 'kpca', 'mcd', 'rgraph', 'cblof'):
            with self.subTest(mismatch=detector):
                response = self.admin.post(BASE, json=upload_body(detector=detector, data=make_bundle(other)))
                self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(len(self.listing()['models']), len(DETECTOR_NAMES))
        self.assertEqual(len(DETECTOR_NAMES), 14)

    def test_pagination_and_active_model_outside_page(self):
        ids = [self.upload(name=f'm{i}', request=True)['id'] for i in range(3)]  # newest last
        oldest = ids[0]
        self.assertEqual(self.admin.post(f'{BASE}/{oldest}/activate', json={'active_revision': None}).status_code, 200)
        page = self.listing(limit=1)
        self.assertEqual([m['id'] for m in page['models']], [ids[2]])
        self.assertEqual((page['active_model_id'], page['next_offset']), (oldest, 1))
        self.assertFalse(page['models'][0]['active'])
        last = self.listing(limit=1, offset=2)
        self.assertEqual(([m['id'] for m in last['models']], last['next_offset'], last['models'][0]['active']), ([oldest], None, True))
        for bad in ({'limit': 0}, {'limit': 201}, {'offset': -1}):
            self.assertEqual(self.admin.get(BASE, params=bad).status_code, 422)

    def test_metadata_comes_from_the_bundle_not_the_request(self):
        response = self.admin.post(BASE, json={**upload_body(), 'threshold': 1})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.listing()['models'], [])

    def test_names_are_validated_and_html_is_kept_literally(self):
        for bad in ('', '   ', 'a' * 101, 'bad\x00name', 'tab\tname', 'new\nline'):
            response = self.admin.post(BASE, json=upload_body(name=bad))
            self.assertEqual(response.status_code, 400, repr(bad))
        weird = '<img src=x onerror=alert(1)>'
        self.assertEqual(self.upload(name=weird)['name'], weird)
        self.assertEqual(self.upload(name='a' * 100)['name'], 'a' * 100)

    # --- rejection ---
    def test_invalid_payloads_are_rejected_before_storage(self):
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, 'w', zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('schema.json', b'0' * 9_000_000)
        cases = {'garbage': b'not a model', 'empty': b'', 'pickle': pickle.dumps({'a': 1}),
                 'truncated': make_bundle()[:200], 'zip bomb': bomb.getvalue(), 'wrong detector': make_bundle('hbos')}
        for label, data in cases.items():
            response = self.admin.post(BASE, json=upload_body(data=data))
            self.assertEqual(response.status_code, 400, (label, response.text))
            self.assertIn('error', response.json())
        for text in ('!!!not-base64!!!', 'é'):
            self.assertEqual(self.admin.post(BASE, json={**upload_body(), 'bundle_b64': text}).status_code, 400)
        self.assertEqual(self.admin.post(BASE, json={**upload_body(), 'detector_name': 'svm'}).status_code, 422)
        self.assertEqual(self.listing()['models'], [])

    def test_upload_size_cap_boundary_and_transport_limits(self):
        data = make_bundle()
        with patch.object(ml_bundle, 'MAX_UPLOAD_BYTES', len(data)):
            self.assertEqual(self.admin.post(BASE, json=upload_body(data=data)).status_code, 200)
        with patch.object(ml_bundle, 'MAX_UPLOAD_BYTES', len(data) - 1):
            response = self.admin.post(BASE, json=upload_body(data=data))
            self.assertEqual(response.status_code, 400)
            self.assertIn('바이트', response.json()['error'])
        # a payload larger than the cap is a clear 400 (not 422) once the transport gate allows it
        big = b64(b'x' * (ml_bundle.MAX_UPLOAD_BYTES + 1))
        response = self.admin.post(BASE, json={**upload_body(), 'bundle_b64': big})
        self.assertEqual(response.status_code, 400, response.text[:200])
        self.assertIn(f'{ml_bundle.MAX_UPLOAD_BYTES:,}', response.json()['error'])
        # transport gates: ML route allows ~9 MB, every other POST stays at 3 MB
        self.assertEqual(self.admin.post(BASE, content=b'x' * 9_000_001).status_code, 413)
        self.assertEqual(self.admin.post('/api/analyzers/backups', content=b'x' * 3_000_001).status_code, 413)

    def test_missing_ml_dependency_is_503(self):
        with patch('importlib.util.find_spec', return_value=None):
            response = self.admin.post(BASE, json=upload_body())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.listing()['models'], [])

    def test_audit_failure_rolls_back_every_mutation(self):
        model = self.upload(request=True)
        with patch.object(auth, 'audit', side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self.admin.post(BASE, json=upload_body(name='never'))
            with self.assertRaises(RuntimeError):
                self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None})
        listed = self.listing()
        self.assertEqual([m['id'] for m in listed['models']], [model['id']])
        self.assertIsNone(listed['active_model_id'])
        self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None})
        with patch.object(auth, 'audit', side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self.admin.post(f'{BASE}/default', json={'active_revision': self.listing()['active_revision']})
        self.assertEqual(self.listing()['active_model_id'], model['id'])
        other = self.upload(name='other', request=True)
        with patch.object(auth, 'audit', side_effect=RuntimeError('audit down')):
            with self.assertRaises(RuntimeError):
                self.admin.delete(f"{BASE}/{other['id']}")
        self.assertEqual(len(self.listing()['models']), 2)

    # --- activation safety ---
    def test_activation_rejects_wrong_features_and_corrupt_blobs(self):
        response = self.admin.post(BASE, json=upload_body(name='five', data=make_bundle(features=[*WINDOW_FEATURES, 'extra'])))
        self.assertEqual(response.status_code, 200, response.text)
        wrong = response.json()['model']
        refused = self.admin.post(f"{BASE}/{wrong['id']}/activate", json={'active_revision': None})
        self.assertEqual(refused.status_code, 400)
        self.assertIsNone(self.listing()['active_model_id'])
        good = self.upload(name='good')
        with connect(DSN) as conn:
            conn.execute("UPDATE ops_records SET payload = jsonb_set(payload, '{bundle_b64}', to_jsonb(%s::text)) WHERE id=%s",
                         (b64(b'tampered'), good['id']))
        self.assertEqual(self.admin.post(f"{BASE}/{good['id']}/activate", json={'active_revision': None}).status_code, 409)
        self.assertIsNone(self.listing()['active_model_id'])

    def test_window_trained_model_is_uploadable_but_not_activatable(self):
        model = self.upload(name='window')
        refused = self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIsNone(self.listing()['active_model_id'])

    def test_v1_request_model_and_owner_ablation_experiment_are_uploadable_but_never_activatable(self):
        from ap_eye.tests.test_ml_request_unit import legacy_v1_bundle, synthetic_training
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        with TemporaryDirectory() as tmp:
            legacy_v1_bundle(Path(tmp) / 'v1.skops')
            train_request_bundle(detector_name='iforest', api_id='GET /notes/{id}', requests=synthetic_training(),
                                 params={'random_state': 0}, output_path=Path(tmp) / 'ablation.skops',
                                 ablation_exclude=('owner_is_other',))
            old = self.upload(name='v1 four-feature', data=(Path(tmp) / 'v1.skops').read_bytes())
            ablation = self.upload(name='owner-out ablation', data=(Path(tmp) / 'ablation.skops').read_bytes())
        self.assertEqual(('request', 'ap-eye.ml-request-features/1'), (old['unit'], old['feature_schema']))
        self.assertEqual('ap-eye.ml-request-features/2-ablation', ablation['feature_schema'])
        for model in (old, ablation):
            refused = self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None})
            self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIsNone(self.listing()['active_model_id'])  # the owner-aware production slot stays empty
        production = self.upload(name='owner-aware /2', request=True)
        self.assertEqual(self.admin.post(f"{BASE}/{production['id']}/activate", json={'active_revision': None}).status_code, 200)

    def test_variable_schema_bundle_activation_follows_291_ops_policy(self):
        """#291: a structurally-valid variable-1 bundle still needs owner_is_other to occupy the
        owner-aware slot, and is refused if it declares unique_targets_recent (no cross-batch state
        support yet) -- in both cases the previously-active model/slot must stay untouched."""
        import dataclasses
        from ap_eye.analyzers.ml_bundle import save_bundle
        from ap_eye.analyzers.ml_request_adapter import VARIABLE_REQUEST_FEATURE_SCHEMA
        from ap_eye.analyzers.train_ml_screening import train_bundle

        def variable_bundle(path: Path, features: list) -> bytes:
            rows = [[float((i + j) % 5) for j in range(len(features))] for i in range(30)]
            window = train_bundle(detector_name='iforest', features=features, api_id='GET /notes/{id}',
                                  baseline_windows=rows, params={'random_state': 0}, output_path=path.with_suffix('.tmp'))
            variable = dataclasses.replace(window, unit='request', feature_schema=VARIABLE_REQUEST_FEATURE_SCHEMA,
                                           features=features)
            save_bundle(variable, path, overwrite=True)
            return path.read_bytes()

        with TemporaryDirectory() as tmp:
            ok_bytes = variable_bundle(Path(tmp) / 'ok.skops', ['owner_is_other', 'response_bytes'])
            missing_owner_bytes = variable_bundle(Path(tmp) / 'missing_owner.skops', ['response_bytes'])
            both_bytes = variable_bundle(Path(tmp) / 'both.skops', ['owner_is_other', 'unique_targets_recent'])
        ok = self.upload(name='variable ok', data=ok_bytes)
        self.assertEqual(VARIABLE_REQUEST_FEATURE_SCHEMA, ok['feature_schema'])
        self.assertEqual(self.admin.post(f"{BASE}/{ok['id']}/activate", json={'active_revision': None}).status_code, 200)
        self.assertEqual(self.listing()['active_model_id'], ok['id'])

        missing_owner = self.upload(name='variable no owner', data=missing_owner_bytes)
        refused = self.admin.post(f"{BASE}/{missing_owner['id']}/activate", json={'active_revision': None})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(self.listing()['active_model_id'], ok['id'])  # unchanged

        both = self.upload(name='variable owner + unique_targets_recent', data=both_bytes)
        refused = self.admin.post(f"{BASE}/{both['id']}/activate", json={'active_revision': None})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(self.listing()['active_model_id'], ok['id'])  # still unchanged

    def test_real_api_id_model_is_activatable(self):
        model = self.upload(name='per api', data=make_request_bundle(api_id='GET /api/users/{id}'))
        self.assertEqual(model['api_id'], 'GET /api/users/{id}')
        self.assertEqual(self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None}).status_code, 200)

    def test_pointer_survives_a_new_app_instance(self):
        model = self.upload(request=True)
        revision = self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None}).json()['active_revision']
        restarted = TestClient(create_app(DSN), base_url='http://127.0.0.1', follow_redirects=False)
        restarted.post('/api/login', json={'username': 'root', 'password': test_ops.PASSWORD})
        listed = self.listing(restarted)
        self.assertEqual((listed['active_model_id'], listed['active_revision']), (model['id'], revision))

    # --- scopes ---
    def test_observed_and_test_sources_are_isolated(self):
        sources = {}
        for name in ('source-A', 'source-B'):
            client = TestClient(create_app(DSN, test_source=name), base_url='http://127.0.0.1', follow_redirects=False)
            self.assertEqual(client.post('/api/login', json={'username': 'root', 'password': test_ops.PASSWORD}).status_code, 200)
            sources[name] = client
        observed = self.upload(name='observed model', request=True)
        in_a = self.upload(sources['source-A'], name='A model', request=True)
        self.assertEqual([m['id'] for m in self.listing()['models']], [observed['id']])
        self.assertEqual([m['id'] for m in self.listing(sources['source-A'])['models']], [in_a['id']])
        self.assertEqual(self.listing(sources['source-B'])['models'], [])
        for client, foreign in ((sources['source-A'], observed['id']), (sources['source-B'], in_a['id']), (self.admin, in_a['id'])):
            self.assertEqual(client.post(f'{BASE}/{foreign}/activate', json={'active_revision': None}).status_code, 404)
            self.assertEqual(client.delete(f'{BASE}/{foreign}').status_code, 404)
        # independent pointers
        self.assertEqual(self.admin.post(f"{BASE}/{observed['id']}/activate", json={'active_revision': None}).status_code, 200)
        self.assertEqual(sources['source-A'].post(f"{BASE}/{in_a['id']}/activate", json={'active_revision': None}).status_code, 200)
        self.assertEqual(self.listing()['active_model_id'], observed['id'])
        self.assertEqual(self.listing(sources['source-A'])['active_model_id'], in_a['id'])
        self.assertIsNone(self.listing(sources['source-B'])['active_model_id'])
        with connect(DSN) as conn:
            ids = {ml_models.pointer_id(c) for c in ({'environment': 'observed'}, {'environment': 'test', 'source_name': 'source-A'},
                                                    {'environment': 'test', 'source_name': 'source-B'})}
            self.assertEqual(len(ids), 3)
            for context, expected in (({'environment': 'observed'}, observed['id']),
                                      ({'environment': 'test', 'source_name': 'source-A'}, in_a['id']),
                                      ({'environment': 'test', 'source_name': 'source-B'}, None)):
                snapshot = ml_models.read_active_snapshot(conn, context)
                self.assertEqual(snapshot['model_id'] if snapshot else None, expected)

    # --- concurrency / snapshots ---
    def test_concurrent_activate_and_delete_never_leave_a_dangling_pointer(self):
        for _ in range(4):
            model = self.upload(name='race', request=True)
            revision = self.listing()['active_revision']
            results = []

            def activate():
                results.append(('activate', self.login('root').post(
                    f"{BASE}/{model['id']}/activate", json={'active_revision': revision}).status_code))

            def delete():
                results.append(('delete', self.login('root').delete(f"{BASE}/{model['id']}").status_code))
            workers = [threading.Thread(target=activate), threading.Thread(target=delete)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join()
            with connect(DSN) as conn:
                snapshot = ml_models.read_active_snapshot(conn, {'environment': 'observed'})
            if snapshot and snapshot['model_id'] is not None:
                self.assertIsNotNone(snapshot['model'], f'dangling pointer after {results}')
            default = self.admin.post(f'{BASE}/default', json={'active_revision': self.listing()['active_revision']})
            self.assertEqual(default.status_code, 200)

    def test_read_active_snapshot_distinguishes_missing_default_and_dangling(self):
        context = {'environment': 'observed'}
        with connect(DSN) as conn:
            self.assertIsNone(ml_models.read_active_snapshot(conn, context))
        model = self.upload(request=True)
        revision = self.admin.post(f"{BASE}/{model['id']}/activate", json={'active_revision': None}).json()['active_revision']
        with connect(DSN) as conn:
            snapshot = ml_models.read_active_snapshot(conn, context)
            self.assertEqual((snapshot['model_id'], snapshot['revision']), (model['id'], revision))
            self.assertEqual(snapshot['model']['bundle_sha256'], ml_models.read_active_snapshot(conn, context)['model']['bundle_sha256'])
            conn.execute('DELETE FROM ops_records WHERE id=%s', (model['id'],))  # out-of-band corruption
            dangling = ml_models.read_active_snapshot(conn, context)
            self.assertEqual((dangling['model_id'], dangling['model']), (model['id'], None))
        self.assertEqual(self.admin.post(f'{BASE}/default', json={'active_revision': revision}).status_code, 200)
        with connect(DSN) as conn:
            self.assertEqual(ml_models.read_active_snapshot(conn, context)['model_id'], None)


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class SeedShippedBundlesTests(unittest.TestCase):
    """#327: an admin should find the shipped request bundles already uploaded, opt-in only."""

    def setUp(self):
        with connect(DSN) as conn:
            auth.ensure_schema(conn)
            conn.execute("TRUNCATE apis, api_changes, users, sessions, audit_log, ops_records")

    def seed(self, conn, context, username='system'):
        return ml_models.seed_shipped_bundles(
            conn, context, username, lambda action, target: auth.audit(conn, username, action, 'ok', target))

    def test_seeds_exactly_the_shipped_bundles_without_activating(self):
        context = {'environment': 'observed'}
        with connect(DSN) as conn:
            seeded = self.seed(conn, context)
        self.assertEqual(sorted(seeded), ['cblof', 'ocsvm'])
        with connect(DSN) as conn:
            listing = ml_models.list_models(conn, context, 50, 0)
        self.assertEqual(sorted(m['detector_name'] for m in listing['models']), ['cblof', 'ocsvm'])
        self.assertIsNone(listing['active_model_id'])  # seeding never activates

    def test_seeding_twice_does_not_duplicate(self):
        context = {'environment': 'observed'}
        with connect(DSN) as conn:
            self.seed(conn, context)
            second_pass = self.seed(conn, context)
        self.assertEqual(second_pass, [])
        with connect(DSN) as conn:
            listing = ml_models.list_models(conn, context, 50, 0)
        self.assertEqual(len(listing['models']), 2)

    def test_seeding_is_logged_in_the_audit_trail(self):
        """곽민경 리뷰: a seeded upload must not be invisible in the audit log."""
        context = {'environment': 'observed'}
        with connect(DSN) as conn:
            self.seed(conn, context)
        with connect(DSN) as conn:
            rows = [(r['username'], r['action'], r['result']) for r in auth.list_audit(conn)]
        uploads = [r for r in rows if r[1] == 'ml_model.upload']
        self.assertEqual(len(uploads), 2)
        self.assertTrue(all(r[0] == 'system' and r[2] == 'ok' for r in uploads))

    def test_deleting_a_seeded_model_is_respected_on_the_next_seed_pass(self):
        """곽민경 리뷰: a deleted seeded bundle must not silently come back on the next restart."""
        context = {'environment': 'observed'}
        with connect(DSN) as conn:
            self.seed(conn, context)
            listing = ml_models.list_models(conn, context, 50, 0)
            cblof_id = next(m['id'] for m in listing['models'] if m['detector_name'] == 'cblof')
            ml_models.delete(conn, context, cblof_id, lambda action, target: auth.audit(conn, 'root', action, 'ok', target))
            second_pass = self.seed(conn, context)  # simulates the next app restart with the env var still on
        self.assertEqual(second_pass, [])  # neither cblof (deleted) nor ocsvm (still present) is re-seeded
        with connect(DSN) as conn:
            listing = ml_models.list_models(conn, context, 50, 0)
        self.assertEqual(sorted(m['detector_name'] for m in listing['models']), ['ocsvm'])  # cblof stays gone

    def test_app_startup_only_seeds_when_opted_in_env_var_is_set(self):
        from unittest.mock import patch

        from ap_eye.ops.server import create_app

        with TestClient(create_app(DSN)):
            pass  # no env var set: lifespan must not touch the model list
        with connect(DSN) as conn:
            self.assertEqual(ml_models.list_models(conn, {'environment': 'observed'}, 50, 0)['models'], [])

        with patch.dict(os.environ, {'AP_EYE_SEED_SHIPPED_ML_MODELS': '1'}):
            with TestClient(create_app(DSN)):
                pass  # opted in: lifespan seeds exactly once
        with connect(DSN) as conn:
            listing = ml_models.list_models(conn, {'environment': 'observed'}, 50, 0)
        self.assertEqual(sorted(m['detector_name'] for m in listing['models']), ['cblof', 'ocsvm'])
        self.assertIsNone(listing['active_model_id'])

    def test_opted_in_seeding_never_fires_for_a_test_scoped_app(self):
        """A test_source app is always 'test'-scoped; the opt-in env var must not leak models into it."""
        from unittest.mock import patch

        from ap_eye.ops.server import create_app

        with patch.dict(os.environ, {'AP_EYE_SEED_SHIPPED_ML_MODELS': '1'}):
            with TestClient(create_app(DSN, test_source='seed-leak-check')):
                pass
        with connect(DSN) as conn:
            observed = ml_models.list_models(conn, {'environment': 'observed'}, 50, 0)['models']
            scoped = ml_models.list_models(conn, {'environment': 'test', 'source_name': 'seed-leak-check'}, 50, 0)['models']
        self.assertEqual(observed, [])
        self.assertEqual(scoped, [])


if __name__ == '__main__':
    unittest.main()
