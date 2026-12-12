"""#288: the ownership switch, applying a saved version without a restart, the gateway share file and the
post-apply check.

The unit part needs no database. The API and auto-ingest parts run against the separate *_test PostgreSQL
database. All logs are synthetic (VulnShop shapes from test_owner_suggest), so nothing here measures detection.
"""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ap_eye.inventory.store import connect
from ap_eye.ops import auth, ownership_settings
from ap_eye.ops.server import create_app
from ap_eye.tests import test_ops
from ap_eye.tests.test_gateway_request_metadata import EVIDENCE, NODE, case, pseud, run_module
from ap_eye.tests.test_inventory_store import DSN, database_up
from ap_eye.tests.test_owner_suggest import LOGINS, USERS, line, profile, vulnshop

BASE = '/api/analyzers/ownership'
API = 'GET /api/users/{id}'
RIGHT = {'owners': {API: {'owner': '/user/id'}}, **LOGINS}
# Wrong picks the post-apply check has to catch (decision 4).
OBJECT_LIKE = {'owners': {API: {'owner': '/user/email'}}, **LOGINS}      # differs for everyone: all "someone else's"
SHARED = {'owners': {API: {'owner': '/user/workspaceId'}}, **LOGINS}      # same for everyone
NOWHERE = {'owners': {API: {'owner': '/user/ownerId'}}, **LOGINS}         # no such field
UPLOAD = {'source_name': 'ownership-apply-fixture', 'confirmed_real': True}
T0 = datetime(2026, 12, 7, tzinfo=timezone.utc)


def log_text(records) -> str:
    return ''.join(json.dumps(record) + '\n' for record in records)


REVISION = 'f' * 64  # the revision of the rules in use; stored events carry its first characters


def row(actor, owners, *, status='ok', other=-1, t=0, api_id=API, revision=REVISION):
    return {'timestamp': (T0 + timedelta(seconds=t)).isoformat(), 'api_id': api_id, 'actor': actor,
            'owners': owners, 'owner_status': status, 'owner_is_other': other,
            'owner_config': ownership_settings.config_mark(revision)}


def check(rows):
    return ownership_settings.check(rows, REVISION)


def shared(path: Path) -> dict:
    """The configuration in the gateway's shared file, without the revision it marks its lines with (#317 review)."""
    config = json.loads(path.read_text(encoding='utf-8'))
    revision = config.pop('revision')
    assert revision == ownership_settings.Ownership(config).revision, revision
    return config


def gateway_lines(records=None, *, share: Path | None = None, env: dict | None = None, start: int = 0) -> str:
    """The integrated service's gateway (the real evidence.js) logging `records` (vulnshop() by default).

    It reads `share` like AP_EYE_OWNERSHIP_FILE and falls back to `env` like AP_EYE_OWNERSHIP. Bodies are dropped
    and owners/logins derived on the spot, as in production; the lines are a second apart from T0 + `start`.
    """
    cases = []
    for record in records or vulnshop():
        token = record['request']['headers'].get('authorization')
        body = record['response']['body'].get('content')
        if isinstance(body, dict) and 'token' in body:
            body = {**body, 'token': body['token'].removeprefix('hmac:')}  # the raw token the server issued
        cases.append(case(method=record['method'], uri=record['path'], body=body,
                          headers=[('Authorization', 'Bearer ' + token.removeprefix('hmac:'))] if token else []))
    with patch.dict(os.environ, {'AP_EYE_OWNERSHIP_FILE': str(share or Path(tempfile.gettempdir()) / 'no-such-share')}):
        lines = run_module(EVIDENCE, cases, ownership=env)
    out = []
    for index, text in enumerate(lines):
        record = json.loads(text)
        record['time'] = (T0 + timedelta(seconds=start + index)).isoformat()
        out.append(json.dumps(record) + '\n')
    return ''.join(out)


def marks(text: str) -> set:
    return {json.loads(item)['evidence'].get('config') for item in text.splitlines()}


