"""Structured LLM path: real prompt/validation, deterministic injected transport."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from ap_eye.model import ModelResponseError, ModelUnavailable
from ap_eye.model.connector import safe_model_usage
from ap_eye.model.backends.ollama import OllamaBackend
from ap_eye.model.contract import STAGE2_SCHEMA_VERSION
from ap_eye.model.stage2 import analyze_stage2, prepare_input
from ap_eye.model.stage2_generation import conclusion_reason
from ap_eye.screening.stage2 import handoff_stage2
from ap_eye.tests.test_stage2_contract import analysis

CONFIG = {'backend': 'ollama', 'model': 'fake:test', 'endpoint': 'http://127.0.0.1:18546',
          'timeout_seconds': 5, 'max_output_tokens': 2048, 'temperature': 0, 'data_scope': 'summary'}
FIRST = {'status': 'ok', 'decision': 'suspect', 'signals': {
    'many_objects': {'matched': True, 'observed': {'distinct_ids': 20}, 'limits': {'distinct_ids': 6}}}}


def response(decision='보류'):
    value = analysis(decision)
    value['reason'] = conclusion_reason(value)
    if decision == '보류':
        value['evidence'][0]['ref'] = 'ev:observation:1'
    return json.dumps(value, ensure_ascii=False)


class Backend:
    name = model = 'fake:test'

    def __init__(self, text=None, error=None):
        self.text, self.error, self.calls = text if text is not None else response(), error, []

    def generate(self, system, user):
        self.calls.append((system, user))
        if self.error:
            raise self.error
        return self.text


class Stage2ConnectorTests(unittest.TestCase):
    def run_model(self, backend=None, first=None, **kw):
        return analyze_stage2(prepare_input(first or FIRST, **kw), analysis_id='case-176',
                              config=CONFIG, backend=backend or Backend())

    def test_policy_free_candidate_runs_and_returns_model_hold(self):
        backend = Backend()
        result = self.run_model(backend)
        self.assertEqual((result['model_calls'], result['result']['status']), (1, 'ok'))
        self.assertEqual(result['model_call_telemetry'][0]['outcome'], 'accepted')
        self.assertGreaterEqual(result['analysis_elapsed_seconds'], result['model_call_telemetry'][0]['elapsed_seconds'])
        self.assertEqual(result['result']['analysis']['decision'], '보류')
        user = json.loads(backend.calls[0][1])
        self.assertEqual(user['input']['evidence'][0]['kind'], 'observation')
        self.assertEqual(user['output_schema']['properties']['schema_version']['const'], STAGE2_SCHEMA_VERSION)

    def test_raw_values_and_gold_do_not_enter_prompt(self):
        value = deepcopy(FIRST)
        value.update(actor='SECRET', api_id='SECRET', response={'token': 'SECRET'}, gold_label='SECRET')
        value['signals']['many_objects']['observed'].update(token='SECRET', **{'bad name': 1})
        backend = Backend()
        self.run_model(backend, value)
        self.assertNotIn('SECRET', backend.calls[0][1])
        self.assertNotIn('bad name', backend.calls[0][1])

    def test_model_failure_and_hold_are_distinct(self):
        for backend, status, code in [
            (Backend(error=ModelUnavailable(code='model_timeout')), 'unavailable', 'model_timeout'),
            (Backend(error=ModelResponseError(code='response_truncated')), 'error', 'response_truncated'),
            (Backend(text='{'), 'error', 'invalid_stage2_json'),
            (Backend(text=''), 'error', 'empty_response'),
            (Backend(text=response('BOLA')), 'error', 'unknown_stage2_reference'),
        ]:
            with self.subTest(code=code):
                run = self.run_model(backend)
                self.assertEqual(run['model_calls'], 1)
                self.assertEqual(len(run['model_call_telemetry']), 1)
                self.assertIn(run['model_call_telemetry'][0]['outcome'], ('failed', 'rejected'))
                self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                                 (status, code, None))

    def test_insufficient_can_be_analyzed_without_matched_signals(self):
        run = self.run_model(first={'status': 'insufficient_data', 'observed': {'requests': 1}})
        self.assertEqual((run['model_calls'], run['result']['status']), (1, 'ok'))

    def test_unsupported_config_never_calls_backend(self):
        for bad in ({**CONFIG, 'endpoint': 'http://example.com'}, {**CONFIG, 'timeout_seconds': float('inf')},
                    {**CONFIG, 'max_output_tokens': True}, {**CONFIG, 'model': ' '},
                    {**CONFIG, 'model_version': 'x' * 257}):
            backend = Backend()
            run = analyze_stage2(prepare_input(FIRST), config=bad, backend=backend)
            self.assertEqual((backend.calls, run['model_calls'], run['result']['error_code']), ([], 0, 'config_invalid'))

    def test_invalid_caller_id_is_fixed_error_without_call(self):
        for invalid in (True, {}, ' ', 2**53, 'x' * 257):
            backend = Backend()
            run = analyze_stage2(prepare_input(FIRST), analysis_id=invalid, config=CONFIG, backend=backend)
            self.assertEqual((backend.calls, run['result']['error_code']), ([], 'invalid_input'))

    def test_common_handoff_keeps_first_stage_and_actual_llm_judgment(self):
        sources = [{'ref': f'ev:{kind}:1', 'kind': kind, 'text': 'Reviewed fact for this case.',
                    'source_ref': 'fixture:176:revision1'} for kind in ('identity', 'object', 'authorization', 'access')]
        for decision in ('정상', 'BOLA'):
            backend = Backend(response(decision))
            value = handoff_stage2(FIRST, evidence=sources, config=CONFIG, backend=backend)
            self.assertEqual(value['judgment']['verdict'], decision)
            self.assertEqual(value['judgment']['source'], 'llm')
            self.assertEqual(value['first_stage'], FIRST)
            self.assertEqual(value['decision_gate']['outcome'], 'single')
        for first in ({'status': 'ok', 'decision': 'normal'}, {'status': 'unavailable'}):
            backend = Backend()
            value = handoff_stage2(first, backend=backend, config=CONFIG)
            self.assertEqual((backend.calls, value['model_calls'], value['judgment'], value['decision_gate']),
                             ([], 0, None, None))

    def test_common_handoff_labels_deterministic_log_facts_separately(self):
        ownership = {
            'logins': {'POST /api/auth/signin': {'cookie': 'memos_session', 'user': '/data/id'}},
            'owners': {'GET /api/memo/{id}': {
                'owner': '/data/creatorId', 'read_access': 'authenticated',
            }},
        }
        events = [{
            'time': '2026-12-14T00:00:00Z', 'method': 'POST', 'path': '/api/auth/signin',
            'status': 200, 'basis': 'login',
            'response': {'logged': 'full', 'set_cookie': {'memos_session': 'hmac:s1'},
                         'content': {'data': {'id': 1}}},
        }, {
            'time': '2026-12-14T00:00:01Z', 'method': 'GET', 'path': '/api/memo/2',
            'status': 200, 'actor': 'memos_session=hmac:s1', 'basis': 'cookie', 'anchor': True,
            'response': {'logged': 'full', 'content': {'data': {'id': 2, 'creatorId': 2}}},
        }]
        backend = Backend()
        value = handoff_stage2(FIRST, session_events=events, ownership=ownership,
                               config=CONFIG, backend=backend)
        self.assertEqual((backend.calls, value['model_calls'], value['judgment']['verdict'],
                          value['judgment']['source'], value['decision_gate']['outcome']),
                         ([], 0, '정상', 'log_facts', 'deterministic_facts'))

    def test_evidence_catalog_is_not_inferred_from_model_output(self):
        value = json.loads(response())
        value['basis']['authorization'] = {'state': 'denied', 'refs': ['ev:observation:1']}
        run = self.run_model(Backend(json.dumps(value)))
        self.assertEqual(run['result']['error_code'], 'invalid_stage2_analysis')
        self.assertEqual(run['validation_error'], {'code': 'invalid_stage2_analysis',
                                                  'path': '$.basis.authorization.refs'})

    def test_contradictory_summary_is_rejected_without_rewriting_or_raw_storage(self):
        value = json.loads(response('정상'))
        value['reason'] = 'BOLA 조건이 충족되었으며 권한이 거부되었지만 정상이다. PRIVATE-MARKER'
        sources = [{'ref': f'ev:{kind}:1', 'kind': kind, 'text': 'Reviewed fact.', 'source_ref': 'fixture:176'}
                   for kind in ('identity', 'object', 'authorization', 'access')]
        run = self.run_model(Backend(json.dumps(value)), evidence=sources)
        self.assertEqual(run['result']['status'], 'error')
        self.assertIsNone(run['result']['analysis'])
        self.assertEqual(run['validation_error'], {'code': 'invalid_stage2_analysis', 'path': '$.reason'})
        self.assertNotIn('PRIVATE-MARKER', json.dumps(run))
        self.assertEqual(run['model_calls'], 1)

    def test_returned_forbidden_content_cannot_be_reported_as_normal(self):
        # Exact structural failure observed in the real baseline BOLA response.
        value = json.loads(response('BOLA'))
        value.update(decision='정상', reason='읽기 요청이 정상적으로 처리됐다.')
        sources = [{'ref': f'ev:{kind}:1', 'kind': kind, 'text': 'Reviewed fact.', 'source_ref': 'fixture:176'}
                   for kind in ('identity', 'object', 'authorization', 'access')]
        run = self.run_model(Backend(json.dumps(value)), evidence=sources)
        self.assertEqual(run['validation_error'], {'code': 'invalid_stage2_analysis', 'path': '$.decision'})
        self.assertIsNone(run['result']['analysis'])
        self.assertEqual(run['model_calls'], 1)

    def test_ollama_structured_format_reaches_http_payload(self):
        backend = OllamaBackend(model='test')
        body = {'done': True, 'message': {'content': response()},
                'prompt_eval_count': 321, 'eval_count': 45, 'private': 'SECRET'}
        with patch.object(backend, '_open', return_value=body) as opened:
            reply = backend.generate_structured_result('system', 'user', {'type': 'object'})
        payload = json.loads(opened.call_args.args[0].data)
        self.assertEqual((reply.text, dict(reply.usage)), (response(), {'input_tokens': 321, 'output_tokens': 45}))
        self.assertNotIn('SECRET', repr(reply))
        self.assertEqual(payload['format'], {'type': 'object'})
        self.assertIs(payload['think'], False)
        self.assertFalse(payload['stream'])

    def test_usage_whitelist_rejects_bool_negative_nonfinite_and_huge_values(self):
        self.assertEqual(safe_model_usage({
            'input_tokens': True, 'output_tokens': -1, 'cached_input_tokens': float('inf'),
            'reasoning_tokens': 1_000_000_001, 'secret': 7,
        }), ())


if __name__ == '__main__':
    unittest.main()
