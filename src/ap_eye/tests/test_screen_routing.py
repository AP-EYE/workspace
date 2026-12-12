"""#312 request screening in routing: prefilter drop, ML-then-Jev branch, window counts, per-event screening."""
import json
import unittest
from unittest.mock import MagicMock, patch

from ap_eye.model.routing import route_first_stage, sequential_first_stage
from ap_eye.model.stage2 import catalog, input_facts, jev_evidence, prepare_routed_input
from ap_eye.model.stage2_generation import fact_analysis
from ap_eye.ops.live_analysis import window_screen
from ap_eye.ops.operations import screen_event
from ap_eye.ops.stage2_jobs import routing_inputs
from ap_eye.screening.jev import Projection
from ap_eye.screening.prefilter import Prefilter

CLEAR = {'status': 'ok', 'alert': False}
HIT = {'status': 'ok', 'alert': True}
ML_HIT = {'status': 'ok', 'anomalous': True, 'score': 2.0, 'threshold': 1.0}
ML_CLEAR = {'status': 'ok', 'anomalous': False, 'score': 0.1, 'threshold': 1.0}
ML_MISMATCH = {'status': 'unavailable', 'reason': 'api_mismatch'}
DROPPED, KEPT, NORMAL = ({'prefilter_passed': 0, 'jev_kept': 0}, {'prefilter_passed': 2, 'jev_kept': 1},
                         {'prefilter_passed': 2, 'jev_kept': 0})


def route(rule, ml, screen):
    result = route_first_stage(rule, ml, screen=screen)
    return result['state'], result['reason']


class RoutingTests(unittest.TestCase):
    def test_without_screen_unchanged(self):
        self.assertEqual(route(CLEAR, ML_HIT, None), ('suspect', 'ml_hit'))
        self.assertEqual(route(CLEAR, ML_MISMATCH, None), ('insufficient', 'ml_unusable'))
        self.assertNotIn('screen', route_first_stage(CLEAR, ML_HIT))

    def test_prefilter_drop_skips_ml(self):
        run_ml = MagicMock()
        ml, result = sequential_first_stage(CLEAR, run_ml, screen=DROPPED)
        run_ml.assert_not_called()
        self.assertEqual((result['state'], result['reason'], result['ml_state']), ('no_signal', 'prefilter_drop', 'not_run'))
        self.assertEqual(ml['reason'], 'prefilter_drop')

    def test_ml_then_jev(self):
        self.assertEqual(route(CLEAR, ML_HIT, KEPT), ('suspect', 'jev_kept'))
        self.assertEqual(route(CLEAR, ML_HIT, NORMAL), ('no_signal', 'jev_normal'))
        self.assertEqual(route(CLEAR, ML_MISMATCH, KEPT), ('suspect', 'jev_kept'))  # unusable ML defers to Jev
        self.assertEqual(route(CLEAR, ML_MISMATCH, NORMAL), ('no_signal', 'jev_normal'))
        self.assertEqual(route(CLEAR, ML_CLEAR, KEPT), ('no_signal', 'both_clear'))
        self.assertEqual(route_first_stage(CLEAR, ML_HIT, screen=KEPT)['screen'],
                         {'state': 'kept', 'prefilter_passed': 2, 'jev_kept': 1})

    def test_rule_branch_first(self):
        self.assertEqual(route(HIT, None, DROPPED), ('suspect', 'rule_hit'))
        # unusable rule (API outside the ownership config) defers to prefilter / Jev when screening is on
        self.assertEqual(route({'status': 'error'}, ML_HIT, KEPT), ('suspect', 'jev_kept'))
        self.assertEqual(route({'status': 'error'}, ML_HIT, NORMAL), ('no_signal', 'jev_normal'))
        self.assertEqual(route({'status': 'error'}, ML_HIT, DROPPED), ('no_signal', 'prefilter_drop'))
        self.assertEqual(route({'status': 'error'}, ML_HIT, None), ('insufficient', 'rule_unusable'))

    def test_malformed_screen_is_ignored(self):
        for screen in ({'prefilter_passed': -1, 'jev_kept': 0}, {'prefilter_passed': True, 'jev_kept': 0}, []):
            self.assertEqual(route(CLEAR, ML_HIT, screen), ('suspect', 'ml_hit'))

    def test_stage2_recomputes_with_stored_screen(self):
        payload = {'rule_result': CLEAR, 'ml_result': ML_HIT, 'screen': NORMAL}
        self.assertEqual(routing_inputs(payload)[2]['reason'], 'jev_normal')