class EvidenceMarkTests(unittest.TestCase):
    """#317 review: the collector keeps the gateway's config mark only when it is well formed."""

    def evidence(self, **extra):
        from ap_eye.collector.gateway import EVIDENCE_SCHEMA, _evidence
        return _evidence({'schema': EVIDENCE_SCHEMA, 'request': {'query_params': 0}, 'response': {'objects': 1},
                          'owners': {'status': 'ok', 'ids': ['hmac:0123456789abcdef']}, 'login': None, **extra})

    def test_a_mark_passes_and_a_malformed_one_makes_the_evidence_unknown(self):
        self.assertNotIn('config', self.evidence())
        self.assertNotIn('config', self.evidence(config=None))
        self.assertEqual(self.evidence(config='0123456789ab')['config'], '0123456789ab')
        for bad in ('0123456789AB', '0123456789abc', 'hmac:01234567', 12, ['0123456789ab']):
            self.assertIsNone(self.evidence(config=bad), bad)


def padded(size: int, *, base=RIGHT, text='x') -> dict:
    """A valid configuration whose shared file is exactly `size` UTF-8 bytes (#317 review)."""
    def build(count):
        return {**base, 'owners': {**base['owners'], 'GET /api/pad/' + text * count: {'owner': '/user/id'}}}
    unit = len(text.encode('utf-8'))
    count, rest = divmod(size - ownership_settings.share_size(build(0)), unit)
    assert rest == 0 and count >= 0, (size, rest, count)
    config = build(count)
    assert ownership_settings.share_size(config) == size
    return config


class ShareSizeTests(unittest.TestCase):
    """#317 review: the gateway ignores a shared file over 64 KiB, so such a configuration is never saved."""

    def test_the_limit_is_the_gateway_limit(self):
        source = EVIDENCE.read_text(encoding='utf-8')
        self.assertIn(f'const OWNERSHIP_FILE_LIMIT = {ownership_settings.SHARE_LIMIT};', source)

    def test_up_to_the_limit_passes_and_one_byte_more_is_refused(self):
        limit = ownership_settings.SHARE_LIMIT
        at = ownership_settings.validate_config(padded(limit))
        self.assertIs(ownership_settings.check_size(at), at)
        with self.assertRaises(ownership_settings.OwnershipError) as refused:
            ownership_settings.check_size(ownership_settings.validate_config(padded(limit + 1)))
        self.assertEqual(refused.exception.status, 400)
        self.assertIn(f'{limit + 1:,}바이트', refused.exception.message)

    def test_counted_in_bytes_not_characters(self):
        """Korean is 3 UTF-8 bytes but 1 UTF-16 unit: counting bytes is never laxer than the gateway's text.length."""
        config = padded(ownership_settings.SHARE_LIMIT + 3, text='가')
        self.assertLess(len(ownership_settings.share_text(config)), ownership_settings.SHARE_LIMIT)
        with self.assertRaises(ownership_settings.OwnershipError):
            ownership_settings.check_size(config)


