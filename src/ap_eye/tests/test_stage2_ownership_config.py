"""#332: current ownership rules and gateway provenance, with synthetic events only."""
from copy import deepcopy
import json
import os
import unittest
from unittest.mock import patch

from ap_eye.collector.gateway import EVIDENCE_SCHEMA
from ap_eye.collector.session_summary import summarize_session
from ap_eye.model.stage2 import local_authorization_evidence, prepare_input, session_facts
from ap_eye.ops import mcp_context, ownership_settings, session_context, stage2_jobs
from ap_eye.screening.ownership import Ownership
from ap_eye.tests.test_ops_owner import _FakeStage2Conn, normalize
from ap_eye.tests.test_stage2_connector import Backend, CONFIG as MODEL_CONFIG


CONFIG = {
    'owners': {'GET /api/docs/{id}': {'owner': '/writer', 'owner_only': True}},
    'logins': {'POST /api/signin': {'token': '/ticket', 'user': '/member'}},
    'selves': {'GET /api/me': {'user': '/member'}},
}
TOKEN, USER, OTHER = ('hmac:' + char * 24 for char in '123')
CURRENT = Ownership(CONFIG).revision[:12]
OLD = 'f' * 12
REQUEST_ID = 'a' * 32
POLICY_ENV = 'AP_EYE_OWNERSHIP_EVIDENCE_JSON'


def evidence(mark, *, login=None, self_identity=None, owners=(), query_present=False):
    value = {'schema': EVIDENCE_SCHEMA, 'request': {'query_params': 0, 'query_present': query_present},
             'response': {'objects': 1}, 'owners': {'status': 'ok', 'ids': list(owners)}, 'login': login}
    if self_identity is not None:
        value['self'] = self_identity
    if mark is not None:
        value['config'] = mark
    return value


def events(login_mark=CURRENT, owner_mark=CURRENT):
    return [
        {'time': '2026-12-13T00:00:00Z', 'method': 'POST', 'path': '/api/signin',
         'status': 200, 'actor': None, 'basis': 'login', 'response': {'logged': 'derived'},
         'evidence': evidence(login_mark, login={'token': TOKEN, 'user': USER})},
        {'time': '2026-12-13T00:00:01Z', 'method': 'GET', 'path': '/api/docs/2',
         'status': 200, 'actor': TOKEN, 'basis': 'token', 'anchor': True, 'request_id': REQUEST_ID,
         'response': {'logged': 'derived'}, 'evidence': evidence(owner_mark, owners=[OTHER])},
    ]


def self_events(self_mark=CURRENT, owner_mark=CURRENT, *, query_present=False):
    return [
        {'time': '2026-12-13T00:00:00Z', 'method': 'GET', 'path': '/api/me',
         'status': 200, 'actor': TOKEN, 'basis': 'token', 'response': {'logged': 'derived'},
         'evidence': evidence(self_mark, self_identity={'credential': TOKEN, 'user': USER},
                              query_present=query_present)},
        {'time': '2026-12-13T00:00:01Z', 'method': 'GET', 'path': '/api/docs/2',
         'status': 200, 'actor': TOKEN, 'basis': 'token', 'anchor': True, 'request_id': REQUEST_ID,
         'response': {'logged': 'derived'}, 'evidence': evidence(owner_mark, owners=[OTHER])},
    ]


