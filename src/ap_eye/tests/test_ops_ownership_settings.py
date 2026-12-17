"""#286: owner field suggestions on the dashboard and the saved ownership configuration.

The unit part needs no database. The API part runs against the separate *_test PostgreSQL database.
"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from ap_eye.collector.gateway import to_event
from ap_eye.inventory.store import connect
from ap_eye.ops import auth, ownership_settings
from ap_eye.ops.server import create_app
from ap_eye.screening.ownership import Ownership
from ap_eye.tests import test_ops
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests.test_owner_suggest import LOGINS, memos, vulnshop

BASE = '/api/analyzers/ownership'
RAW = ('hmac:alice-token', 'user5@x.test', 'user6@x.test')  # tokens and e-mails in the synthetic responses


def log_text(records) -> str:
    return ''.join(json.dumps(record) + '\n' for record in records)


def evidence_only(records):
    """The integrated service's evidence.js keeps byte counts and derived evidence, never the body."""
    return [{**record, 'response': {**record['response'], 'body': {'bytes': 80, 'logged': 'derived'}}}
            for record in records]


class ConfigTests(unittest.TestCase):
    class _SavedConnection:
        def __init__(self, payload):
            self.payload = payload

        def execute(self, _sql, params):
            class Result:
                def __init__(self, payload, requested):
                    self.payload = payload
                    self.requested = requested

                def fetchone(self):
                    return {'payload': self.payload} if self.requested == 'ownership:v1' else None

            return Result(self.payload, params[1])

    def test_owners_and_logins_are_kept_and_read_by_ownership(self):
        config = ownership_settings.validate_config({'owners': {'GET /api/users/{id}': {'owner': '/user/id'}}, **LOGINS})
        self.assertEqual(set(config), {'owners', 'logins'})
        self.assertIsNotNone(Ownership(config).owner_rule('GET', '/api/users/6'))
        self.assertEqual(ownership_settings.validate_config({}), {'owners': {}, 'logins': {}})

    def test_unknown_sections_and_broken_rules_are_rejected(self):
        for config in ({'owners': {}, 'extra': {}}, {'owners': []}, {'owners': {'GET /a': {'items': '/data'}}},
                       {'logins': {'POST /login': {'user': '/id'}}}, ['owners']):
            with self.assertRaises(ownership_settings.OwnershipError, msg=repr(config)) as caught:
                ownership_settings.validate_config(config)
            self.assertEqual(caught.exception.status, 400)

    def test_rules_the_first_stage_cannot_apply_are_rejected(self):
        """#292 review: these passed Ownership() but failed (AttributeError) or found nothing when applied."""
        broken = {
            'numeric items': {'owners': {'GET /a': {'owner': '/id', 'items': 3}}},
            'owner without slash': {'owners': {'GET /a': {'owner': 'user/id'}}},
            'empty owner': {'owners': {'GET /a': {'owner': ''}}},
            'public as text': {'owners': {'GET /a': {'owner': '/id', 'visibility': '/v', 'public': 'PUBLIC'}}},
            'visibility alone': {'owners': {'GET /a': {'owner': '/id', 'visibility': '/v'}}},
            'misspelled key': {'owners': {'GET /a': {'owner': '/id', 'item': '/data'}}},
            'token without slash': {'logins': {'POST /login': {'token': 'token', 'user': '/id'}}},
            'user without slash': {'logins': {'POST /login': {'token': '/token', 'user': 'id'}}},
            'cookie with =': {'logins': {'POST /login': {'cookie': 'a=b', 'user': '/id'}}},
        }
        for name, config in broken.items():
            with self.assertRaises(ownership_settings.OwnershipError, msg=name) as caught:
                ownership_settings.validate_config(config)
            self.assertEqual(caught.exception.status, 400)
            self.assertIn('GET /a' if 'owners' in config else 'POST /login', caught.exception.message)

    def test_pr282_rules_are_accepted_and_selves_is_kept(self):
        """Reviewed owner, self and read-access rules survive a save."""
        folder = os.path.join(os.path.dirname(__file__), '..', '..', 'examples')
        with open(os.path.join(folder, 'ownership-issue214.json'), encoding='utf-8') as handle:
            config = json.load(handle)
        normalized = ownership_settings.validate_config(config)
        self.assertEqual((normalized['owners'], normalized['selves'], normalized['logins']),
                         (config['owners'], config['selves'], {}))
        self.assertEqual(len(Ownership(normalized).selves), 2)
        self.assertNotIn('selves', ownership_settings.validate_config({'owners': {}}))  # never added
        access = {'owners': {'GET /a': {'owner': '/id', 'read_access': 'authenticated'}}, 'logins': {}}
        self.assertEqual(ownership_settings.validate_config(access), access)
        broken = {
            'owner_only as text': {'owners': {'GET /a': {'query': 'username', 'owner_only': 'yes'}}},
            'unknown read access': {'owners': {'GET /a': {'owner': '/id', 'read_access': 'public'}}},
            'two policies': {'owners': {'GET /a': {'owner': '/id', 'owner_only': False,
                                                    'read_access': 'authenticated'}}},
            'query with =': {'owners': {'GET /a': {'query': 'username=bob'}}},
            'query with items': {'owners': {'GET /a': {'query': 'username', 'items': '/data'}}},
            'owner and query': {'owners': {'GET /a': {'owner': '/id', 'query': 'username'}}},
            'self user without slash': {'selves': {'GET /me': {'user': 'id'}}},
            'self unknown key': {'selves': {'GET /me': {'user': '/id', 'token': '/token'}}},
            'selves as list': {'selves': []},
        }
        for name, config in broken.items():
            with self.assertRaises(ownership_settings.OwnershipError, msg=name) as caught:
                ownership_settings.validate_config(config)
            self.assertEqual(caught.exception.status, 400)

    def test_query_absent_self_rule_survives_dashboard_validation(self):
        config = {'owners': {}, 'logins': {},
                  'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': True}}}
        self.assertEqual(ownership_settings.validate_config(config), config)
        with self.assertRaises(ownership_settings.OwnershipError):
            ownership_settings.validate_config({
                'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': 'yes'}}})

    def test_active_resolves_the_exact_saved_provenance_and_rejects_drift(self):
        context = {'environment': 'observed', 'source_name': 'fixture'}
        config = {'selves': {'GET /api/cart': {'user': '/user_id', 'query_absent': True}}}
        ownership = Ownership(config)
        payload = {'environment': 'observed', 'source_name': 'fixture', 'config': config}
        active = ownership_settings.Active(context, None)
        expected = {'source': 'saved', 'version': 'ownership:v1', 'revision': ownership.revision}
        resolved, info = active.resolve_provenance(self._SavedConnection(payload), expected)
        self.assertEqual((resolved.to_dict(), info), (config, expected))

        changed_environment = {**payload, 'environment': 'test'}
        with self.assertRaises(ValueError):
            active.resolve_provenance(self._SavedConnection(changed_environment), expected)
        with self.assertRaises(ValueError):
            active.resolve_provenance(self._SavedConnection(payload), {**expected, 'revision': '0' * 64})

    def test_snapshot_rejects_tampered_config_or_empty_provenance(self):
        from ap_eye.ops import stage2_jobs
        config = {'selves': {'GET /me': {'user': '/id'}}}
        ownership = Ownership(config)
        with self.assertRaises(ValueError):
            stage2_jobs._snapshot_ownership({
                'provenance': {'source': 'saved', 'version': 'v1', 'revision': '0' * 64},
                'config': config,
            })
        with self.assertRaises(ValueError):
            stage2_jobs._snapshot_ownership({
                'provenance': {'source': 'none', 'revision': ownership.revision},
                'config': None,
            })

    def test_fixed_routes_come_first(self):
        """#292 review: the first matching rule wins, so /api/users/profile must come before /api/users/{id}."""
        config = {'owners': {'GET /api/users/{id}': {'owner': '/recordOwner'},
                             'GET /api/users/profile': {'owner': '/profileOwner'}}}
        normalized = ownership_settings.validate_config(config)
        self.assertEqual(list(normalized['owners']), ['GET /api/users/profile', 'GET /api/users/{id}'])
        self.assertEqual(Ownership(normalized).owner_rule('GET', '/api/users/profile').owner, '/profileOwner')
        self.assertEqual(Ownership(normalized).owner_rule('GET', '/api/users/7').owner, '/recordOwner')

    def test_shipped_examples_pass(self):
        folder = os.path.join(os.path.dirname(__file__), '..', '..', 'examples')
        for name in ('ownership-vulnshop.json', 'ownership-memos.json'):
            with open(os.path.join(folder, name), encoding='utf-8') as handle:
                config = json.load(handle)
            self.assertEqual(ownership_settings.validate_config(config), config)


