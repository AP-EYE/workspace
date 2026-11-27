"""Actual local traffic, disjoint actors/times, normal-only fitting and held-out evaluation (#255).

No source timestamps or labels are rewritten. This measures the existing four-feature
window model, not a new request classifier or general production BOLA performance.
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import json
import math
import os
from pathlib import Path
import secrets
import re
import time
from urllib.request import Request, build_opener, HTTPCookieProcessor

from ap_eye.analyzers.behavior_rules import evaluate_events
from ap_eye.analyzers.contract import EVENT_KEYS
from ap_eye.analyzers.ml_bundle import save_bundle
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES, window_to_vector
from ap_eye.analyzers.train_ml_screening import train_bundle
from ap_eye.collector.gateway import read_gateway_log
from ap_eye.collector.session import es_search
from ap_eye.inventory.store import connect
from ap_eye.model.routing import sequential_first_stage
from ap_eye.model.stage2 import analyze_stage2, prepare_routed_input
from ap_eye.ops.live_analysis import build_ml_result
from ap_eye.ops.operations import normalize_events
from ap_eye.ops.session_context import enrich

API = 'GET /api/users/{id}'
SECONDS = 15
DSN = 'postgresql://ap_eye:ap_eye_dev@postgres:5432/ap_eye_demo_test'
SOURCE = 'VulnShop integrated service'


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def sha(value):
    return hashlib.sha256(value).hexdigest()


def calibrate_threshold(scores, max_false_positive_rate=.05):
    """Conservative finite-sample upper order statistic; never reads test labels."""
    values = sorted(float(value) for value in scores)
    if not values or not all(math.isfinite(value) for value in values):
        raise ValueError('finite normal calibration scores required')
    if not 0 <= max_false_positive_rate < 1:
        raise ValueError('invalid false-positive target')
    index = min(len(values) - 1, math.ceil((1 - max_false_positive_rate) * (len(values) + 1)) - 1)
    return values[index]


def metrics(rows, prediction):
    """Rates retain abstentions in the total denominators; scored recall is separate."""
    positive = [row for row in rows if row['gold']]
    negative = [row for row in rows if not row['gold']]
    tp = sum(row[prediction] is True for row in positive)
    fp = sum(row[prediction] is True for row in negative)
    fn = sum(row[prediction] is False for row in positive)
    tn = sum(row[prediction] is False for row in negative)
    abstain_pos = sum(row[prediction] is None for row in positive)
    abstain_neg = sum(row[prediction] is None for row in negative)
    ratio = lambda n, d: n / d if d else None
    return {'n': len(rows), 'positive': len(positive), 'negative': len(negative),
            'tp': tp, 'fp': fp, 'fn_scored': fn, 'tn': tn,
            'abstain_positive': abstain_pos, 'abstain_negative': abstain_neg,
            'detection_rate_all_positive': ratio(tp, len(positive)),
            'false_positive_rate_all_negative': ratio(fp, len(negative)),
            'abstention_rate': ratio(abstain_pos + abstain_neg, len(rows)),
            'recall_scored_only': ratio(tp, tp + fn), 'precision': ratio(tp, tp + fp)}


class Experiment:
    def __init__(self, gateway, output, run_id):
        self.gateway, self.output, self.run_id = gateway, Path(output), run_id
        self.public = self.output / 'public'
        self.public.mkdir(exist_ok=True)
        self.opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.cases, self.observations = [], []
        self.accounts = {}

    def call(self, path, *, body=None, token=None, ops=False):
        base = 'http://127.0.0.1:52180' if ops else self.gateway
        headers = {'Content-Type': 'application/json', 'User-Agent': 'AP-EYE-ML-eval/' + self.run_id}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        req = Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        opener = self.opener if ops else build_opener()
        with opener.open(req, timeout=30) as response:
            return json.load(response), response.headers.get('X-AP-EYE-Request-ID')

    def prepare(self, split, count):
        for index in range(count):
            alias = f'{split}-{index:02d}'
            username = 'ape_ml_' + self.run_id.replace('-', '') + '_' + alias
            password = secrets.token_urlsafe(18)
            user, _ = self.call('/api/auth/register', body={
                'username': username, 'email': username + '@example.invalid', 'password': password})
            self.accounts[alias] = {'id': user['user']['id'], 'username': username, 'password': password}
        # Intended rights recorded before observations, independent of detector output.
        write(self.public / 'policy.json', {'rule': 'Each controlled user may read only their own profile.',
            'scope': API, 'source': 'https://github.com/sr33jih/vulnshop/blob/1da4c184a4b47dc3c0e01c8723d86ed64efe32d0/backend/routes/users.js',
            'test_accounts_only': True,
            'owners': {alias: value['id'] for alias, value in self.accounts.items()}})

    def one_case(self, split, index, round_index, start):
        alias = f'{split}-{index:02d}'
        own = self.accounts[alias]
        kind = 'normal'
        if split == 'test':
            kind = ('normal_single', 'normal_regular', 'normal_busy', 'bola_single',
                    'bola_quiet', 'bola_burst', 'mixed')[index // 4]
        self.call('/api/products')
        login, _ = self.call('/api/auth/login', body={'username': own['username'], 'password': own['password']})
        token = login['token']
        other = self.accounts[f'{split}-{(index + 1) % (28 if split == "test" else 12):02d}']['id']
        third = self.accounts[f'{split}-{(index + 2) % (28 if split == "test" else 12):02d}']['id']
        count = 2 + (index + round_index) % 4
        targets = [own['id']] * count
        if kind == 'normal_single': targets = [own['id']]
        if kind == 'normal_regular': targets = [own['id']] * 3
        if kind == 'normal_busy': targets = [own['id']] * 5
        if kind == 'bola_single': targets = [other]
        if kind == 'bola_quiet': targets = [other] * 3
        if kind == 'bola_burst': targets = [other, third] * 4
        if kind == 'mixed': targets = [own['id'], other, own['id']]
        ids, labels = [], []
        for position, target in enumerate(targets):
            response, request_id = self.call(f'/api/users/{target}', token=token)
            assert response['user']['id'] == target and request_id
            ids.append(request_id)
            labels.append(target != own['id'])
            if position + 1 < len(targets):
                time.sleep(.08 if kind == 'bola_burst' else (.28, .52, .76)[index % 3])
        return {'case_id': f'{alias}-r{round_index}', 'split': split, 'actor_alias': alias,
                'kind': kind, 'start': start, 'request_ids': ids,
                'request_gold': labels, 'gold': any(labels), 'policy_ref': 'policy.json'}

    def collect(self, split, rounds, count):
        for round_index in range(rounds):
            # Actual wall time, never rewrite gateway timestamps to manufacture windows.
            deadline = (math.floor(time.time() / SECONDS) + 1) * SECONDS + 3
            while time.time() < deadline:
                time.sleep(max(.01, min(.5, deadline - time.time())))
            stamp = math.floor(time.time() / SECONDS) * SECONDS
            start = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
            with ThreadPoolExecutor(max_workers=count) as pool:
                cases = list(pool.map(lambda index: self.one_case(split, index, round_index, start), range(count)))
            self.cases.extend(cases)
            write(self.public / 'cases.json', self.cases)
            self.extract(cases)
            print(f'{split}: round {round_index + 1}/{rounds}, {len(cases)} real windows captured', flush=True)

    def extract(self, cases):
        events, counts = read_gateway_log((self.output / 'private/access.log').read_text().splitlines())
        assert counts['failed'] == 0
        lookup = {event['request_id']: event for event in events}
        with connect(DSN) as conn:
            for case in cases:
                raw = [lookup[request_id] for request_id in case['request_ids']]
                normalized, _ = normalize_events(conn, raw)
                safe = [{key: item[key] for key in EVENT_KEYS if key in item} for item in normalized]
                assert len(safe) == len(case['request_ids'])
                for event in safe:
                    event['record_id'] = sha((API + '\0' + str(event['record_id'])).encode())
                    at = datetime.fromisoformat(event['timestamp']).timestamp()
                    assert datetime.fromisoformat(case['start']).timestamp() <= at < datetime.fromisoformat(case['start']).timestamp() + SECONDS
                observed, rule, _ = evaluate_events(safe, api_id=API, actor=safe[0]['actor'],
                    start=case['start'], seconds=SECONDS, config=self.rules)
                assert observed['requests'] == len(safe)
                vector = window_to_vector(observed)
                self.observations.append({**case, 'events': safe, 'window': observed, 'rule_result': rule,
                                          'vector': vector['observed_window'] if vector else None})
        write(self.public / 'windows.json', self.observations)

    def train_activate(self):
        training = [row['vector'] for row in self.observations if row['split'] == 'train']
        validation = [row['vector'] for row in self.observations if row['split'] == 'validation']
        assert len(training) == 48 and len(validation) == 24
        assert all(row is not None for row in training + validation)
        path = self.output / 'model.skops'
        bundle = train_bundle(detector_name='iforest', features=list(WINDOW_FEATURES), api_id=API,
            baseline_windows=training, params={'n_estimators': 64, 'contamination': .1, 'random_state': 255, 'n_jobs': 1}, output_path=path)
        original = bundle.threshold
        scores = bundle.model.decision_function(validation).tolist()
        bundle.threshold = calibrate_threshold(scores)
        bundle.model.threshold_ = bundle.threshold
        bundle.threshold_validated = True
        save_bundle(bundle, path, overwrite=True)
        self.model_id = self.call('/api/analyzers/ml-models', ops=True, body={
            'name': 'VulnShop own-profile IForest ' + self.run_id, 'detector_name': 'iforest',
            'bundle_b64': base64.b64encode(path.read_bytes()).decode()})[0]['model']['id']
        current = self.call('/api/analyzers/ml-models', ops=True)[0]
        self.previous_model = {'id': current['active_model_id'], 'revision': current['active_revision']}
        self.call(f'/api/analyzers/ml-models/{self.model_id}/activate', ops=True,
                  body={'active_revision': current['active_revision']})
        active = self.call('/api/analyzers/ml-models', ops=True)[0]
        assert active['active_model_id'] == self.model_id
        self.training = {'model_id': self.model_id, 'api_id': API, 'features': list(WINDOW_FEATURES),
            'trained_windows': len(training), 'normal_calibration_windows': len(validation),
            'normal_calibration_scores': scores, 'original_pyod_threshold': original,
            'threshold': bundle.threshold, 'normal_calibration_false_positive_rate': sum(s > bundle.threshold for s in scores) / len(scores),
            'threshold_protocol': 'upper order statistic at target FPR .05 on normal validation only; frozen before test',
            'threshold_validated_scope': 'local calibration only, not general detection quality',
            'bundle_sha256': sha(path.read_bytes()), 'previous_active_model_id': self.previous_model['id']}
        write(self.public / 'training.json', self.training)
        print(f'Activated real-traffic model: {self.model_id}; evaluation has not started.', flush=True)

    def evaluate(self):
        rows, requests = [], []
        for case in [item for item in self.observations if item['split'] == 'test']:
            with connect(DSN) as conn:
                ml = build_ml_result(case['window'], conn=conn, environment='test', source_name=SOURCE)
                served_ml, route = sequential_first_stage(case['rule_result'], lambda: ml, window_verified=True)
            if case['vector'] is not None:
                assert ml['status'] == 'ok' and ml['detail']['model_id'] == self.model_id
                assert ml['detail']['model_source'] == 'uploaded'
            ml_prediction = ml.get('anomalous') if ml['status'] == 'ok' else None
            routed = True if route['state'] == 'suspect' else False if route['state'] == 'no_signal' else None
            row = {**case, 'ml_result': ml, 'routed_ml_result': served_ml, 'route': route,
                   'ml_prediction': ml_prediction, 'route_prediction': routed}
            rows.append(row)
            requests.extend({'request_id': rid, 'case_id': case['case_id'], 'kind': case['kind'], 'gold': gold,
                             'ml_prediction': ml_prediction, 'route_prediction': routed}
                            for rid, gold in zip(case['request_ids'], case['request_gold']))
        write(self.public / 'evaluation-windows.json', rows)
        write(self.public / 'evaluation-requests.json', requests)
        kinds = sorted({row['kind'] for row in rows})
        self.report = {'scope': 'one pinned local VulnShop API; authored controlled scenarios, real HTTP; not general production accuracy',
            'run_id': self.run_id, 'training': self.training,
            'window_ml': metrics(rows, 'ml_prediction'), 'window_sequential_route': metrics(rows, 'route_prediction'),
            'request_lifted_ml': metrics(requests, 'ml_prediction'),
            'request_lifted_sequential_route': metrics(requests, 'route_prediction'),
            'request_metric_note': 'A window flag is assigned to every request in that window; requests are not independent classifier samples.',
            'by_kind': {kind: {'ml': metrics([row for row in rows if row['kind'] == kind], 'ml_prediction'),
                              'route': metrics([row for row in rows if row['kind'] == kind], 'route_prediction')} for kind in kinds}}
        write(self.public / 'report.json', self.report)
        print(json.dumps({'window_ml': self.report['window_ml'], 'window_route': self.report['window_sequential_route']}), flush=True)
        # Exact ES handoff proof for every measured request; no relabeling from status alone.
        expected = [request['request_id'] for request in requests]
        deadline = time.monotonic() + 120
        while True:
            hits = es_search()({'query': {'terms': {'http.request.id': expected}}, 'size': len(expected)})
            observed_ids = [hit['_source']['http']['request']['id'] for hit in hits]
            if sorted(observed_ids) == sorted(expected): break
            if time.monotonic() > deadline: raise TimeoutError('evaluation requests not all indexed')
            time.sleep(3)
        self.report['es_evaluation_request_count'] = len(hits)
        stage2 = []
        config = json.loads((Path('/repo/src/examples/service-stage2.json')).read_text())
        # Two declared representative candidate probes. Do not extrapolate to all test cases.
        for kind in ('bola_burst', 'mixed'):
            row = next(item for item in rows if item['kind'] == kind)
            prepared = prepare_routed_input(row['rule_result'], row['routed_ml_result'], row['route'])
            anchor = next(rid for rid, gold in zip(row['request_ids'], row['request_gold']) if gold)
            prepared = enrich(prepared, anchor)
            outcome = analyze_stage2(prepared, analysis_id=row['case_id'], config=config)
            stage2.append({'case_id': row['case_id'], 'kind': kind, 'gold': True, **outcome,
                           'session_event_count': len(prepared['session']['events'])})
            self.report['stage2_representative_probes'] = stage2
            write(self.public / 'report.json', self.report)
            print(f'Stage2 representative {kind}: {outcome["result"]["status"]}', flush=True)
        self.report['stage2_probe_note'] = 'Two predeclared representative positive candidates only; not a balanced end-to-end accuracy estimate. Ground-truth policy is not sent to the model.'
        write(self.public / 'report.json', self.report)

    def verify_serving(self):
        """Prove a fresh request used the active model in the background operations worker."""
        self.call('/api/login', ops=True, body={'username': 'admin', 'password': os.environ['AP_EYE_SERVICE_ADMIN_PASSWORD']})
        active = self.call('/api/analyzers/ml-models', ops=True)[0]
        assert active['active_model_id'] == self.model_id
        original = self.gateway
        self.gateway = 'http://gateway:8080'
        try:
            deadline = (math.floor(time.time() / SECONDS) + 1) * SECONDS + 3
            while time.time() < deadline:
                time.sleep(max(.01, min(.5, deadline - time.time())))
            login, _ = self.call('/api/auth/login', body={'username': 'john_doe', 'password': 'password123'})
            request_ids = []
            for _ in range(3):
                body, request_id = self.call(f'/api/users/{login["user"]["id"]}', token=login['token'])
                assert body['user']['id'] == login['user']['id']
                request_ids.append(request_id)
                time.sleep(.7)
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                state = self.call('/api/operations', ops=True)[0]
                matching = [row for row in state['analyses'] if row['payload'].get('anchor_request_id') in request_ids]
                if matching:
                    payload = matching[0]['payload']
                    ml = payload['ml_result']
                    assert ml['status'] == 'ok' and ml['detail']['model_id'] == self.model_id
                    assert ml['detail']['model_source'] == 'uploaded'
                    write(self.public / 'live-serving.json', {'model_id': self.model_id,
                        'analysis_id': matching[0]['id'], 'request_ids': request_ids, 'ml_result': ml,
                        'route': payload['routing'], 'active_model_id': active['active_model_id'],
                        'verified_at': datetime.now(timezone.utc).isoformat()})
                    print('Live operations API and background worker used the uploaded model.', flush=True)
                    return
                time.sleep(1)
            raise TimeoutError('live model source not confirmed in operations API')
        finally:
            self.gateway = original

    def run(self):
        # The protocol is saved before collecting or examining scores.
        write(self.public / 'protocol.json', {'run_id': self.run_id, 'api_id': API, 'window_seconds': SECONDS,
            'train': {'actors': 12, 'rounds': 4, 'normal_only': True},
            'validation': {'actors': 12, 'rounds': 2, 'normal_only': True, 'target_fpr': .05},
            'test': {'actors': 28, 'rounds': 1, 'kinds': ['normal_single', 'normal_regular', 'normal_busy', 'bola_single', 'bola_quiet', 'bola_burst', 'mixed']},
            'stage2_probes': ['first bola_burst', 'first mixed'], 'separation': 'disjoint actors, owned objects and wall-clock collection windows',
            'threshold_frozen_before_test': True,
            'production_queue_isolation': 'dedicated gateway log and Filebeat; existing rules unchanged; model activation planned'})
        for attempt in range(30):
            try:
                self.call('/api/products')
                break
            except OSError:
                if attempt == 29: raise
                time.sleep(1)
        self.call('/api/login', ops=True, body={'username': 'admin', 'password': os.environ['AP_EYE_SERVICE_ADMIN_PASSWORD']})
        state = self.call('/api/operations', ops=True)[0]
        self.rules = state['rules']
        if isinstance(self.rules, dict) and 'config' in self.rules: self.rules = self.rules['config']
        write(self.public / 'rule-snapshot.json', self.rules)
        self.prepare('train', 12)
        self.collect('train', 4, 12)
        self.prepare('validation', 12)
        self.collect('validation', 2, 12)
        self.train_activate()
        self.prepare('test', 28)
        self.collect('test', 1, 28)
        self.evaluate()
        self.verify_serving()
        print('Real traffic ML training, activation and held-out evaluation complete.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--gateway', default='http://gateway:8080')
    parser.add_argument('--output', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--verify-serving', action='store_true')
    args = parser.parse_args()
    if args.verify_serving:
        experiment = Experiment(args.gateway, args.output, args.run_id)
        experiment.model_id = json.loads((experiment.public / 'training.json').read_text())['model_id']
        experiment.verify_serving()
    elif not re.fullmatch(r'http://ap-eye-ml-[a-z0-9-]+:8080', args.gateway):
        raise SystemExit('Only the experiment-owned internal gateway is accepted')
    else:
        Experiment(args.gateway, args.output, args.run_id).run()
