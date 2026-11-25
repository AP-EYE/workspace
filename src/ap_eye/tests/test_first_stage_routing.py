"""Rule OR ML routing into the 2nd-stage LLM: pure, server-derived, strict (no model or DB needed)."""
import unittest

from ap_eye.model.routing import ROUTING_VERSION, route_first_stage

RULE_HIT = {'status': 'ok', 'alert': True, 'decision': 'suspect',
            'signals': {'many_objects': {'matched': True, 'observed': {'distinct_ids': 20}, 'limits': {'distinct_ids': 6}}}}
RULE_CLEAR = {'status': 'ok', 'alert': False, 'decision': 'normal', 'signals': {}}
RULE_CLEAR_ALERT_ONLY = {'status': 'ok', 'alert': False}
ML_HIT = {'analyzer': 'ml_screening', 'version': '1', 'status': 'ok', 'anomalous': True, 'score': 0.9, 'threshold': 0.5,
          'error': None, 'detail': {'detector_name': 'iforest'}}
ML_CLEAR = {**ML_HIT, 'anomalous': False, 'score': 0.1}


def state(rule, ml, **kw):
    return route_first_stage(rule, ml, **kw)


class RoutingTests(unittest.TestCase):
    def test_rule_hit_or_ml_hit_is_suspect_and_both_branches_are_reported(self):
        for rule, ml, reason in ((RULE_HIT, ML_CLEAR, 'rule_hit'), (RULE_CLEAR, ML_HIT, 'ml_hit'),
                                 (RULE_HIT, ML_HIT, 'rule_and_ml_hit')):
            route = state(rule, ml, window_verified=True)
            self.assertEqual((route['state'], route['reason'], route['version']), ('suspect', reason, ROUTING_VERSION))
        self.assertEqual((route['rule_state'], route['ml_state']), ('hit', 'hit'))

    def test_a_hit_wins_even_when_the_other_branch_is_unusable(self):
        for other in (None, {'status': 'error', 'error': 'x'}, 'junk', {'status': 'ok', 'anomalous': 'false'}):
            self.assertEqual(state(RULE_HIT, other)['state'], 'suspect')
            self.assertEqual(state(RULE_CLEAR, other if isinstance(other, dict) else None)['state'], 'insufficient')

    def test_two_valid_explicit_clears_are_no_signal_with_or_without_a_verified_window(self):
        for rule in (RULE_CLEAR, RULE_CLEAR_ALERT_ONLY):
            for kwargs in ({}, {'window_verified': True}, {'window_verified': False}):
                route = state(rule, ML_CLEAR, **kwargs)
                self.assertEqual((route['state'], route['reason']), ('no_signal', 'both_clear'), kwargs)

    def test_missing_complete_window_watermark_is_preserved_never_faked(self):
        route = state(RULE_CLEAR, ML_CLEAR)
        self.assertEqual((route['state'], route['reason'], route['window_verified']), ('no_signal', 'both_clear', False))
        self.assertIs(state(RULE_CLEAR, ML_CLEAR, window_verified=True)['window_verified'], True)
        self.assertIs(state(RULE_CLEAR, ML_CLEAR, window_verified=1)['window_verified'], False)  # only literal True
        self.assertIs(state(RULE_HIT, ML_CLEAR)['window_verified'], False)

    def test_unsupported_missing_or_malformed_branches_are_held_not_cleared(self):
        bad_ml = (None, {}, 'ok', [], {'status': 'insufficient_data'}, {'status': 'error', 'error': 'boom'},
                  {'status': 'unavailable'}, {'status': 'disabled'}, {'status': 'weird'},
                  {**ML_CLEAR, 'status': 'OK'}, {**ML_CLEAR, 'anomalous': None}, {**ML_CLEAR, 'anomalous': 0},
                  {**ML_CLEAR, 'anomalous': 'false'}, {**ML_CLEAR, 'score': float('nan')},
                  {**ML_CLEAR, 'threshold': None}, {**ML_CLEAR, 'score': True}, {**ML_CLEAR, 'score': float('inf')})
        for ml, verified in ((ml, verified) for ml in bad_ml for verified in (True, False)):
            route = state(RULE_CLEAR, ml, window_verified=verified)
            self.assertEqual((route['state'], route['reason']), ('insufficient', 'branch_unusable'), ml)
            self.assertNotEqual(route['ml_state'], 'clear')
        bad_rule = (None, {}, 'ok', {'status': 'error'}, {'status': 'unavailable'}, {'status': 'disabled'},
                    {'status': 'insufficient_data', 'alert': None}, {'status': 'ok'}, {'status': 'ok', 'alert': None},
                    {'status': 'ok', 'alert': 'false'}, {'status': 'ok', 'alert': 0},
                    {'status': 'ok', 'decision': 'maybe'}, {'status': 'ok', 'decision': 'normal', 'alert': True})
        for rule, verified in ((rule, verified) for rule in bad_rule for verified in (True, False)):
            route = state(rule, ML_CLEAR, window_verified=verified)
            self.assertEqual((route['state'], route['reason']), ('insufficient', 'branch_unusable'), rule)
            self.assertNotEqual(route['rule_state'], 'clear')

    def test_inputs_are_not_mutated_and_provenance_states_are_named(self):
        before = (dict(RULE_HIT), dict(ML_CLEAR))
        route = state(RULE_HIT, ML_CLEAR)
        self.assertEqual((RULE_HIT, ML_CLEAR), before)
        self.assertEqual((route['rule_state'], route['ml_state']), ('hit', 'clear'))
        self.assertEqual(state(RULE_CLEAR, {'status': 'error'})['ml_state'], 'error')
        self.assertEqual(state({'status': 'disabled'}, None)['rule_state'], 'disabled')
        self.assertEqual(state(None, None)['ml_state'], 'absent')


if __name__ == '__main__':
    unittest.main()