class CheckTests(unittest.TestCase):
    """Decision 4: each warning from rows shaped like the stored events, and the minimum traffic."""

    def test_a_right_field_has_no_warning(self):
        rows = [row(actor, [actor], other=0, t=i) for i in range(4) for actor in ('a', 'b', 'c')]
        [result] = check(rows)
        self.assertEqual((result['success'], result['mine'], result['other'], result['requesters']), (12, 12, 0, 3))
        self.assertTrue(result['enough'])
        self.assertEqual(result['warnings'], [])

    def test_mostly_someone_elses_is_an_object_id_warning(self):
        rows = [row(actor, [f'{actor}{i}'], other=1, t=i) for i in range(4) for actor in ('a', 'b', 'c')]
        self.assertEqual(check(rows)[0]['warnings'], ['mostly_other'])

    def test_one_owner_for_every_requester_is_a_shared_value_warning(self):
        rows = [row(actor, ['workspace'], t=i) for i in range(4) for actor in ('a', 'b', 'c')]  # not linked: -1
        self.assertEqual(check(rows)[0]['warnings'], ['same_owner'])

    def test_mostly_no_owner_value_is_a_location_warning(self):
        rows = [row(actor, [], status='no_owner', t=i) for i in range(4) for actor in ('a', 'b', 'c')]
        result = check(rows)[0]
        self.assertEqual(result['warnings'], ['no_owner'])
        self.assertEqual((result['no_owner'], result['unknown']), (12, 12))

    def test_too_little_traffic_or_one_requester_warns_nothing(self):
        few = [row(actor, [f'{actor}{i}'], other=1, t=i) for i in range(3) for actor in ('a', 'b', 'c')]  # 9 reads
        one = [row('a', [f'x{i}'], other=1, t=i) for i in range(20)]
        self.assertEqual([r['warnings'] for r in check(few)], [[]])
        self.assertFalse(check(few)[0]['enough'])
        self.assertEqual(check(one)[0]['warnings'], [])

    def test_only_reads_made_with_the_rules_in_use_with_a_rule_and_2xx_count(self):
        rows = [row('a', ['x'], other=1, revision='e' * 64),                       # other rules
                {key: value for key, value in row('a', ['x'], other=1).items() if key != 'owner_config'},  # before #288
                row('a', [], status='not_configured', api_id='GET /other'),        # no rule
                row('a', [], status='no_success'),                                 # 403
                row('a', ['a'], other=0)]
        [result] = check(rows)
        self.assertEqual((result['reads'], result['success'], result['mine'], result['other']), (2, 1, 1, 0))
        self.assertEqual(ownership_settings.check(rows, None), [])

    def test_rereading_with_other_rules_is_not_lost_evidence(self):
        """#288: the rules can change between two reads of the same log; owner keys must not look like a lost request."""
        from ap_eye.ops.live_analysis import retained_input_start
        first = [row('a', ['x'], other=1, t=i) for i in range(3)]
        again = [row('a', [], status='not_configured', t=i, revision='e' * 64) for i in range(3)]
        start = (T0 - timedelta(seconds=60)).isoformat()
        self.assertEqual(retained_input_start(start, again, {'events': first}),
                         retained_input_start(start, first, {'events': first}))

    def test_provenance_has_no_nulls(self):
        self.assertEqual(ownership_settings.provenance(ownership_settings.NONE), {'source': 'none'})


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class SwitchApiTests(unittest.TestCase):
    client = test_ops.OpsServerTests.client
    login = test_ops.OpsServerTests.login

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.share = Path(self.folder.name) / 'active.json'
        self.env = patch.dict(os.environ, {'AP_EYE_OWNERSHIP': '', 'AP_EYE_OWNERSHIP_SHARE': str(self.share)})
        self.env.start()
        self.addCleanup(self.env.stop)
        test_ops.OpsServerTests.setUp(self)
        self.admin = self.login('root')

    def restart(self, **environ):
        with patch.dict(os.environ, environ):
            self.app = create_app(DSN)
        self.admin = self.login('root')

    def save(self, config, revision=None):
        response = self.admin.post(BASE, json={'config': config, 'revision': revision})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def turn(self, enabled):
        response = self.admin.post(f'{BASE}/switch', json={'enabled': enabled})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def upload(self, records=None, *, text=None):
        text = log_text(records or vulnshop()) if text is None else text
        response = self.admin.post('/api/inputs/gateway', json={'text': text, **UPLOAD})
        self.assertEqual(response.status_code, 200, response.text)
        with connect(DSN) as conn:
            batch = conn.execute("SELECT payload FROM ops_records WHERE id=%s", (response.json()['id'],)).fetchone()['payload']
        return {**batch, 'id': response.json()['id']}

    def flags(self, batch):
        return [event.get('owner_is_other') for event in batch['events'] if event['api_id'] == API]

    def actions(self):
        with connect(DSN) as conn:
            return [row['action'] for row in reversed(auth.list_audit(conn)) if row['action'].startswith('ownership.')]

    def test_admin_only(self):
        for name in ('ana', 'view'):
            self.assertEqual(self.login(name).post(f'{BASE}/switch', json={'enabled': True}).status_code, 403)
        self.assertEqual(self.admin.post(f'{BASE}/switch', json={'enabled': 'yes'}).status_code, 422)

    def test_off_by_default_and_saving_alone_changes_nothing(self):
        view = self.admin.get(BASE).json()
        self.assertEqual((view['switch']['enabled'], view['active']['source'], view['applied']), (False, 'none', False))
        saved = self.save(RIGHT)
        self.assertEqual((saved['applied'], saved['active']['source']), (False, 'none'))
        batch = self.upload()
        self.assertEqual(self.flags(batch), [None] * 13)  # no owner keys: nothing applied
        self.assertEqual(batch['ownership'], {'source': 'none'})
        self.assertFalse(self.share.exists())

    def test_switch_on_applies_the_saved_version_to_the_next_import_and_off_reverts(self):
        saved = self.save(RIGHT)['saved']
        before = self.upload()
        view = self.turn(True)
        self.assertEqual((view['switch']['enabled'], view['active']['source'], view['active']['version'], view['applied']),
                         (True, 'saved', saved['id'], True))
        after = self.upload()
        self.assertEqual(self.flags(before), [None] * 13)  # stored events are not recomputed (decision 2)
        self.assertEqual(self.flags(after), [0] * 12 + [1])  # alice's read of bob's profile
        self.assertEqual(after['ownership']['source'], 'saved')
        self.assertEqual(after['ownership']['version'], saved['id'])
        with connect(DSN) as conn:
            analyses = [row['payload'] for row in conn.execute(
                "SELECT payload FROM ops_records WHERE kind='analysis' AND payload->>'batch_id'=%s", (after['id'],))]
        self.assertTrue(analyses)
        self.assertTrue(all(payload['ownership']['version'] == saved['id'] for payload in analyses))
        view = self.turn(False)
        self.assertEqual((view['switch']['enabled'], view['active']['source'], view['applied']), (False, 'none', False))
        self.assertEqual(self.flags(self.upload()), [None] * 13)
        self.assertEqual(self.actions(), ['ownership.save', 'ownership.enable', 'ownership.disable'])

    def test_saving_while_on_applies_the_new_version(self):
        first = self.save(RIGHT)['saved']
        self.turn(True)
        second = self.save(OBJECT_LIKE, first['id'])
        self.assertTrue(second['applied'])
        self.assertEqual(second['active']['version'], second['saved']['id'])
        self.assertEqual(self.flags(self.upload()), [1] * 13)

    def test_environment_file_keeps_working_when_off_or_nothing_is_saved(self):
        """Regression: AP_EYE_OWNERSHIP alone behaves as before #288, also with the switch on and nothing saved."""
        path = Path(self.folder.name) / 'ownership.json'
        path.write_text(json.dumps(RIGHT), encoding='utf-8')
        self.restart(AP_EYE_OWNERSHIP=str(path))
        self.assertEqual(self.admin.get(BASE).json()['active']['source'], 'env')
        self.assertEqual(self.flags(self.upload()), [0] * 12 + [1])
        view = self.turn(True)  # nothing saved yet
        self.assertEqual(view['active']['source'], 'env')
        self.assertEqual(self.flags(self.upload()), [0] * 12 + [1])
        self.save(OBJECT_LIKE)  # switch on: the saved version wins
        self.assertEqual(self.flags(self.upload()), [1] * 13)
        self.turn(False)  # back to the file
        batch = self.upload()
        self.assertEqual(self.flags(batch), [0] * 12 + [1])
        self.assertEqual(batch['ownership']['source'], 'env')

    def test_gateway_share_holds_the_saved_version_only_while_it_is_in_use(self):
        saved = self.save(RIGHT)['saved']
        self.assertFalse(self.share.exists())
        view = self.turn(True)
        self.assertEqual(view['gateway'], {'shared': True, 'error': None})
        self.assertEqual(shared(self.share), saved['config'])
        self.save(SHARED, saved['id'])
        self.assertEqual(shared(self.share)['owners'][API]['owner'], '/user/workspaceId')
        self.turn(False)
        self.assertFalse(self.share.exists())  # the gateway falls back to its own AP_EYE_OWNERSHIP
        self.assertEqual([name for name in os.listdir(self.folder.name) if name.startswith('.ownership-')], [])

    def test_a_restart_hands_the_gateway_the_version_in_use(self):
        """The share may be gone (new volume) while the switch stayed on: the server writes it at startup."""
        from fastapi.testclient import TestClient
        saved = self.save(RIGHT)['saved']
        self.turn(True)
        self.share.unlink()
        self.restart()
        with TestClient(self.app):  # runs the startup (lifespan)
            self.assertEqual(shared(self.share), saved['config'])

    def test_a_share_that_cannot_be_written_is_reported(self):
        self.restart(AP_EYE_OWNERSHIP_SHARE=str(Path(self.folder.name) / 'missing' / 'active.json'))
        self.save(RIGHT)
        view = self.turn(True)
        self.assertEqual(view['gateway']['error'], '게이트웨이 공유 파일을 쓰지 못했습니다')
        self.assertEqual(view['active']['source'], 'saved')  # the server itself still applies it

    def test_a_configuration_the_gateway_cannot_read_is_not_saved(self):
        """#317 review: 130,135 bytes were saved and shown as applied while the gateway read nothing."""
        saved = self.save(RIGHT)['saved']
        self.turn(True)
        big = padded(130_135)
        for path, body in ((BASE, {'config': big, 'revision': saved['id']}), (f'{BASE}/check', {'config': big})):
            response = self.admin.post(path, json=body)
            self.assertEqual(response.status_code, 400, response.text)
            self.assertIn('130,135바이트', response.json()['error'])
        view = self.admin.get(BASE).json()
        self.assertEqual((view['saved']['id'], view['applied']), (saved['id'], True))  # the old version stays in use
        self.assertEqual(shared(self.share), saved['config'])
        self.assertEqual(self.save(padded(ownership_settings.SHARE_LIMIT), saved['id'])['gateway']['error'], None)

    def test_an_oversized_version_saved_earlier_is_reported_not_shared(self):
        saved = self.save(RIGHT)['saved']
        with patch.object(ownership_settings, 'SHARE_LIMIT', 10):  # as if saved before the limit existed
            view = self.turn(True)
        self.assertIn('게이트웨이에 넘기지 못했습니다', view['gateway']['error'])
        self.assertFalse(self.share.exists())
        self.assertEqual((view['active']['source'], view['active']['version']), ('saved', saved['id']))

    def by_config(self, batch) -> dict:
        groups: dict = {}
        for event in batch['events']:
            if event['api_id'] == API:
                groups.setdefault(event['owner_config'], []).append((event['owner_status'], event['owner_is_other']))
        return groups

    @unittest.skipUnless(NODE, 'node is required to execute evidence.js')
    def test_gateway_lines_logged_before_a_change_are_not_evidence_for_the_new_rules(self):
        """#317 review: lines the gateway derived with the old version and read after the change keep their own mark."""
        saved = self.save(RIGHT)['saved']
        old = self.turn(True)['active']['revision'][:12]
        before = gateway_lines(share=self.share)  # logged while RIGHT was in use, not read yet
        self.assertEqual(marks(before), {old})
        new = self.save(OBJECT_LIKE, saved['id'])['active']['revision'][:12]
        after = gateway_lines(share=self.share, start=100)
        self.assertEqual(marks(after), {new})
        batch = self.upload(text=before + after)
        # The old lines link no login and claim no owner; the new ones are judged by the rules that made them.
        self.assertEqual(self.by_config(batch), {old: [('other_config', -1)] * 13, new: [('ok', 1)] * 13})
        [check] = self.admin.get(BASE).json()['check']
        self.assertEqual((check['reads'], check['other']), (13, 13))  # only the new lines count
        self.assertEqual(check['warnings'], ['mostly_other'])
        # Read alone, the old lines link nobody: their logins came from the old rules too.
        self.assertEqual(self.flags(self.upload(text=before)), [-1] * 13)

    @unittest.skipUnless(NODE, 'node is required to execute evidence.js')
    def test_the_gateways_own_file_counts_only_while_the_server_uses_the_same_rules(self):
        path = Path(self.folder.name) / 'ownership.json'
        path.write_text(json.dumps(RIGHT), encoding='utf-8')
        self.restart(AP_EYE_OWNERSHIP=str(path))
        own = gateway_lines(env=RIGHT)  # the gateway's AP_EYE_OWNERSHIP: no mark
        self.assertEqual(marks(own), {None})
        self.assertEqual(self.flags(self.upload(text=own)), [0] * 12 + [1])  # as before #288
        saved = self.save(OBJECT_LIKE)['saved']
        self.turn(True)
        other = gateway_lines(share=self.share, env=RIGHT, start=100)
        self.assertEqual(self.by_config(self.upload(text=own))[None], [('other_config', -1)] * 13)  # saved in use
        self.save(RIGHT, saved['id'])  # the same rules as the file
        same = gateway_lines(share=self.share, env=RIGHT, start=200)
        self.turn(False)  # back to the file
        batch = self.upload(text=other + same + own)
        env = ownership_settings.config_mark(ownership_settings.Ownership(RIGHT).revision)
        self.assertEqual(self.by_config(batch), {marks(other).pop(): [('other_config', -1)] * 13,
                                                 env: [('ok', 0)] * 12 + [('ok', 1)] + [('ok', 0)] * 12 + [('ok', 1)]})

    def test_post_apply_check_warns_about_each_wrong_field(self):
        expected = {RIGHT['owners'][API]['owner']: [], OBJECT_LIKE['owners'][API]['owner']: ['mostly_other'],
                    SHARED['owners'][API]['owner']: ['mostly_other', 'same_owner'],
                    NOWHERE['owners'][API]['owner']: ['no_owner']}
        revision = None
        self.turn(True)
        for config in (RIGHT, OBJECT_LIKE, SHARED, NOWHERE):
            revision = self.save(config, revision)['saved']['id']
            self.upload()
            view = self.admin.get(BASE).json()
            [result] = [item for item in view['check'] if item['api_id'] == API]
            self.assertEqual(result['warnings'], expected[config['owners'][API]['owner']], config)
            self.assertEqual(result['success'], 13)
            for raw in ('user5@x.test', 'hmac:alice-token'):
                self.assertNotIn(raw, json.dumps(view['check']))


