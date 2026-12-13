"""Offline recovery contracts: no labels, future identities, cross-run history or raw payload exports."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from ap_eye.research.artex_feature_recovery import (DATASET, ROOT, REPORT, extract, measure,
                                                   read_jsonl, recover, saved_policy_decisions)


CONFIG = {'test': {'owners': {'GET /objects/{id}': {'owner': '/owner', 'owner_only': True}},
                   'selves': {'GET /me': {'user': '/id'}}}}


def fixture(number, path='/objects/1', body=None, *, run='run-a', actor='hmac:actor', alias='A',
            logged='full', method='GET', query='', seconds=None):
    time = f'2026-11-26T00:00:{number if seconds is None else seconds:02d}Z'
    source = {'@timestamp': time, 'url': {'path': path, 'query': query},
              'http': {'request': {'method': method}, 'response': {'status_code': 200}},
              'ap_eye': {'duration_ms': 12.5,
                         'request': {'headers': {'authorization': actor} if actor else {},
                                     'body': {'bytes': 0, 'logged': 'empty'}},
                         'response': {'body': {'bytes': 42, 'logged': logged, 'content': body}}}}
    raw = {'campaign_request_id': str(number), 'campaign_app': 'test', 'campaign_run_id': run,
           'filebeat_source': source}
    public = {'request_id': str(number), 'app': 'test', 'run_id': run, 'actor_alias': alias,
              '@timestamp': time, 'http_method': method, 'http_status': 200}
    return raw, public


def run_rows(fixtures, config=CONFIG):
    return recover([row[0] for row in fixtures], [row[1] for row in fixtures], config)


class RecoveryTests(unittest.TestCase):
    def test_no_future_identity_and_no_cross_run_identity(self):
        rows = run_rows([fixture(1, body={'owner': 2}), fixture(2, '/me', {'id': 1}),
                         fixture(3, body={'owner': 2}), fixture(4, body={'owner': 2}, run='run-b')])
        self.assertEqual([r['features']['owner_is_other'] for r in rows], [-1, -1, 1, -1])
        self.assertEqual(rows[0]['missing']['owner_is_other'], 'requester_not_linked_yet')

    def test_login_non_get_remains_in_identity_history(self):
        config = deepcopy(CONFIG)
        config['test']['logins'] = {'POST /login': {'user': '/id', 'token': '/token'}}
        rows = run_rows([fixture(1, '/login', {'id': 1, 'token': 'hmac:actor'}, method='POST', actor=None),
                         fixture(2, body={'owner': 1}), fixture(3, body={'owner': 2})], config)
        self.assertEqual([r['features']['owner_is_other'] for r in rows], [0, 1])

    def test_labels_and_owner_alias_cannot_change_features(self):
        fixtures = [fixture(1, '/me', {'id': 1}), fixture(2, body={'owner': 2})]
        expected = run_rows(fixtures)
        for raw, public in fixtures:
            for item in (raw, public):
                item.update(resource_owner_alias='A', owner_alias='A', label='normal', outcome='normal',
                            behavior_intent='normal', planner_intent_direction='normal')
        self.assertEqual(run_rows(fixtures), expected)

    def test_sequence_alias_run_api_and_anonymous_boundaries(self):
        rows = run_rows([fixture(1, '/objects/10'), fixture(2, '/objects/11'),
                         fixture(3, '/objects/12', run='run-b'), fixture(4, '/objects/13', alias='B'),
                         fixture(5, '/objects/14', actor=None), fixture(6, '/other/15'),
                         fixture(7, '/objects/a-uuid')])
        self.assertEqual([r['features']['record_sequential'] for r in rows], [-1, 1, -1, -1, -1, -1, -1])
        # Input order must not change causal results when timestamps differ.
        fixtures = [fixture(1, '/objects/10'), fixture(2, '/objects/11')]
        self.assertEqual(run_rows(fixtures), run_rows(list(reversed(fixtures))))

    def test_missing_capture_is_not_zero(self):
        rows = run_rows([fixture(1, body=None, logged='withheld'), fixture(2, body={'owner': 1}, query=None)])
        self.assertEqual(rows[0]['features']['response_object_count'], -1)
        self.assertIsNone(rows[0]['unscorable_reason'])
        self.assertEqual(rows[1]['features']['query_param_count'], -1)
        self.assertEqual(rows[1]['unscorable_reason'], 'missing_feature')

    def test_query_counts_components_and_does_not_export_values(self):
        row = run_rows([fixture(1, body={'owner': 'PRIVATE_SENTINEL'},
                                query='a=PRIVATE_SENTINEL&a=second&&flag')])[0]
        self.assertEqual(row['features']['query_param_count'], 3)
        self.assertNotIn('PRIVATE_SENTINEL', json.dumps(row))
        self.assertNotIn('hmac:actor', json.dumps(row))

    def test_duplicates_and_mismatches_fail(self):
        fixture1 = fixture(1)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            run_rows([fixture1, fixture1])
        raw, public = fixture(2)
        public['run_id'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'grouping'):
            run_rows([(raw, public)])

    def test_raw_hash_is_checked_before_parsing(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'raw.ndjson'
            path.write_text('not JSON', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'SHA256'):
                extract(path, Path(temp) / 'output')
            self.assertFalse((Path(temp) / 'output').exists())

    def test_payment_owners_come_from_returned_items(self):
        config = json.loads((ROOT / REPORT / 'ownership.json').read_text(encoding='utf-8'))
        config = {'test': config['vuln-bank']}
        rows = run_rows([fixture(1, '/api/v1/merchants/me', {'merchant': {'id': 1}}),
                         fixture(2, '/api/v1/payments/merchant_id/1',
                                 {'merchant_id': 1, 'payments': [{'merchant_id': 2}]}),
                         fixture(3, '/api/v1/payments/merchant_id/2', {'merchant_id': 2, 'payments': []})], config)
        self.assertEqual([r['features']['owner_is_other'] for r in rows], [-1, 1, -1])

    def test_held_and_pending_do_not_become_alerts_or_normal(self):
        rows = [{'request_id': str(i)} for i in range(4)]
        truth = {str(i): {'label': label} for i, label in enumerate(['bola', 'normal', 'pending', 'normal'])}
        decisions = {'0': 'held', '1': 'alert', '2': 'clear', '3': 'clear'}
        result = measure(rows, truth, decisions)
        self.assertEqual((result['bola'], result['normal'], result['pending']), (1, 2, 1))
        self.assertEqual(result['alert_recall'], 0)
        self.assertEqual(result['retained_recall'], 1)
        self.assertEqual(result['alert_fpr'], 0.5)

    def test_saved_policy_replay_preserves_original_selection_and_counts(self):
        ids = {row['request_id'] for row in read_jsonl(ROOT / DATASET / 'request-records.jsonl')
               if row['http_method'] == 'GET'}
        decisions, hashes = saved_policy_decisions(ROOT, ids)
        self.assertEqual(len(ids), 656)
        self.assertEqual(len(hashes), 9)
        for number, expected in ((1, 67), (2, 66), (3, 66)):
            choices = decisions[f'jev_saved_policy_id_rule-r{number}']
            self.assertEqual(set(choices), ids)
            self.assertEqual(sum(value != 'clear' for value in choices.values()), expected)


if __name__ == '__main__':
    unittest.main()
