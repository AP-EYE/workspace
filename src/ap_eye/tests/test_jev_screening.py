"""Ops Jev screening (#312): payload privacy, policy lookup, history trimming, client contract (no network)."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from ap_eye.inventory.traffic import spec_templates
from ap_eye.screening.jev import JevClient, JevPolicy, Projection, build_payload, load_jev_from_env
from ap_eye.research.jev_probe import MODEL

RAW_USER, OTHER = 'user-alice', 'user-bob'


def event(actor='hmac:aaa', path='/api/orders/17', content=None, query='', time='2026-12-05T00:00:00Z'):
    return {'time': time, 'method': 'GET', 'path': path, 'query': query, 'status': 200, 'actor': actor,
            'duration_ms': 3, 'request': {'bytes': 0, 'logged': 'none', 'content': None},
            'response': {'bytes': 50, 'logged': 'full', 'content': content or {'order': {'user_id': OTHER, 'total': 5}}}}


def answer(choice='suspect', tokens=1000):
    data = {'model': MODEL, 'usage': {'input_tokens': tokens}, 'answers': {'screening': {
        'type': 'choice', 'choice': choice, 'probabilities': {'normal': 0.1, 'suspect': 0.8, 'insufficient': 0.1}}}}
    response = MagicMock()
    response.read.return_value = json.dumps(data).encode()
    response.__enter__.return_value = response
    opener = MagicMock()
    opener.open.return_value = response
    return opener


class JevScreeningTests(unittest.TestCase):
    def setUp(self):
        self.projection = Projection(b'k' * 32)
        self.policy = JevPolicy({'policies': [{'path': '/api/orders/.+', 'rule': 'owner_only', 'owner_location': 'response /order/user_id'}]})

    def test_payload_hides_raw_values_and_links_requester(self):
        payload = build_payload(event(), [], self.policy.policy_for('/api/orders/17'), RAW_USER, self.projection, 'scope')
        text = json.dumps(payload)
        for secret in (RAW_USER, OTHER, 'hmac:aaa'):
            self.assertNotIn(secret, text)
        state = payload['state']
        self.assertEqual(state['ownership']['requester_identity'], self.projection.ref(RAW_USER))
        self.assertEqual(state['current_request']['response_body']['json']['order']['user_id'], self.projection.ref(OTHER))
        self.assertEqual(state['policy']['rule'], 'owner_only')
        self.assertTrue(state['current_request']['authorization_header_present'])

    def test_path_values_never_sent(self):
        templates = spec_templates([
            {'method': 'GET', 'path': '/api/user/{username}'},
            {'method': 'GET', 'path': '/api/orders/{id}'},
            {'method': 'POST', 'path': '/api/user/orders'},
        ])
        projection = Projection(b'k' * 32, templates)
        payload = build_payload(event(path='/api/user/orders'), [event(path='/api/orders/%75ser')],
                                {}, None, projection, 's')
        state = payload['state']
        self.assertEqual(state['current_request']['path'], '/api/user/{%s}' % projection.ref('orders'))
        self.assertEqual(state['previous_requests_same_run'][0]['path'], '/api/orders/{%s}' % projection.ref('user'))
        self.assertEqual(projection.path('/api/unregistered/orders', 'GET').count('{ref_'), 3)

    def test_conflicting_templates_mask_an_ambiguous_literal(self):
        templates = spec_templates([
            {'method': 'GET', 'path': '/api/user/search'},
            {'method': 'GET', 'path': '/api/user/{username}'},
        ])
        projection = Projection(b'k' * 32, templates)
        self.assertEqual(projection.path('/api/user/search', 'GET'), '/api/user/{%s}' % projection.ref('search'))

    def test_requester_states(self):
        anon = build_payload(event(actor=None), [], {}, RAW_USER, self.projection, 's')
        self.assertEqual(anon['state']['ownership']['requester_identity'], 'anonymous')
        unknown = build_payload(event(), [], {}, None, self.projection, 's')
        self.assertEqual(unknown['state']['ownership']['requester_identity'], 'unknown')
        cookie = build_payload(event(actor='session=hmac:c'), [], {}, None, self.projection, 's')['state']['current_request']
        self.assertEqual((cookie['authorization_header_present'], cookie['cookie_header_present']), (False, True))

    def test_policy_fallback_and_query(self):
        self.assertTrue(self.policy.policy_for('/api/cart').get('rule').startswith('not defined'))
        current = build_payload(event(query=None), [], {}, None, self.projection, 's')['state']['current_request']
        self.assertEqual(current['query'], 'not_captured')
        current = build_payload(event(query='username=alice'), [], {}, None, self.projection, 's')['state']['current_request']
        self.assertEqual(current['query'], [{'username': self.projection.ref('alice')}])

    def test_history_last_three_and_size_trim(self):
        history = [event(time=f't{i}') for i in range(5)]
        state = build_payload(event(), history, {}, None, self.projection, 's')['state']
        self.assertEqual([h['timestamp'] for h in state['previous_requests_same_run']], ['t2', 't3', 't4'])
        bulky = {f'k{i}': [{f'n{j}': 123456 for j in range(24)}] * 4 for i in range(24)}  # strings shrink to refs
        big = [event(content=bulky) for _ in range(3)]
        state = build_payload(event(), big, {}, None, self.projection, 's')['state']
        self.assertLess(len(state['previous_requests_same_run']), 3)

    def test_client_contract_and_budget(self):
        opener = answer(tokens=1_000_000)
        client = JevClient('secret-key', budget_usd=0.05, opener=opener)
        result = client.screen({'x': 1})
        self.assertEqual(result['choice'], 'suspect')
        sent = opener.open.call_args[0][0]
        self.assertEqual(sent.get_header('Authorization'), 'Bearer secret-key')
        client.screen({'x': 1})  # $0.042 spent, still under budget
        with self.assertRaises(RuntimeError):
            client.screen({'x': 1})  # $0.084 spent
        with self.assertRaises(ValueError):
            JevClient('')

    def test_env_and_example(self):
        with patch.dict(os.environ, {'AP_EYE_JEV_POLICY': ''}):
            self.assertIsNone(load_jev_from_env())
        example = Path(__file__).resolve().parents[2] / 'examples' / 'jev-policy-artex.json'
        with patch.dict(os.environ, {'AP_EYE_JEV_POLICY': str(example), 'TYPESAFE_API_KEY': 'k'}):
            policy, client = load_jev_from_env()
        self.assertTrue(policy.policy_for('/api/v1/payments/merchant_id/9')['rule'].startswith('owner_only: a merchant'))
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp, 'p.json')
            bad.write_text('{"policies": [{"path": "/x"}]}', encoding='utf-8')
            with patch.dict(os.environ, {'AP_EYE_JEV_POLICY': str(bad)}), self.assertRaises(ValueError):
                load_jev_from_env()


if __name__ == '__main__':
    unittest.main()
