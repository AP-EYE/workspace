"""Privacy, freshness, failure, and MCP capability boundaries."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from ap_eye.collector.ip_reputation import Reputation, sanitize
from ap_eye.collector.es_mcp import fetch_session
from ap_eye.ops import mcp_context
from ap_eye.screening.features import collector_events, window
from ap_eye.collector.gateway import to_event
from ap_eye.model.stage2 import prepare_input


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


if __name__ == '__main__':
    unittest.main()