@unittest.skipUnless(database_up(), 'separate PostgreSQL test database required')
class AutoIngestTests(unittest.TestCase):
    """The worker asks `Active` on every read: no restart, and login links follow the login rules."""
    CONTEXT = {'environment': 'test', 'source_name': 'auto-test'}

    def setUp(self):
        test_ops.OpsServerTests.setUp(self)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'access.log'
        self.path.write_text('', encoding='utf-8')
        self.active = ownership_settings.Active(self.CONTEXT, None)
        self.t = 0

    def append(self, records):
        with self.path.open('a', encoding='utf-8') as out:
            out.write(log_text(records))

    def read(self, records):
        from ap_eye.ops.auto_ingest import ingest_once
        self.append(records)
        ingest_once(DSN, self.path, 'trusted-gateway', test_source='auto-test', ownership=self.active)
        with connect(DSN) as conn:
            batch = conn.execute("SELECT payload FROM ops_records WHERE kind='traffic' ORDER BY at DESC, id DESC LIMIT 1"
                                 ).fetchone()['payload']
        return batch

    def step(self):
        self.t += 1
        return self.t

    def login(self, user):
        return line(self.step(), 'POST', '/api/auth/login', body={'message': 'ok', 'token': USERS[user], 'user': {'id': user}})

    def view(self, user, target):
        return line(self.step(), 'GET', f'/api/users/{target}', token=USERS[user], body=profile(target))

    def save(self, config):
        with connect(DSN) as conn:
            current = ownership_settings.latest(conn, self.CONTEXT)
            ownership_settings.save(conn, self.CONTEXT, 'root', config, current and current['id'], lambda *_: None)

    def turn(self, enabled):
        with connect(DSN) as conn:
            ownership_settings.set_switch(conn, self.CONTEXT, 'root', enabled, lambda *_: None)

    def test_switch_applies_between_reads_and_logins_follow_the_login_rules(self):
        batch = self.read([self.login(5), self.view(5, 6)])
        self.assertNotIn('owner_is_other', batch['events'][-1])
        self.assertEqual(batch['ownership'], {'source': 'none'})
        self.save(RIGHT)
        self.turn(True)
        # The login was read before the rules applied, so alice is not linked yet (decision 2) ...
        batch = self.read([self.view(5, 6)])
        self.assertEqual((batch['events'][-1]['owner_is_other'], batch['ownership']['source']), (-1, 'saved'))
        # ... until she logs in again.
        batch = self.read([self.login(5), self.view(5, 6)])
        self.assertEqual(batch['events'][-1]['owner_is_other'], 1)
        # Other owner rules, same login rules: the link is kept.
        self.save({**RIGHT, 'owners': {API: {'owner': '/user/id'}, 'GET /api/orders/{id}': {'owner': '/order/user'}}})
        self.assertEqual(self.read([self.view(5, 5)])['events'][-1]['owner_is_other'], 0)
        # Other login rules: links made by the old ones are dropped.
        self.save({**RIGHT, 'logins': {'POST /api/auth/login': {'token': '/token', 'user': '/user/uuid'}}})
        self.assertEqual(self.read([self.view(5, 6)])['events'][-1]['owner_is_other'], -1)
        self.turn(False)
        self.assertNotIn('owner_is_other', self.read([self.view(5, 6)])['events'][-1])

    @unittest.skipUnless(NODE, 'node is required to execute evidence.js')
    def test_gateway_lines_waiting_in_the_log_during_a_change_are_not_read_with_the_new_rules(self):
        """#317 review, as it happens in the integrated service: the worker reads lines logged before the change."""
        share = Path(self.folder.name) / 'active.json'
        self.active = ownership_settings.Active(self.CONTEXT, None, share)
        self.save(RIGHT)
        self.turn(True)
        with connect(DSN) as conn:
            self.active.publish(conn)  # the worker hands RIGHT to the gateway (also at startup)
        with self.path.open('a', encoding='utf-8') as out:
            out.write(gateway_lines(share=share))  # logged with RIGHT, not read yet
        self.save(OBJECT_LIKE)
        events = self.read([])['events']  # publishes, then reads (13 reads; logins are anonymous, paths unmapped here)
        self.assertEqual([(event['owner_status'], event['owner_is_other']) for event in events], [('other_config', -1)] * 13)
        with self.path.open('a', encoding='utf-8') as out:
            out.write(gateway_lines(share=share, start=100))  # logged with OBJECT_LIKE
        events = self.read([])['events'][-13:]
        self.assertEqual([event['owner_is_other'] for event in events], [1] * 13)
        mark = json.loads(share.read_text(encoding='utf-8'))['revision'][:12]  # OBJECT_LIKE's
        self.assertEqual({event['owner_config'] for event in events}, {mark})


