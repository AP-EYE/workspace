"""Azure stage2 regression tests with synthetic evidence and a stub HTTPS transport."""

import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from ap_eye.collector.session_summary import SCHEMA
from ap_eye.model.backends.azure_openai import API_KEY_ENV
from ap_eye.model.stage2 import analyze_stage2, prepare_input
from ap_eye.tests.test_stage2_connector import FIRST, response
from ap_eye.tests.test_stage2_session import _session_hold_response


CONFIG = json.loads((Path(__file__).resolve().parents[2] / 'examples' / 'service-stage2-azure.json')
                    .read_text(encoding='utf-8'))


def envelope(text, usage=None):
    value = {'status': 'completed', 'output': [
        {'type': 'message', 'role': 'assistant', 'status': 'completed',
         'content': [{'type': 'output_text', 'text': text}]},
    ]}
    if usage is not None:
        value['usage'] = usage
    return value


def hold_without_evidence():
    body = json.loads(response())
    body['evidence'] = []
    body['context']['suggested_checks'] = []
    return json.dumps(body, ensure_ascii=False)


class AzureStage2Tests(unittest.TestCase):
    @patch('ap_eye.model.backends.azure_openai.request.build_opener')
    def test_sends_only_fixed_categorical_values_and_keeps_local_references(self, opener):
        marker = 'SYNTHETIC_PRIVATE_MARKER'
        session = {
            'schema_version': SCHEMA,
            'actors': {'A1': {'login_seq': 1, 'ids': {'user.id': marker}}},
            'events': [{'anchor': True, 'actor': 'A1', 'object': marker, 'status': 200,
                        'req': {'path': '/private/' + marker}, 'resp': {'content': 'present', 'body': marker}}],
        }
        prepared = prepare_input(FIRST, session=session, evidence=[
            {'ref': f'ev:{marker}', 'kind': 'authorization', 'text': marker, 'source_ref': marker},
        ])
        body = json.loads(_session_hold_response())
        body['context']['suggested_checks'] = []
        opener.return_value.open.return_value = io.BytesIO(json.dumps(envelope(json.dumps(body))).encode())
        with patch.dict('os.environ', {API_KEY_ENV: 'synthetic-key'}):
            run = analyze_stage2(prepared, config=CONFIG, analysis_id=marker)
        self.assertEqual(run['model_calls'], 1)
        self.assertEqual(run['result']['model'], 'ap-eye-41mini')
        self.assertEqual(run['result']['transfer_policy'], 'categorical_summary')
        self.assertEqual(run['result']['analysis']['decision'], '보류')
        call = opener.return_value.open.call_args.args[0]
        self.assertEqual(call.full_url, CONFIG['endpoint'] + '/openai/v1/responses')
        self.assertEqual(call.get_header('Api-key'), 'synthetic-key')
        self.assertEqual(opener.call_args.args[0].proxies, {})
        self.assertIsNone(opener.call_args.args[1].redirect_request(None, None, 307, '', {}, 'https://elsewhere.test'))
        self.assertNotIn(marker.encode(), call.data)
        payload = json.loads(call.data)
        self.assertFalse(payload['store'])
        self.assertNotIn('tools', payload)
        self.assertEqual(payload['model'], 'ap-eye-41mini')
        self.assertTrue(payload['text']['format']['strict'])
        schema = json.dumps(payload['text']['format']['schema'])
        for local_keyword in ('$schema', 'minItems', 'maxItems', 'minLength', 'const', 'additionalItems'):
            self.assertNotIn(f'"{local_keyword}"', schema)
        self.assertEqual(json.loads(payload['input'][1]['content'])['observations'], {
            'ev:session:identity': 'login_link',
            'ev:session:object': 'object_and_response',
            'ev:session:access': 'returned',
        })

    @patch('ap_eye.model.backends.azure_openai.request.build_opener')
    def test_rejects_invalid_scope_endpoint_credentials_and_keys_before_network(self, opener):
        prepared = prepare_input(FIRST)
        for changes in ({'data_scope': 'summary'}, {'endpoint': 'https://elsewhere.test'},
                        {'endpoint': 'https://user@ap-eye-test-resource.openai.azure.com'},
                        {'endpoint': CONFIG['endpoint'] + '/openai/v1'},
                        {'api_key': 'never-in-snapshots'}):
            with self.subTest(changes=changes):
                result = analyze_stage2(prepared, config={**CONFIG, **changes})['result']
                self.assertEqual(result['error_code'], 'config_invalid')
        with patch.dict('os.environ', {API_KEY_ENV: ''}):
            result = analyze_stage2(prepared, config=CONFIG)['result']
        self.assertEqual(result['error_code'], 'config_invalid')
        opener.assert_not_called()

    @patch('ap_eye.model.backends.azure_openai.request.build_opener')
    def test_valid_hold_and_http_or_generation_failures_are_distinct(self, opener):
        prepared = prepare_input(FIRST)
        cases = [
            (envelope(hold_without_evidence()), 'ok', None),
            ({'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'}},
             'error', 'response_truncated'),
            (envelope('invalid JSON'), 'error', 'invalid_stage2_json'),
            (envelope(response()), 'error', 'unknown_stage2_reference'),
        ]
        with patch.dict('os.environ', {API_KEY_ENV: 'synthetic-key'}):
            for payload, status, code in cases:
                with self.subTest(code=code):
                    opener.return_value.open.return_value = io.BytesIO(json.dumps(payload).encode())
                    result = analyze_stage2(prepared, config=CONFIG)['result']
                    self.assertEqual((result['status'], result['error_code']), (status, code))
            opener.return_value.open.side_effect = HTTPError(CONFIG['endpoint'], 401, '', {}, None)
            result = analyze_stage2(prepared, config=CONFIG)['result']
            self.assertEqual((result['status'], result['error_code']), ('unavailable', 'model_error'))

    @patch('ap_eye.model.backends.azure_openai.request.build_opener')
    def test_locally_decided_case_does_not_transfer(self, opener):
        session = {'schema_version': SCHEMA, 'events': [
            {'anchor': True, 'auth': 'none', 'status': 403, 'resp': {'content': 'none'}},
        ]}
        run = analyze_stage2(prepare_input(FIRST, session=session), config=CONFIG)
        self.assertEqual(run['model_calls'], 0)
        self.assertEqual(run['result']['model'], 'log-facts')
        self.assertIsNone(run['result']['transfer_policy'])
        self.assertEqual(run['result']['analysis']['decision'], '정상')
        self.assertEqual(run['model_call_telemetry'], [])
        opener.assert_not_called()

    @patch('ap_eye.model.backends.azure_openai.request.build_opener')
    def test_usage_keeps_only_reviewed_numeric_counters(self, opener):
        marker = 'PRIVATE-USAGE-MARKER'
        payload = envelope(hold_without_evidence(), {
            'input_tokens': 530, 'output_tokens': 150, 'total_tokens': 680,
            'input_tokens_details': {'cached_tokens': 12, 'secret': marker},
            'output_tokens_details': {'reasoning_tokens': 40, 'secret': marker},
            'private': marker,
        })
        opener.return_value.open.return_value = io.BytesIO(json.dumps(payload).encode())
        with patch.dict('os.environ', {API_KEY_ENV: 'synthetic-key'}):
            run = analyze_stage2(prepare_input(FIRST), config=CONFIG)
        metric = run['model_call_telemetry'][0]
        self.assertEqual({key: metric[key] for key in (
            'input_tokens', 'output_tokens', 'cached_input_tokens', 'reasoning_tokens')},
            {'input_tokens': 530, 'output_tokens': 150,
             'cached_input_tokens': 12, 'reasoning_tokens': 40})
        self.assertNotIn(marker, json.dumps(run))
        self.assertNotIn('total_tokens', metric)