class SummaryConfigTests(unittest.TestCase):
    def summarize(self, rows, marks=(CURRENT,), config=CONFIG):
        return summarize_session(rows, ownership=config, evidence_config=marks)

    def test_current_gateway_owners_and_identity_match_stage1(self):
        rows = events()
        original = deepcopy(rows)
        summary = self.summarize(rows)
        normalized, _ = normalize(rows, ownership=CONFIG, evidence_config=(CURRENT,))
        resp = summary['events'][-1]['resp']
        self.assertEqual((resp['owner_status'], resp['owner_is_other']), ('ok', 1))
        self.assertEqual(resp['owner_is_other'], normalized[-1]['owner_is_other'])
        self.assertEqual(session_facts(summary)['authorization'], 'denied')
        self.assertNotIn('hmac:', json.dumps(summary))
        self.assertEqual(rows, original)

    def test_current_gateway_self_identity_matches_full_body_in_both_stages(self):
        rows = self_events()
        summary = self.summarize(rows)
        normalized, _ = normalize(rows, ownership=CONFIG, evidence_config=(CURRENT,))
        derived = local_authorization_evidence(summary)
        self.assertEqual(derived, {
            'identity_state': 'confirmed', 'object_relation': 'other',
            'authorization_expected': 'denied', 'access_result': 'returned',
        })
        self.assertEqual(normalized[-1]['owner_is_other'], 1)

        full = self_events()
        for row in full:
            row.pop('evidence')
        full[0]['response'] = {'logged': 'full', 'content': {'member': 'caller'}}
        full[1]['response'] = {'logged': 'full', 'content': {'writer': 'another-user'}}
        full_summary = self.summarize(full, marks=())
        full_normalized, _ = normalize(full, ownership=CONFIG, evidence_config=())
        self.assertEqual(local_authorization_evidence(full_summary), derived)
        self.assertEqual(full_normalized[-1]['owner_is_other'], normalized[-1]['owner_is_other'])

    def test_stale_or_unreviewed_gateway_self_identity_stays_unknown(self):
        for marks, mark in (((CURRENT,), OLD), ((), CURRENT)):
            with self.subTest(marks=marks, mark=mark):
                rows = self_events(self_mark=mark)
                summary = self.summarize(rows, marks=marks)
                normalized, _ = normalize(rows, ownership=CONFIG, evidence_config=marks)
                self.assertEqual(local_authorization_evidence(summary)['identity_state'], 'unknown')
                self.assertEqual(normalized[-1]['owner_is_other'], -1)

        rows = self_events()
        rows[0]['evidence']['self']['credential'] = OTHER
        summary = self.summarize(rows)
        normalized, _ = normalize(rows, ownership=CONFIG, evidence_config=(CURRENT,))
        self.assertEqual(local_authorization_evidence(summary)['identity_state'], 'unknown')
        self.assertEqual(normalized[-1]['owner_is_other'], -1)

    def test_query_absent_gateway_self_identity_fails_closed_on_presence(self):
        config = deepcopy(CONFIG)
        config['selves']['GET /api/me']['query_absent'] = True
        current = Ownership(config).revision[:12]
        for present, expected in ((False, 'confirmed'), (True, 'unknown')):
            with self.subTest(present=present):
                rows = self_events(self_mark=current, owner_mark=current, query_present=present)
                summary = self.summarize(rows, marks=(current,), config=config)
                self.assertEqual(local_authorization_evidence(summary)['identity_state'], expected)

    def test_stale_owner_evidence_is_unknown_in_both_stages(self):
        rows = events(owner_mark=OLD)
        summary = self.summarize(rows)
        normalized, _ = normalize(rows, ownership=CONFIG, evidence_config=(CURRENT,))
        resp = summary['events'][-1]['resp']
        self.assertEqual((resp['owners'], resp['owner_status'], resp['owner_is_other']),
                         ([], 'other_config', -1))
        self.assertEqual(resp['owner_status'], normalized[-1]['owner_status'])
        self.assertEqual(session_facts(summary)['identity'], 'confirmed')
        self.assertNotIn('authorization', session_facts(summary))

    def test_stale_login_cannot_link_current_owners(self):
        summary = self.summarize(events(login_mark=OLD))
        self.assertEqual(summary['actors'], {})
        self.assertNotIn('issues', summary['events'][0].get('resp', {}))
        self.assertEqual(summary['events'][-1]['resp']['owner_is_other'], -1)
        self.assertNotIn('authorization', session_facts(summary))

    def test_stale_cookie_login_cannot_fall_back_to_heuristics(self):
        for configured in (False, True):
            with self.subTest(configured=configured):
                rows = events(login_mark=OLD)
                rows[0]['response']['set_cookie'] = {'memos_session': TOKEN}
                rows[1]['actor'] = 'memos_session=' + TOKEN
                config = deepcopy(CONFIG)
                config['logins'] = ({'POST /api/signin': {'cookie': 'memos_session', 'user': '/member'}}
                                    if configured else {})
                summary = self.summarize(rows, config=config)
                self.assertEqual(summary['actors'], {})
                self.assertNotIn('issues', summary['events'][0].get('resp', {}))

    def test_unmarked_file_evidence_is_accepted_only_by_the_file_policy(self):
        rows = events(login_mark=None, owner_mark=None)
        self.assertEqual(session_facts(self.summarize(rows, marks=(CURRENT, None)))['authorization'], 'denied')
        saved = self.summarize(rows)
        self.assertEqual(saved['actors'], {})
        self.assertEqual(saved['events'][-1]['resp']['owner_status'], 'other_config')

    def test_body_only_events_are_read_with_current_rules(self):
        rows = events()
        for row in rows:
            row.pop('evidence')
        rows[0]['response'] = {'logged': 'full', 'content': {'ticket': TOKEN, 'member': 'caller'}}
        rows[1]['response'] = {'logged': 'full', 'content': {'writer': 'another-user'}}
        self.assertEqual(session_facts(self.summarize(rows, marks=()))['authorization'], 'denied')

    def test_query_owner_and_self_body_do_not_depend_on_gateway_ownership(self):
        rows = events(login_mark=OLD, owner_mark=OLD)
        rows[0].update(method='GET', path='/api/me', actor=TOKEN, basis='token')
        rows[0]['response'] = {'logged': 'full', 'content': {'member': 'caller'}}
        rows[1]['query'] = 'member=another-user'
        rows[1]['response'] = {'logged': 'full', 'content': {'text': 'synthetic note'}}
        config = deepcopy(CONFIG)
        config['owners'] = {'GET /api/docs/{id}': {'query': 'member', 'owner_only': True}}
        summary = self.summarize(rows, config=config)
        normalized, _ = normalize(rows, ownership=config, evidence_config=(CURRENT,))
        self.assertEqual(summary['events'][-1]['resp']['owner_is_other'], normalized[-1]['owner_is_other'])
        self.assertEqual(session_facts(summary)['authorization'], 'denied')

    def test_disabled_rules_do_not_link_old_gateway_logins(self):
        rows = events()
        rows[0]['response']['set_cookie'] = {'memos_session': TOKEN}
        rows[1]['actor'] = 'memos_session=' + TOKEN
        summary = self.summarize(rows, marks=(), config=None)
        self.assertEqual(summary['actors'], {})
        self.assertNotIn('owners', summary['events'][-1].get('resp', {}))