def stored(second, **keys):
    return {'timestamp': f'2026-12-05T00:00:{second:02d}+00:00', **keys}


class WindowScreenTests(unittest.TestCase):
    START = '2026-12-05T00:00:00+00:00'

    def test_counts(self):
        self.assertIsNone(window_screen([stored(1), stored(2)], self.START, 60))
        events = [stored(1, prefilter='non_2xx'), stored(2, prefilter='pass', jev='normal'),
                  stored(3, prefilter='pass', jev='normal', owner_is_other=1), stored(4, prefilter='pass', jev='error'),
                  stored(5)]  # stored before screening was configured: passed, kept
        self.assertEqual(window_screen(events, self.START, 60), {'prefilter_passed': 4, 'jev_kept': 3})
        self.assertEqual(window_screen([stored(1, prefilter='non_2xx')], self.START, 60),
                         {'prefilter_passed': 0, 'jev_kept': 0})

    def test_other_window_excluded(self):
        events = [stored(1, prefilter='non_2xx'), {'timestamp': '2026-12-05T00:01:01+00:00', 'prefilter': 'pass'}]
        self.assertEqual(window_screen(events, self.START, 60)['prefilter_passed'], 0)


def raw(method='GET', status=200, path='/api/orders/7', content=None, time='t'):
    return {'method': method, 'status': status, 'path': path, 'time': time, 'actor': 'hmac:a', 'query': '',
            'response': {'logged': 'full', 'content': content if content is not None else {'order': {'user_id': 2}}}}


class ScreenEventTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.screen.return_value = {'choice': 'suspect',
                                           'probabilities': {'normal': 0.1, 'suspect': 0.81234, 'insufficient': 0.08766}}
        policy = MagicMock()
        policy.policy_for.return_value = {'rule': 'owner_only', 'owner_location': 'x'}
        self.screening = {'prefilter': Prefilter({'self': ['/api/profile']}), 'jev': (policy, self.client),
                          'projection': Projection(b'k' * 32), 'users': {'A': 'user-1'}, 'history': {}}
        self.pending = {}

    def test_drop_does_not_call_jev(self):
        row = {'actor': 'A'}
        screen_event(row, raw(status=403), self.screening, self.pending)
        self.assertEqual(row, {'actor': 'A', 'prefilter': 'non_2xx'})
        self.assertFalse(self.pending)
        self.client.screen.assert_not_called()

    def test_conditional_self_uses_causal_owner_match(self):
        self.screening['prefilter'] = Prefilter({'self_if_owner_matches': ['/api/cart']})
        own = {'actor': 'A', 'owner_is_other': 0}
        screen_event(own, raw(path='/api/cart'), self.screening, self.pending)
        self.assertEqual(own['prefilter'], 'public_or_self')
        self.assertFalse(self.pending)

        foreign = {'actor': 'A', 'owner_is_other': 1}
        screen_event(foreign, raw(path='/api/cart'), self.screening, self.pending)
        self.assertEqual(foreign['prefilter'], 'pass')
        self.assertIn(id(foreign), self.pending)

        unknown = {'actor': 'A', 'owner_is_other': -1}
        screen_event(unknown, raw(path='/api/cart'), self.screening, self.pending)
        self.assertEqual(unknown['prefilter'], 'pass')
        self.assertIn(id(unknown), self.pending)

    def test_pass_calls_jev_with_history_and_requester(self):
        for i in range(4):
            screen_event({'actor': 'A'}, raw(path='/api/profile', time=f't{i}'), self.screening, self.pending)
        row = {'actor': 'A'}
        screen_event(row, raw(), self.screening, self.pending)
        self.client.screen.assert_not_called()
        self.screening['users']['A'] = 'later-user'
        screen_event({'actor': 'A'}, raw(path='/api/profile', time='later'), self.screening, self.pending)
        self.pending.pop(id(row))()
        self.assertEqual((row['prefilter'], row['jev']), ('pass', 'suspect'))
        self.assertEqual((row['jev_p']['suspect'], row['jev_rule']), (0.812, 'owner_only'))
        state = self.client.screen.call_args[0][0]['state']
        self.assertEqual([h['timestamp'] for h in state['previous_requests_same_run']], ['t1', 't2', 't3'])
        self.assertEqual(state['ownership']['requester_identity'], self.screening['projection'].ref('user-1'))
        self.assertEqual(len(self.screening['history']['A']), 3)

    def test_failures_and_methods(self):
        self.client.screen.side_effect = RuntimeError('budget')
        row = {'actor': 'A'}
        screen_event(row, raw(), self.screening, self.pending)
        self.pending.pop(id(row))()
        self.assertEqual(row['jev'], 'error')
        row = {'actor': 'A'}
        screen_event(row, raw(method='POST'), self.screening, self.pending)
        self.assertEqual(row, {'actor': 'A', 'prefilter': 'not_read'})  # read BOLA scope
        self.screening['prefilter'] = None
        row = {'actor': 'A'}
        screen_event(row, raw(method='POST'), self.screening, self.pending)
        self.assertEqual(row['jev'], 'not_run')
        self.screening['jev'] = None
        row = {'actor': 'A'}
        screen_event(row, raw(), self.screening, self.pending)
        self.assertEqual(row, {'actor': 'A', 'prefilter': 'pass'})