class ComposeShareTests(unittest.TestCase):
    """The integrated service mounts one volume: ops writes the file, the gateway reads it (read-only)."""

    def test_ops_writes_where_the_gateway_reads(self):
        from ap_eye.tests.test_service_request_evidence import compose_config
        done = compose_config()
        self.assertEqual(done.returncode, 0, (done.stderr or '')[-500:])
        services = json.loads(done.stdout)['services']
        gateway, ops = services['gateway'], services['ops']

        def mount(service, source):
            [found] = [item for item in service['volumes'] if item.get('type') == 'volume' and item['source'] == source]
            return found
        read, write = mount(gateway, 'ownership_share'), mount(ops, 'ownership_share')
        self.assertTrue(read.get('read_only'))
        self.assertFalse(write.get('read_only', False))
        self.assertEqual(Path(gateway['environment']['AP_EYE_OWNERSHIP_FILE']).parent.as_posix(), read['target'])
        self.assertEqual(Path(ops['environment']['AP_EYE_OWNERSHIP_SHARE']).parent.as_posix(), write['target'])
        self.assertEqual(Path(gateway['environment']['AP_EYE_OWNERSHIP_FILE']).name,
                         Path(ops['environment']['AP_EYE_OWNERSHIP_SHARE']).name)
        self.assertIn(gateway['environment']['AP_EYE_OWNERSHIP'][:1], '{')  # the fallback stays the JSON string
        dockerfile = (Path(__file__).resolve().parents[2] / 'Dockerfile.ops').read_text(encoding='utf-8')
        self.assertIn(f"chown 65534:65534 {write['target']}", dockerfile)  # ops (uid 65534) can write a new volume