class TransportConfigTests(unittest.TestCase):
    def test_direct_and_mcp_fetch_apply_the_same_policy(self):
        from ap_eye.collector.es_mcp import fetch_session

        for marks in ((CURRENT,), (CURRENT, None), ()):
            for login_mark, owner_mark in ((CURRENT, CURRENT), (OLD, CURRENT), (CURRENT, OLD), (None, None)):
                with self.subTest(marks=marks, login=login_mark, owner=owner_mark):
                    rows = events(login_mark, owner_mark)
                    prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})
                    with patch.object(session_context, 'es_search'), \
                         patch.object(session_context, 'group_session', return_value=rows):
                        direct = session_context.enrich(prepared, REQUEST_ID, ownership=Ownership(CONFIG),
                                                        evidence_config=marks)['session']
                    with patch.dict(os.environ, {'AP_EYE_OWNERSHIP_JSON': json.dumps(CONFIG),
                                                 POLICY_ENV: json.dumps(marks)}), \
                         patch('ap_eye.collector.es_mcp.es_search'), \
                         patch('ap_eye.collector.es_mcp.group_session', return_value=rows):
                        mcp = fetch_session(REQUEST_ID)['session']
                    self.assertEqual(direct, mcp)

    def test_mcp_transport_forwards_exact_marks_and_does_not_inherit_stale_policy(self):
        captured = []
        def stop(params):
            captured.append(dict(params.env))
            raise OSError('stop before subprocess')
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})
        with patch.object(mcp_context, 'stdio_client', side_effect=stop), \
             patch.dict(os.environ, {POLICY_ENV: '["ffffffffffff"]'}):
            for marks in ((CURRENT,), (CURRENT, None), ()):
                with self.assertRaises(mcp_context.MCPContextError):
                    mcp_context.enrich(prepared, REQUEST_ID, dict(MODEL_CONFIG), {}, backend=object(),
                                       ownership=Ownership(CONFIG), evidence_config=marks)
            with self.assertRaises(mcp_context.MCPContextError):
                mcp_context.enrich(prepared, REQUEST_ID, dict(MODEL_CONFIG), {}, backend=object())
        self.assertEqual([json.loads(env[POLICY_ENV]) for env in captured[:3]],
                         [[CURRENT], [CURRENT, None], []])
        self.assertNotIn(POLICY_ENV, captured[-1])

    def test_invalid_mcp_policy_is_unavailable_instead_of_unrestricted(self):
        from ap_eye.collector.es_mcp import read_session
        for raw in ('bad-json', '{}', 'null', '[123]', '["bad-mark"]', ''):
            with self.subTest(raw=raw), patch.dict(os.environ, {
                    POLICY_ENV: raw, 'AP_EYE_OWNERSHIP_JSON': json.dumps(CONFIG), 'AP_EYE_MCP_ANCHOR': REQUEST_ID}), \
                 patch('ap_eye.collector.es_mcp.es_search'), \
                 patch('ap_eye.collector.es_mcp.group_session', return_value=events()):
                self.assertEqual(read_session(), {'status': 'unavailable'})


