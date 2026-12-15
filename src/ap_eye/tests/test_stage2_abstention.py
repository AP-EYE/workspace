"""Operational abstention reduction: reviewed policy and repeated-decision gate (#354)."""
from copy import deepcopy
import json
import unittest

from ap_eye.model import ModelUnavailable
from ap_eye.model.stage2 import analyze_stage2, prepare_input
from ap_eye.model.stage2_generation import analysis_signature, conclusion_reason
from ap_eye.tests.test_stage2_connector import CONFIG, FIRST, response
from ap_eye.tests.test_stage2_contract import analysis


SOURCES = [
    {'ref': f'ev:{kind}:1', 'kind': kind, 'text': 'Reviewed fact for this case.',
     'source_ref': 'fixture:354:revision1'}
    for kind in ('identity', 'object', 'authorization', 'access')
]
SOURCES.append({'ref': 'ev:authorization:2', 'kind': 'authorization',
                'text': 'A second reviewed authorization source.',
                'source_ref': 'fixture:354:revision2'})


class SequenceBackend:
    name = model = 'fake:test'

    def __init__(self, *items):
        self.items = list(items)
        self.calls = []

    def generate(self, system, user):
        self.calls.append((system, user))
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def config(repetitions=3):
    return {**CONFIG, 'decision_repetitions': repetitions}


def changed_authorization_ref(*, reverse=False):
    value = analysis('정상')
    value['reason'] = conclusion_reason(value)
    refs = ['ev:authorization:1', 'ev:authorization:2']
    value['basis']['authorization']['refs'] = list(reversed(refs)) if reverse else refs
    value['evidence'].append({'ref': 'ev:authorization:2', 'reason': '두 번째 검토 정책도 조회를 허용한다.'})
    return json.dumps(value, ensure_ascii=False)


class Stage2AbstentionTests(unittest.TestCase):
    def run_model(self, backend, *, repetitions=3):
        prepared = prepare_input(FIRST, evidence=SOURCES)
        return analyze_stage2(prepared, analysis_id='case-354', backend=backend,
                              config=config(repetitions))

    def test_genuine_pending_stops_after_one_run(self):
        backend = SequenceBackend(response('보류'))
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['analysis']['decision']), ('ok', '보류'))
        self.assertEqual((run['model_calls'], run['decision_gate']), (1, {
            'configured_repetitions': 3, 'completed_repetitions': 1,
            'outcome': 'early_pending', 'decisions': ['보류'],
        }))

    def test_three_identical_normal_signatures_are_accepted(self):
        backend = SequenceBackend(*[response('정상')] * 3)
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['analysis']['decision']), ('ok', '정상'))
        self.assertEqual((run['model_calls'], run['decision_gate']['outcome']), (3, 'accepted'))

    def test_three_identical_bola_signatures_are_accepted(self):
        backend = SequenceBackend(*[response('BOLA')] * 3)
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['analysis']['decision']), ('ok', 'BOLA'))
        self.assertEqual((run['model_calls'], run['decision_gate']['outcome']), (3, 'accepted'))

    def test_same_decision_with_different_basis_is_held(self):
        backend = SequenceBackend(response('정상'), changed_authorization_ref(), response('정상'))
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                         ('skipped', 'decision_disagreement', None))
        self.assertEqual(run['decision_gate']['outcome'], 'disagreement')

    def test_two_to_one_decision_split_is_held(self):
        backend = SequenceBackend(response('BOLA'), response('BOLA'), response('정상'))
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                         ('skipped', 'decision_disagreement', None))
        self.assertEqual((run['decision_gate']['outcome'], run['decision_gate']['decisions']),
                         ('disagreement', ['BOLA', 'BOLA', '정상']))

    def test_reference_order_does_not_change_signature(self):
        first = json.loads(changed_authorization_ref())
        second = json.loads(changed_authorization_ref(reverse=True))
        self.assertEqual(analysis_signature(first), analysis_signature(second))
        backend = SequenceBackend(json.dumps(first, ensure_ascii=False), json.dumps(second, ensure_ascii=False),
                                  json.dumps(first, ensure_ascii=False))
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['decision_gate']['outcome']), ('ok', 'accepted'))

    def test_explanation_and_confidence_variation_do_not_break_consensus(self):
        values = []
        for confidence, suffix in ((0.4, '첫 해석'), (0.7, '둘째 해석'), (0.9, '셋째 해석')):
            value = json.loads(response('정상'))
            value['confidence'] = confidence
            value['evidence'][0]['reason'] += ' ' + suffix
            values.append(json.dumps(value, ensure_ascii=False))
        run = self.run_model(SequenceBackend(*values))
        self.assertEqual((run['result']['status'], run['decision_gate']['outcome']), ('ok', 'accepted'))

    def test_later_model_error_is_not_rewritten_as_pending(self):
        backend = SequenceBackend(response('정상'), ModelUnavailable(code='model_error'))
        run = self.run_model(backend)
        self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                         ('unavailable', 'model_error', None))
        self.assertEqual((run['model_calls'], run['decision_gate']['outcome'],
                          run['decision_gate']['decisions']), (2, 'execution_failure', ['정상']))

    def test_initial_model_error_is_not_a_pending_vote(self):
        run = self.run_model(SequenceBackend(ModelUnavailable(code='model_error')))
        self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                         ('unavailable', 'model_error', None))
        self.assertEqual((run['model_calls'], run['decision_gate']['completed_repetitions'],
                          run['decision_gate']['decisions']), (1, 0, []))

    def test_invalid_json_is_not_a_pending_vote(self):
        run = self.run_model(SequenceBackend('{'))
        self.assertEqual((run['result']['status'], run['result']['error_code'], run['result']['analysis']),
                         ('error', 'invalid_stage2_json', None))
        self.assertEqual(run['decision_gate']['outcome'], 'execution_failure')

    def test_single_repetition_keeps_legacy_call_count(self):
        run = self.run_model(SequenceBackend(response('정상')), repetitions=1)
        self.assertEqual((run['model_calls'], run['result']['analysis']['decision'],
                          run['decision_gate']['outcome']), (1, '정상', 'single'))

    def test_gold_and_raw_fields_never_enter_any_repeated_prompt(self):
        first = deepcopy(FIRST)
        first.update(gold_label='SECRET-GOLD', expected_label='SECRET-EXPECTED',
                     actor='SECRET-ACTOR', response={'owner': 'SECRET-OWNER'})
        prepared = prepare_input(first, evidence=SOURCES)
        backend = SequenceBackend(*[response('정상')] * 3)
        run = analyze_stage2(prepared, backend=backend, config=config())
        self.assertEqual(run['decision_gate']['outcome'], 'accepted')
        prompts = json.dumps(backend.calls, ensure_ascii=False)
        for marker in ('SECRET-GOLD', 'SECRET-EXPECTED', 'SECRET-ACTOR', 'SECRET-OWNER'):
            self.assertNotIn(marker, prompts)


if __name__ == '__main__':
    unittest.main()