class JevEvidenceTests(unittest.TestCase):
    P = {'normal': 0.1, 'suspect': 0.8, 'insufficient': 0.1}

    def test_reviewed_policy_is_still_only_observation(self):
        item = jev_evidence({'anchor_jev': {'choice': 'suspect', 'probabilities': self.P, 'rule': 'owner_only: x'}})
        self.assertEqual((item['ref'], item['kind'], item['source_ref']), ('ev:jev:1', 'observation', 'first-stage-jev'))
        text = json.loads(item['text'])
        self.assertEqual((text['choice'], text['policy'], text['probabilities']['suspect']), ('suspect', 'owner_only: x', 0.8))

    def test_without_policy_only_observation(self):
        item = jev_evidence({'anchor_jev': {'choice': 'suspect', 'probabilities': None, 'rule': None}})
        self.assertEqual(item['kind'], 'observation')
        self.assertNotIn('probabilities', json.loads(item['text']))
        bad_rule = jev_evidence({'anchor_jev': {'choice': 'normal', 'rule': 'a\nb'}})  # control chars: not copied
        self.assertEqual((bad_rule['kind'], json.loads(bad_rule['text'])['policy'][:11]), ('observation', 'not defined'))

    def test_invalid_answers_add_nothing(self):
        for screen in (None, {}, {'anchor_jev': {'choice': 'error'}}, {'anchor_jev': 'suspect'}, NORMAL):
            self.assertIsNone(jev_evidence(screen))
        bad_p = jev_evidence({'anchor_jev': {'choice': 'suspect', 'probabilities': {'suspect': 2.0}}})
        self.assertNotIn('probabilities', json.loads(bad_p['text']))

    def test_routed_input_carries_it(self):
        screen = {**KEPT, 'anchor_jev': {'choice': 'suspect', 'probabilities': self.P, 'rule': 'owner_only: x'}}
        route = route_first_stage(CLEAR, ML_MISMATCH, screen=screen)
        prepared = prepare_routed_input(CLEAR, ML_MISMATCH, route, screen=screen)
        self.assertEqual(prepared['first_stage_state'], 'suspect')
        self.assertIn('ev:jev:1', [item['ref'] for item in prepared['evidence']])
        self.assertNotIn('ev:jev:1', [item['ref'] for item in prepare_routed_input(CLEAR, ML_MISMATCH, route)['evidence']])


class JevFactTests(unittest.TestCase):
    """Jev answers vary between identical calls: a Jev suspect never becomes a fact and is never cited by one."""
    CONFIRMED = {'identity': 'confirmed', 'access': 'returned'}

    def test_jev_never_decides(self):
        jev = jev_evidence({'anchor_jev': {'choice': 'suspect', 'rule': 'owner_only: x'}})
        prepared = {'evidence': [jev], 'session': {'events': [{'anchor': True, 'object': 'o1'}]}}
        with patch('ap_eye.model.stage2.session_facts', side_effect=lambda _: dict(self.CONFIRMED)):
            self.assertEqual(input_facts(prepared), self.CONFIRMED)
            self.assertIsNone(fact_analysis(input_facts(prepared), catalog(prepared)))
        owner = {**self.CONFIRMED, 'authorization': 'denied', 'object': 'confirmed'}
        refs = {'ev:jev:1': 'observation', **{f'ev:session:{k}': k for k in ('identity', 'object', 'authorization', 'access')}}
        decided = fact_analysis(owner, refs)
        self.assertEqual((decided['decision'], decided['basis']['authorization']['refs']), ('BOLA', ['ev:session:authorization']))


if __name__ == '__main__':
    unittest.main()