def queued_job(active, *, session=None):
    conn = _FakeStage2Conn()
    ownership, applied = active.resolve(conn)
    analysis = {
        'ownership': ownership_settings.provenance(applied),
        'environment': 'observed', 'source_id': 's', 'source_name': 'n', 'api_id': 'GET /api/docs/{id}',
        'actor': 'hmac:a', 'start': '2026-12-13T00:00:00Z', 'duration_seconds': 300, 'batch_id': 'b',
        'rules_digest': 'd' * 64, 'rules_revision': None, 'first_stage_selector': 'rules',
        'input_digest': 'i' * 64, 'result': {'status': 'ok', 'alert': True, 'decision': 'suspect'},
        'rule_result': {'status': 'ok', 'alert': True, 'decision': 'suspect', 'observed': {'requests': 2}},
        'ml_result': {'status': 'not_run'}, 'window_verified': False, 'anchor_request_id': REQUEST_ID,
    }
    conn.records['analysis'] = {'id': 'analysis', 'kind': 'analysis', 'username': 'ana', 'payload': analysis}
    with patch.dict(os.environ, {'AP_EYE_SESSION_ENRICHMENT': '1'}):
        job = stage2_jobs.enqueue(conn, 'analysis', analysis, 'ana', config=dict(MODEL_CONFIG),
                                  ownership=ownership, session=session)
    return conn, job['id']


class ActiveWorkerTests(unittest.TestCase):
    def test_retry_preserves_snapshot_but_rebuilds_sessions_from_before_mark_checks(self):
        active = ownership_settings.Active({'environment': 'observed', 'source_name': 'n'}, CONFIG)
        session = summarize_session(events(owner_mark=OLD), ownership=CONFIG)
        with patch.object(ownership_settings, 'switch', return_value={'enabled': False}), \
             patch.object(stage2_jobs, 'ANALYZER_VERSION', 'ap-eye.stage2-analyzer/16'):
            conn, job_id = queued_job(active, session=session)
        previous = conn.records[job_id]
        previous['payload']['state'] = 'completed'
        original = deepcopy(previous)
        with patch.dict(os.environ, {'AP_EYE_SESSION_ENRICHMENT': '1', 'AP_EYE_ES_MCP': '0'}), \
             patch.object(stage2_jobs, '_rows', return_value=[previous]):
            retry = stage2_jobs.enqueue(conn, 'analysis', conn.records['analysis']['payload'], 'ana',
                                        config=dict(MODEL_CONFIG), ownership=active, retry=True)
        self.assertEqual(previous, original)
        self.assertIn('session', previous['payload']['input'])
        self.assertNotIn('session', retry)
        self.assertEqual(retry['state'], 'pending')
        pending = conn.records[retry['id']]['payload']
        self.assertTrue(pending['session_required'])
        self.assertEqual(pending['ownership_snapshot'], original['payload']['ownership_snapshot'])

    def test_switch_and_saved_version_changes_reach_both_paths_without_restart(self):
        changed = deepcopy(CONFIG)
        changed['owners']['GET /api/docs/{id}']['owner'] = '/createdBy'
        for env_config in (CONFIG, None):
            active = ownership_settings.Active({'environment': 'observed', 'source_name': 'n'}, env_config)
            for transport in ('0', '1'):
                pending = []
                for enabled, saved in ((False, None), (True, {'id': 'v1', 'config': CONFIG}),
                                       (True, {'id': 'v2', 'config': changed}), (False, None)):
                    with patch.object(ownership_settings, 'switch', return_value={'enabled': enabled}), \
                         patch.object(ownership_settings, 'latest', return_value=saved):
                        conn, job_id = queued_job(active)
                    expected = saved['config'] if enabled else env_config
                    revision = Ownership(expected).revision if expected is not None else None
                    marks = (revision[:12],) + (() if enabled else (None,)) if revision else ()
                    pending.append((conn, job_id, revision, marks))

                # Run only after the switch has changed. Even identical file/saved rules accept different marks.
                for conn, job_id, revision, marks in pending:
                    with self.subTest(transport=transport, env=bool(env_config), marks=marks):
                        job = conn.records[job_id]['payload']
                        enriched = {**job['input'], 'schema_version': 'ap-eye.stage2-input/2',
                                    'session': {'schema_version': 'ap-eye.session-summary/1', 'events': []}}

                        def mcp_enrich(prepared, request_id, config, trace, **kwargs):
                            trace['context_model_calls'] = 1
                            return enriched

                        with patch.dict(os.environ, {'AP_EYE_ES_MCP': transport}), \
                             patch.object(session_context, 'enrich', return_value=enriched) as direct, \
                             patch.object(mcp_context, 'enrich', side_effect=mcp_enrich) as mcp, \
                             patch.object(active, 'resolve', side_effect=AssertionError('policy changed after enqueue')):
                            self.assertTrue(stage2_jobs.process_one(conn, 'observed', backend=Backend(), ownership=active))
                        used, unused = (mcp, direct) if transport == '1' else (direct, mcp)
                        used.assert_called_once()
                        unused.assert_not_called()
                        policy = used.call_args.kwargs
                        self.assertEqual(getattr(policy['ownership'], 'revision', None), revision)
                        self.assertEqual(policy['evidence_config'], marks)
                        self.assertEqual(conn.records[job_id]['payload']['state'], 'completed')


if __name__ == '__main__':
    unittest.main()