class SuggestionTests(unittest.TestCase):
    def test_log_js_log_ranks_the_owner_field_and_keeps_no_values(self):
        events = [to_event(record) for record in vulnshop() + memos()]
        result = ownership_settings.suggestions(events, config=LOGINS)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['log'], {'events': len(events), 'with_body': len(events)})
        apis = {api['api_id']: api for api in result['apis']}
        self.assertEqual(apis['GET /api/users/{id}']['candidates'][0]['rule'], {'owner': '/user/id'})
        self.assertEqual(result['draft']['owners'].get('GET /api/memo'), {'owner': '/creatorId', 'items': '/data'})
        self.assertEqual(result['draft']['logins'], LOGINS['logins'])
        dumped = json.dumps(result)
        for raw in RAW:
            self.assertNotIn(raw, dumped)

    def test_draft_keeps_self_rules(self):
        selves = {'GET /api/profile': {'user': '/user/id'}}
        result = ownership_settings.suggestions([to_event(record) for record in vulnshop()],
                                                config={**LOGINS, 'selves': selves})
        self.assertEqual(result['draft']['selves'], selves)
        self.assertNotIn('selves', ownership_settings.suggestions([to_event(r) for r in vulnshop()], config=LOGINS)['draft'])

    def test_without_login_rules_nothing_is_confident(self):
        """#265: without the login match a per-user number can outscore the owner ID, so all go to review.
        The log has no login either, so none can be inferred (#309)."""
        result = ownership_settings.suggestions([to_event(record) for record in vulnshop(logins=False) + memos()],
                                                config=None)
        self.assertEqual(result['draft']['owners'], {})
        self.assertTrue(result['review'])
        self.assertEqual(result['logins'], {'source': 'none', 'suggested': []})

    def test_without_login_rules_the_log_logins_are_inferred_and_shown(self):
        """#309: the login the log shows is used, returned for a person to check, and carried by the draft."""
        result = ownership_settings.suggestions([to_event(record) for record in vulnshop() + memos()], config=None)
        self.assertEqual(result['logins']['source'], 'inferred')
        self.assertEqual(result['logins']['suggested'][0]['rule'], LOGINS['logins']['POST /api/auth/login'])
        self.assertEqual(result['draft']['logins'], LOGINS['logins'])
        self.assertEqual(result['draft']['owners'].get('GET /api/users/{id}'), {'owner': '/user/id'})
        for raw in RAW:
            self.assertNotIn(raw, json.dumps(result))

    def test_the_log_is_searched_for_logins_once(self):
        """#326 review: inferred_logins() takes the list suggestions() already has instead of reading the log again."""
        events = [to_event(record) for record in vulnshop() + memos()]
        with patch.object(ownership_settings, 'suggest_logins', wraps=ownership_settings.suggest_logins) as found, \
                patch('ap_eye.screening.owner_suggest.suggest_logins', side_effect=AssertionError('read again')):
            result = ownership_settings.suggestions(events, config=None)
        self.assertEqual(found.call_count, 1)
        self.assertEqual(result['draft']['logins'], LOGINS['logins'])

    def test_given_login_rules_are_kept(self):
        result = ownership_settings.suggestions([to_event(record) for record in vulnshop()], config=LOGINS)
        self.assertEqual(result['logins']['source'], 'given')
        self.assertEqual(result['draft']['logins'], LOGINS['logins'])

    def test_evidence_gateway_log_says_there_is_no_body(self):
        events = [to_event(record) for record in evidence_only(vulnshop())]
        result = ownership_settings.suggestions(events, config=LOGINS)
        self.assertEqual((result['status'], result['apis'], result['draft']), ('no_body', [], None))
        self.assertEqual(result['log']['with_body'], 0)


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class OwnershipApiTests(unittest.TestCase):
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def setUp(self):
        test_ops.OpsServerTests.setUp(self)
        self.admin = self.login('root')

    def audit(self):
        with connect(DSN) as conn:
            return [(row['username'], row['action'], row['result']) for row in reversed(auth.list_audit(conn))]

    def test_admin_only(self):
        for name in ('ana', 'view'):
            client = self.login(name)
            self.assertEqual(client.get(BASE).status_code, 403)
            self.assertEqual(client.post(f'{BASE}/suggest', json={'text': log_text(vulnshop())}).status_code, 403)
            self.assertEqual(client.post(BASE, json={'config': {}, 'revision': None}).status_code, 403)

    def test_uploaded_log_is_ranked_and_not_stored(self):
        response = self.admin.post(f'{BASE}/suggest', json={'text': log_text(vulnshop() + memos()), 'config': LOGINS})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual((body['status'], body['source']['kind']), ('ok', 'upload'))
        self.assertIn('GET /api/users/{id}', body['draft']['owners'])
        for raw in RAW:
            self.assertNotIn(raw, response.text)
        with connect(DSN) as conn:  # the uploaded log is read in memory only
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records").fetchone()['n'], 0)

    def test_evidence_log_and_missing_server_log_explain_themselves(self):
        body = self.admin.post(f'{BASE}/suggest', json={'text': log_text(evidence_only(vulnshop()))}).json()
        self.assertEqual(body['status'], 'no_body')
        self.assertFalse(self.admin.get(BASE).json()['server_log'])
        missing = self.admin.post(f'{BASE}/suggest', json={})
        self.assertEqual(missing.status_code, 409)
        self.assertIn('AP_EYE_GATEWAY_LOG', missing.json()['error'])

    def test_server_log_is_used_when_configured(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'access.log')
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(log_text(vulnshop() + memos()))
            with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': path}):
                self.app = create_app(DSN)
                admin = self.login('root')
                self.assertTrue(admin.get(BASE).json()['server_log'])
                body = admin.post(f'{BASE}/suggest', json={'config': LOGINS}).json()
        self.assertEqual((body['status'], body['source']['kind']), ('ok', 'server'))
        self.assertEqual(body['apis'][0]['api_id'], 'GET /api/memo')

    def test_save_keeps_versions_rejects_stale_writers_and_does_not_apply(self):
        self.assertIsNone(self.admin.get(BASE).json()['saved'])
        config = {'owners': {'GET /api/users/{id}': {'owner': '/user/id'}}, **LOGINS}
        first = self.admin.post(BASE, json={'config': config, 'revision': None})
        self.assertEqual(first.status_code, 200)
        self.assertFalse(first.json()['applied'])
        saved = first.json()['saved']
        self.assertEqual(saved['config'], config)
        self.assertEqual(self.admin.get(BASE).json()['saved']['id'], saved['id'])
        # Someone who loaded the page before the first save is turned away instead of overwriting it.
        stale = self.admin.post(BASE, json={'config': {}, 'revision': None})
        self.assertEqual(stale.status_code, 409)
        second = self.admin.post(BASE, json={'config': {'owners': {}, 'logins': {}}, 'revision': saved['id']})
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(second.json()['saved']['id'], saved['id'])
        self.assertEqual(self.audit().count(('root', 'ownership.save', 'ok')), 2)
        self.assertIsNone(self.app.state.ownership)  # saving never changes what the first stage uses (#288)

    def test_saved_self_and_query_rules_round_trip(self):
        """#282 rules saved from the dashboard come back unchanged (they were refused before)."""
        config = {'owners': {'GET /api/getNote': {'query': 'username', 'owner_only': True}},
                  'logins': {}, 'selves': {'GET /api/profile': {'user': '/user/username'}}}
        response = self.admin.post(BASE, json={'config': config, 'revision': None})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.admin.get(BASE).json()['saved']['config'], config)
        self.assertEqual(self.admin.post(f'{BASE}/check', json={'config': config}).json()['config'], config)

    def test_applied_self_lookup_supplies_identity_to_query_comparison(self):
        config = {'owners': {'GET /api/getNote': {'query': 'username'}}, 'logins': {},
                  'selves': {'GET /api/profile': {'user': '/user/username'}}}
        request = {'headers': {'authorization': 'hmac:synthetic-requester'}}

        def request_row(second, path, content, query=None):
            return {'time': f'2026-11-25T21:13:{second:02d}Z', 'method': 'GET', 'path': path,
                    'query': query, 'status': 200, 'request': request,
                    'response': {'body': {'logged': 'full', 'content': content}}}

        logs = [
            request_row(20, '/api/getNote', {'note': 'sample'}, 'username=synthetic-owner'),
            request_row(21, '/api/profile', {'user': {'username': 'synthetic-owner'}}),
            request_row(22, '/api/getNote', {'note': 'sample'}, 'username=synthetic-owner'),
            request_row(23, '/api/getNote', {'note': 'sample'}, 'username=synthetic-other'),
        ]
        saved = self.admin.post(BASE, json={'config': config, 'revision': None})
        self.assertEqual(saved.status_code, 200, saved.text)
        activated = self.admin.post(f'{BASE}/switch', json={'enabled': True})
        self.assertTrue(activated.json()['applied'])
        imported = self.admin.post('/api/inputs/gateway', json={
            'text': log_text(logs), 'source_name': 'synthetic self lookup', 'confirmed_real': True})
        self.assertEqual(imported.status_code, 200, imported.text)
        with connect(DSN) as conn:
            batch = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (imported.json()['id'],)).fetchone()['payload']
        notes = [event for event in batch['events'] if event['api_id'] == 'GET /api/getNote']
        self.assertEqual([event['owner_is_other'] for event in notes], [-1, 0, 1])
        self.assertEqual(batch['ownership']['version'], saved.json()['saved']['id'])

    def test_rule_order_and_matches_survive_save_reload_and_download(self):
        """#292 review: JSONB reorders keys; a saved and reloaded configuration must match like the one sent."""
        owners = {'GET /api/users/{id}': {'owner': '/recordOwner'}, 'GET /api/users/profile': {'owner': '/profileOwner'},
                  # same number of fixed parts, both match /a/b/c: the order the person gave decides and is kept
                  'GET /a/{x}/c': {'owner': '/x'}, 'GET /a/b/{y}': {'owner': '/y'}}
        sent = {'owners': owners, 'logins': {}}
        expected = list(ownership_settings.validate_config(sent)['owners'])
        self.assertEqual(expected[:1], ['GET /api/users/profile'])
        self.assertEqual(self.admin.post(BASE, json={'config': sent, 'revision': None}).status_code, 200)
        reloaded = self.admin.get(BASE).json()['saved']['config']
        downloaded = self.admin.post(f'{BASE}/check', json={'config': reloaded}).json()['config']
        for config in (reloaded, downloaded):
            self.assertEqual(list(config['owners']), expected)
            rules = Ownership(config)
            self.assertEqual((rules.owner_rule('GET', '/api/users/profile').owner, rules.owner_rule('GET', '/a/b/c').owner),
                             ('/profileOwner', '/x'))

    def test_saved_login_rules_feed_the_next_suggestion(self):
        self.admin.post(BASE, json={'config': LOGINS, 'revision': None})
        body = self.admin.post(f'{BASE}/suggest', json={'text': log_text(vulnshop() + memos())}).json()
        self.assertIn('GET /api/users/{id}', body['draft']['owners'])  # login match from the saved logins

    def test_invalid_config_is_rejected(self):
        response = self.admin.post(BASE, json={'config': {'owners': {'GET /a': {'items': '/x'}}}, 'revision': None})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.admin.post(f'{BASE}/suggest', json={'text': 'x', 'config': {'bad': {}}}).status_code, 400)

    def test_download_check_uses_the_save_rules(self):
        """#292 review: the downloaded file goes to AP_EYE_OWNERSHIP, so it is checked like a save."""
        config = {'owners': {'GET /api/users/{id}': {'owner': '/user/id'}}, **LOGINS}
        checked = self.admin.post(f'{BASE}/check', json={'config': config})
        self.assertEqual((checked.status_code, checked.json()['config']), (200, config))
        broken = self.admin.post(f'{BASE}/check', json={'config': {'owners': {'GET /a': {'owner': '/id', 'items': 3}}}})
        self.assertEqual(broken.status_code, 400)
        self.assertIn('items', broken.json()['error'])
        self.assertEqual(self.login('ana').post(f'{BASE}/check', json={'config': config}).status_code, 403)
        with connect(DSN) as conn:  # checking stores nothing
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM ops_records").fetchone()['n'], 0)

    def test_built_in_test_api_log_is_not_a_server_log(self):
        """#292 review: the traffic import skips compose's built-in test-api log; suggestions did not."""
        from ap_eye.ops import operations
        demo = os.path.join(os.path.dirname(operations.__file__), '..', '..', '.runtime', 'gateway', 'access.log')
        with patch.dict(os.environ, {'AP_EYE_GATEWAY_LOG': demo}):
            self.app = create_app(DSN)
            admin = self.login('root')
            self.assertFalse(admin.get(BASE).json()['server_log'])
            self.assertEqual(admin.post(f'{BASE}/suggest', json={}).status_code, 409)


if __name__ == '__main__':
    unittest.main()