@unittest.skipUnless(NODE, 'node is required to execute evidence.js')
class GatewayShareTests(unittest.TestCase):
    """evidence.js reads AP_EYE_OWNERSHIP_FILE on every request and falls back to AP_EYE_OWNERSHIP without it."""

    def owners(self, share):
        cases = [case(uri='/api/users/7', body={'user': {'id': 7, 'email': 'a@x.example'}})]
        with patch.dict(os.environ, {'AP_EYE_OWNERSHIP_FILE': str(share)}):
            [text] = run_module(EVIDENCE, cases, ownership=RIGHT)
        return json.loads(text)['evidence']['owners']

    def test_the_share_file_replaces_the_environment_and_its_absence_restores_it(self):
        with tempfile.TemporaryDirectory() as folder:
            share = Path(folder) / 'active.json'
            self.assertEqual(self.owners(share), {'status': 'ok', 'ids': [pseud(7)]})  # no file: environment
            share.write_text(json.dumps(OBJECT_LIKE), encoding='utf-8')
            self.assertEqual(self.owners(share), {'status': 'ok', 'ids': [pseud('a@x.example')]})
            share.write_text(json.dumps({'owners': {}, 'logins': {}}), encoding='utf-8')
            self.assertEqual(self.owners(share)['status'], 'not_configured')  # the saved version has no rule here
            share.write_text('{broken', encoding='utf-8')
            self.assertEqual(self.owners(share)['status'], 'not_configured')  # never guesses from a broken file
            share.unlink()
            self.assertEqual(self.owners(share)['ids'], [pseud(7)])

    def test_lines_made_with_the_shared_file_carry_its_mark(self):
        """#317 review: the collector can tell which rules made a line; the gateway's own file leaves no mark."""
        with tempfile.TemporaryDirectory() as folder:
            share = Path(folder) / 'active.json'
            self.assertEqual(marks(gateway_lines(share=share, env=RIGHT)), {None})
            share.write_text(ownership_settings.share_text(OBJECT_LIKE), encoding='utf-8')
            revision = ownership_settings.Ownership(OBJECT_LIKE).revision
            self.assertEqual(marks(gateway_lines(share=share, env=RIGHT)), {ownership_settings.config_mark(revision)})
            for revision in ('X' * 64, 'f' * 63, 7):  # never trusted when malformed
                share.write_text(json.dumps({**OBJECT_LIKE, 'revision': revision}), encoding='utf-8')
                self.assertEqual(marks(gateway_lines(share=share)), {None})

    def test_the_largest_configuration_a_save_allows_is_read(self):
        """#317 review: whatever the server lets through, the gateway reads; one byte more it would ignore."""
        limit = ownership_settings.SHARE_LIMIT
        with tempfile.TemporaryDirectory() as folder:
            share = Path(folder) / 'active.json'
            share.write_text(ownership_settings.share_text(padded(limit, base=OBJECT_LIKE)), encoding='utf-8')
            self.assertEqual(self.owners(share), {'status': 'ok', 'ids': [pseud('a@x.example')]})
            share.write_text(ownership_settings.share_text(padded(limit + 1, base=OBJECT_LIKE)), encoding='utf-8')
            self.assertEqual(self.owners(share)['status'], 'not_configured')


if __name__ == '__main__':
    unittest.main()
