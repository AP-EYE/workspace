"""Privacy, freshness, failure, and MCP capability boundaries."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from ap_eye.collector.ip_reputation import Reputation, sanitize
from ap_eye.collector.es_mcp import ANCHOR_INDEX_RETRIES, SEARCH_BUDGET, fetch_session
from ap_eye.collector.exact_search import CollectionError, NoIndexMappings
from ap_eye.ops import mcp_context
from ap_eye.screening.features import collector_events, window
from ap_eye.screening.ownership import Ownership
from ap_eye.collector.gateway import to_event
from ap_eye.model.connector import ModelResponseError, ModelUnavailable
from ap_eye.model.stage2 import prepare_input
from ap_eye.tests.test_collector_session import FakeES, JOHN, doc


class ReputationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = time.time() + 1
        raw = b'{"cidr":"1.10.16.0/20"}\n' + json.dumps({
            'type': 'metadata', 'timestamp': int(self.now), 'records': 1, 'copyright': 'fixture'}).encode()
        path = Path(self.temp.name) / 'drop_v4.json'
        path.write_bytes(raw)
        self.rep = Reputation(self.temp.name, clock=lambda: self.now)

    def test_membership_semantics_and_no_raw_ip(self):
        listed = self.rep.lookup('1.10.16.1')
        self.assertEqual((listed['status'], listed['listed']), ('listed', 1))
        self.assertEqual(self.rep.lookup('1.1.1.1')['listed'], 0)
        self.assertEqual(self.rep.lookup('::ffff:1.10.16.1')['listed'], 1)
        self.assertNotIn('1.10.16.1', json.dumps(listed))

    def test_private_invalid_missing_and_stale_are_never_normal(self):
        for value in ('127.0.0.1', '10.0.0.1', '192.0.2.1', 'ff02::1'):
            self.assertEqual(self.rep.lookup(value)['status'], 'not_applicable')
            self.assertEqual(self.rep.lookup(value)['listed'], -1)
        self.assertEqual(self.rep.lookup('bad')['status'], 'invalid')
        self.assertEqual(self.rep.lookup('2606:4700::1111')['status'], 'unavailable')
        self.now += 49 * 3600
        self.assertEqual(self.rep.lookup('1.10.16.1')['status'], 'stale')
        self.assertEqual(self.rep.lookup('1.10.16.1')['listed'], -1)

    def test_source_metadata_and_unknown_survive_projection(self):
        def projected(rep):
            event = to_event({'time':'2026-11-27T00:00:01Z', 'method':'GET', 'path':'/a/1', 'status':200,
                'request': {'headers': {'authorization': 'hmac:test'}},
                'client': {'ip':'hmac:origin', 'ip_kind':'public', 'reputation':rep}})
            rows = collector_events([event], pseudonym_key=b'a'*32)
            return window(rows, api_id=rows[0]['api_id'], actor=rows[0]['actor'],
                start='2026-11-27T00:00:00Z', seconds=15,
                coverage_start='2026-11-27T00:00:00Z', coverage_end='2026-11-27T00:00:15Z')
        measured = projected(self.rep.lookup('1.10.16.1'))
        self.assertEqual(measured['values']['ip_reputation'], 1)
        self.assertIn('feed_at', measured['support']['ip_reputation']['results'][0])
        missing = projected(self.rep.lookup('127.0.0.1'))
        self.assertEqual(missing['values']['ip_reputation'], -1)

    def test_malformed_or_malicious_metadata_is_not_copied(self):
        self.assertEqual(sanitize({'provider':'Spamhaus DROP', 'status':'listed', 'listed':False})['listed'], -1)
        self.assertNotIn('raw_ip', sanitize({**self.rep.lookup('1.1.1.1'), 'raw_ip':'1.1.1.1'}))
        with self.assertRaises(ValueError):
            Reputation.parse(b'[]', 4, self.now)

    def test_failed_download_does_not_become_negative_and_retries_are_bounded(self):
        with tempfile.TemporaryDirectory() as empty:
            rep = Reputation(empty)
            with patch('urllib.request.build_opener') as opener:
                opener.return_value.open.side_effect = OSError('unreachable')
                rep.refresh()
                rep.refresh()
                self.assertEqual(opener.return_value.open.call_count, 2)  # v4 + v6, once each
            self.assertEqual(rep.lookup('1.1.1.1')['status'], 'unavailable')
            self.assertEqual(Reputation(empty).lookup('1.1.1.1')['status'], 'unavailable')


class MCPTests(unittest.TestCase):
    def test_chained_session_searches_cannot_expand_the_anchor_time_grant(self):
        queries = []
        def search(body):
            queries.append(body)
            return [{'_source': {'@timestamp':'2026-11-27T00:00:00Z'}}] if len(queries) == 1 else []
        def grouped(search, request_id, *, through_anchor):
            self.assertTrue(through_anchor)
            search({'query': {'term': {'http.request.id':request_id}}, 'size':1})
            search({'query': {'match_all': {}}, 'size':500})
            return []
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), patch('ap_eye.collector.es_mcp.group_session', side_effect=grouped):
            self.assertEqual(fetch_session('a'*32)['status'], 'empty')
        bounds = queries[1]['query']['bool']['filter'][1]['range']['@timestamp']
        self.assertEqual(bounds, {'gte':'2026-11-26T18:00:00+00:00', 'lte':'2026-11-27T06:00:00+00:00'})

    def test_anchor_and_search_budget_cannot_be_supplied_by_model(self):
        with self.assertRaises(ValueError):
            fetch_session('../_all')
        with self.assertRaises(ValueError):
            fetch_session('a'*32, anchor_index_retries=ANCHOR_INDEX_RETRIES + 1)
        with patch('ap_eye.collector.es_mcp.es_search') as es:
            es.return_value.return_value = []
            result = fetch_session('a'*32)
            es.assert_called_once_with('filebeat-*', strict=True)
            self.assertEqual(result['status'], 'empty')
            self.assertEqual(es.return_value.call_args.args[0]['timeout'], '5s')
        with patch('ap_eye.collector.es_mcp.es_search') as es:
            es.return_value.side_effect = KeyError('malformed ES response')
            with self.assertRaises(KeyError):
                fetch_session('a'*32)

    def test_fixed_capability_waits_for_a_fresh_filebeat_anchor(self):
        request_id = 'a' * 32
        queries = []

        def search(body):
            queries.append(body)
            if len(queries) < 3:
                return []
            return [{'_source': {'@timestamp': '2026-11-27T00:00:00Z'}}]

        def grouped(bounded, received, *, through_anchor):
            self.assertEqual(received, request_id)
            self.assertTrue(through_anchor)
            bounded({'query': {'term': {'http.request.id': received}}, 'size': 1})
            return [{'anchor': True, 'request_id': received}]

        summary = {'events': [{'anchor': True, 'request_id': request_id}]}
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), \
             patch('ap_eye.collector.es_mcp.group_session', side_effect=grouped), \
             patch('ap_eye.collector.es_mcp.summarize_session', return_value=summary), \
             patch('ap_eye.collector.es_mcp.sleep') as waited:
            result = fetch_session(request_id, anchor_index_retries=2)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['search_calls'], 3)
        self.assertEqual(waited.call_count, 2)
        self.assertTrue(all(query['timeout'] == '5s' for query in queries))

    def test_first_missing_mapping_retries_but_other_collection_errors_do_not(self):
        request_id = 'a' * 32

        def grouped(bounded, received, *, through_anchor):
            self.assertEqual(received, request_id)
            self.assertTrue(through_anchor)
            bounded({'query': {'term': {'http.request.id': received}}, 'size': 1})
            return [{'anchor': True, 'request_id': received}]

        summary = {'events': [{'anchor': True, 'request_id': request_id}]}
        anchor = [{'_source': {'@timestamp': '2026-11-27T00:00:00Z'}}]
        search = Mock(side_effect=[NoIndexMappings('not indexed'), anchor])
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), \
             patch('ap_eye.collector.es_mcp.group_session', side_effect=grouped), \
             patch('ap_eye.collector.es_mcp.summarize_session', return_value=summary), \
             patch('ap_eye.collector.es_mcp.sleep') as waited:
            result = fetch_session(request_id, anchor_index_retries=1)
        self.assertEqual(result['status'], 'ok')
        waited.assert_called_once_with(2)

        search = Mock(side_effect=CollectionError('unsafe mapping'))
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), \
             patch('ap_eye.collector.es_mcp.sleep') as waited:
            with self.assertRaisesRegex(CollectionError, 'unsafe mapping'):
                fetch_session(request_id, anchor_index_retries=2)
        waited.assert_not_called()

    def test_missing_mapping_after_the_last_retry_stays_a_collection_failure(self):
        search = Mock(side_effect=NoIndexMappings('not indexed'))
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), \
             patch('ap_eye.collector.es_mcp.sleep') as waited:
            with self.assertRaises(NoIndexMappings):
                fetch_session('a' * 32, anchor_index_retries=2)
        self.assertEqual(search.call_count, 3)
        self.assertEqual(waited.call_count, 2)

    def test_last_anchor_retry_preserves_five_session_searches(self):
        request_id = 'a' * 32
        queries = []

        def search(body):
            queries.append(body)
            if len(queries) <= ANCHOR_INDEX_RETRIES:
                return []
            if len(queries) == ANCHOR_INDEX_RETRIES + 1:
                return [{'_source': {'@timestamp': '2026-11-27T00:00:00Z'}}]
            return []

        def grouped(bounded, received, *, through_anchor):
            self.assertEqual(received, request_id)
            self.assertTrue(through_anchor)
            bounded({'query': {'term': {'http.request.id': received}}, 'size': 1})
            for _ in range(5):
                bounded({'query': {'match_all': {}}, 'size': 1})
            return [{'anchor': True, 'request_id': received}]

        summary = {'events': [{'anchor': True, 'request_id': request_id}]}
        with patch('ap_eye.collector.es_mcp.es_search', return_value=search), \
             patch('ap_eye.collector.es_mcp.group_session', side_effect=grouped), \
             patch('ap_eye.collector.es_mcp.summarize_session', return_value=summary), \
             patch('ap_eye.collector.es_mcp.sleep') as waited:
            result = fetch_session(request_id, anchor_index_retries=ANCHOR_INDEX_RETRIES)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['search_calls'], SEARCH_BUDGET)
        self.assertEqual(len(queries), SEARCH_BUDGET)
        self.assertEqual(waited.call_count, ANCHOR_INDEX_RETRIES)

    def test_actual_stdio_handshake_without_a_model_call_is_not_success(self):
        class NoCall:
            def select_tool(self, tool):
                return {'content':'I already know the answer.'}
        prepared = prepare_input({'status':'ok', 'decision':'suspect'})
        from ap_eye.tests.test_stage2_connector import CONFIG
        config = dict(CONFIG)
        trace = {}
        with self.assertRaises(mcp_context.MCPContextError) as raised:
            mcp_context.enrich(prepared, 'a'*32, config, trace, backend=NoCall())
        self.assertEqual(raised.exception.code, 'mcp_not_called')
        self.assertIn('protocol', trace)
        self.assertEqual(trace['context_model_calls'], 1)

    def test_tool_selection_keeps_configured_model_timeout(self):
        from ap_eye.tests.test_stage2_connector import CONFIG
        config = dict(CONFIG, timeout_seconds=300)
        def stopped(coroutine):
            coroutine.close()
            raise mcp_context.MCPContextError('mcp_unavailable')
        with patch.object(mcp_context, 'OllamaBackend') as backend, patch.object(
                mcp_context.asyncio, 'run', side_effect=stopped):
            with self.assertRaises(mcp_context.MCPContextError):
                mcp_context.enrich(prepare_input({'status':'ok', 'decision':'suspect'}),
                                   'a'*32, config, {})
        self.assertEqual(backend.call_args.kwargs['timeout_seconds'], 300)

    def test_tool_selection_preserves_model_failure_codes(self):
        from ap_eye.tests.test_stage2_connector import CONFIG
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})
        cases = (
            ModelUnavailable('runner failed', code='model_error'),
            ModelResponseError('cut off', code='response_truncated'),
        )
        for failure in cases:
            trace = {}

            def stopped(coroutine):
                coroutine.close()
                raise failure

            with self.subTest(code=failure.code), patch.object(mcp_context.asyncio, 'run', side_effect=stopped):
                with self.assertRaises(mcp_context.MCPContextError) as raised:
                    mcp_context.enrich(prepared, 'a' * 32, dict(CONFIG), trace, backend=object())
            self.assertEqual(failure.code, raised.exception.code)
            self.assertEqual(failure.code, trace['status'])

    def test_stdio_task_group_does_not_hide_model_failure_codes(self):
        from ap_eye.tests.test_stage2_connector import CONFIG
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})

        class WrappedFailures(Exception):
            def __init__(self, failure):
                super().__init__('stdio task group')
                self.exceptions = (failure,)

        failures = (
            ModelUnavailable('runner failed', code='model_error'),
            ModelResponseError('cut off', code='response_truncated'),
        )
        for failure in failures:
            trace = {}

            def stopped(coroutine):
                coroutine.close()
                raise WrappedFailures(failure)

            with self.subTest(code=failure.code), patch.object(mcp_context.asyncio, 'run', side_effect=stopped):
                with self.assertRaises(mcp_context.MCPContextError) as raised:
                    mcp_context.enrich(prepared, 'a' * 32, dict(CONFIG), trace, backend=object())
            self.assertEqual(failure.code, raised.exception.code)
            self.assertEqual(failure.code, trace['status'])

    def test_fetch_session_uses_ownership_json_and_file_env(self):
        request_id = 'd' * 32
        cfg = {
            'owners': {'GET /api/docs/{id}': {'owner': '/writer'}},
            'logins': {'POST /api/signin': {'token': '/jwt', 'user': '/memberNo'}},
        }
        search = FakeES([
            doc(10, '/api/signin', 'login', method='POST', body={'jwt': JOHN, 'memberNo': 10}),
            doc(11, '/api/docs/2', request_id, auth=JOHN, body={'id': 2, 'writer': 20}),
        ])
        with patch.dict(os.environ, {'AP_EYE_OWNERSHIP_JSON': json.dumps(cfg)}), \
             patch('ap_eye.collector.es_mcp.es_search', return_value=search):
            from_json = fetch_session(request_id)
        self.assertEqual(from_json['status'], 'ok')
        self.assertEqual(from_json['session']['actors']['A1']['source'], 'config')
        self.assertEqual(from_json['session']['events'][1]['resp']['owner_source'], 'config')
        self.assertEqual(from_json['session']['events'][1]['resp']['owner_is_other'], 1)

        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / 'ownership.json'
            cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
            with patch.dict(os.environ, {'AP_EYE_OWNERSHIP': str(cfg_path)}), \
                 patch('ap_eye.collector.es_mcp.es_search', return_value=search):
                from_file = fetch_session(request_id)
        self.assertEqual(from_file['session'], from_json['session'])

    def test_ownership_to_dict_roundtrips_example_configs(self):
        examples = Path(__file__).resolve().parents[2] / 'examples'
        for name in ('ownership-vulnshop.json', 'ownership-memos.json', 'ownership-issue214.json'):
            raw = json.loads((examples / name).read_text(encoding='utf-8'))
            parsed = Ownership(raw)
            roundtripped = parsed.to_dict()
            self.assertEqual(roundtripped, raw)
            self.assertEqual(Ownership(roundtripped).revision, parsed.revision)
            roundtripped['owners'] = {}
            self.assertEqual(parsed.to_dict(), raw)

    def test_mcp_context_forwards_ownership_snapshot_and_omits_when_none(self):
        cfg = {
            'owners': {'GET /api/docs/{id}': {'owner': '/writer'}},
            'logins': {'POST /api/signin': {'token': '/jwt', 'user': '/memberNo'}},
        }
        prepared = prepare_input({'status': 'ok', 'decision': 'suspect'})
        from ap_eye.tests.test_stage2_connector import CONFIG
        captured_envs = []

        class NoCall:
            def select_tool(self, _tool):
                return {'content': 'stop'}

        def spy_stdio(params):
            captured_envs.append(dict(params.env or {}))
            raise OSError('stop before spawn')

        with patch('ap_eye.ops.mcp_context.stdio_client', side_effect=spy_stdio):
            with patch.dict(os.environ, {'AP_EYE_OWNERSHIP': '/tmp/o.json', 'AP_EYE_OWNERSHIP_JSON': '{"stale":1}'}):
                with self.assertRaises(mcp_context.MCPContextError):
                    mcp_context.enrich(prepared, 'a' * 32, dict(CONFIG), {}, backend=NoCall())
                with self.assertRaises(mcp_context.MCPContextError):
                    mcp_context.enrich(prepared, 'a' * 32, dict(CONFIG), {}, backend=NoCall(), ownership=None)
            with self.assertRaises(mcp_context.MCPContextError):
                mcp_context.enrich(prepared, 'a' * 32, dict(CONFIG), {}, backend=NoCall(), ownership=Ownership(cfg))

        self.assertEqual(captured_envs[0].get('AP_EYE_OWNERSHIP'), '/tmp/o.json')
        self.assertNotIn('AP_EYE_OWNERSHIP_JSON', captured_envs[0])
        self.assertNotIn('AP_EYE_OWNERSHIP', captured_envs[1])
        self.assertNotIn('AP_EYE_OWNERSHIP_JSON', captured_envs[1])
        self.assertNotIn('AP_EYE_OWNERSHIP', captured_envs[2])
        self.assertEqual(json.loads(captured_envs[2]['AP_EYE_OWNERSHIP_JSON']), Ownership(cfg).to_dict())


if __name__ == '__main__':
    unittest.main()
