"""Sequential rule-then-ML routing into the 2nd-stage LLM: pure, server-derived, strict (no model or DB needed)."""
import unittest

from ap_eye.model.routing import ROUTING_VERSION, route_first_stage, sequential_first_stage

RULE_HIT = {'status': 'ok', 'alert': True, 'decision': 'suspect',
            'signals': {'many_objects': {'matched': True, 'observed': {'distinct_ids': 20}, 'limits': {'distinct_ids': 6}}}}
RULE_CLEAR = {'status': 'ok', 'alert': False, 'decision': 'normal', 'signals': {}}
RULE_CLEAR_ALERT_ONLY = {'status': 'ok', 'alert': False}
ML_HIT = {'analyzer': 'ml_screening', 'version': '1', 'status': 'ok', 'anomalous': True, 'score': 0.9, 'threshold': 0.5,
          'error': None, 'detail': {'detector_name': 'iforest'}}
ML_CLEAR = {**ML_HIT, 'anomalous': False, 'score': 0.1}


def state(rule, ml, **kw):
    return route_first_stage(rule, ml, **kw)


NOT_RUN = {'status': 'not_run', 'reason': 'rule_hit'}


class RoutingTests(unittest.TestCase):
    def test_a_valid_rule_hit_is_suspect_and_ml_is_reported_not_run_whatever_ml_says(self):
        for ml in (None, NOT_RUN, ML_CLEAR, {'status': 'error', 'error': 'x'}, 'junk'):
            route = state(RULE_HIT, ml, window_verified=True)
            self.assertEqual((route['state'], route['reason'], route['version']), ('suspect', 'rule_hit', ROUTING_VERSION))
            self.assertEqual((route['rule_state'], route['ml_state']), ('hit', 'not_run'), ml)

    def test_rule_clear_then_ml_hit_is_suspect_by_ml(self):
        route = state(RULE_CLEAR, ML_HIT)
        self.assertEqual((route['state'], route['reason'], route['rule_state'], route['ml_state']),
                         ('suspect', 'ml_hit', 'clear', 'hit'))

    def test_rule_clear_and_ml_clear_is_no_signal_regardless_of_verification(self):
        for rule in (RULE_CLEAR, RULE_CLEAR_ALERT_ONLY):
            route = state(rule, ML_CLEAR, window_verified=True)
            self.assertEqual((route['state'], route['reason']), ('no_signal', 'both_clear'))
            for kwargs in ({}, {'window_verified': False}, {'window_verified': 1}):
                route = state(rule, ML_CLEAR, **kwargs)
                self.assertEqual((route['state'], route['reason']), ('no_signal', 'both_clear'), kwargs)

    def test_missing_complete_window_watermark_is_preserved_never_faked(self):
        route = state(RULE_CLEAR, ML_CLEAR)
        self.assertEqual((route['state'], route['reason'], route['window_verified']),
                         ('no_signal', 'both_clear', False))
        self.assertIs(state(RULE_CLEAR, ML_CLEAR, window_verified=True)['window_verified'], True)
        self.assertIs(state(RULE_CLEAR, ML_CLEAR, window_verified=1)['window_verified'], False)  # only literal True
        self.assertIs(state(RULE_HIT, None)['window_verified'], False)

    def test_an_unusable_rule_is_held_and_never_rescued_by_an_ml_hit(self):
        bad_rule = (None, {}, 'ok', {'status': 'error'}, {'status': 'unavailable'}, {'status': 'disabled'},
                    {'status': 'insufficient_data', 'alert': None}, {'status': 'insufficient_baseline'},
                    {'status': 'ok'}, {'status': 'ok', 'alert': None}, {'status': 'ok', 'alert': 'false'},
                    {'status': 'ok', 'alert': 0}, {'status': 'ok', 'decision': 'maybe'},
                    {'status': 'ok', 'decision': 'normal', 'alert': True})
        for rule, ml in ((rule, ml) for rule in bad_rule for ml in (None, NOT_RUN, ML_CLEAR, ML_HIT)):
            route = state(rule, ml)
            self.assertEqual((route['state'], route['reason']), ('insufficient', 'rule_unusable'), (rule, ml))
            self.assertNotIn(route['rule_state'], ('clear', 'hit'))
            self.assertNotEqual(route['ml_state'], 'hit')  # an ML hit is not trusted after a failed rule

    def test_rule_clear_with_an_unusable_ml_is_held_not_cleared(self):
        bad_ml = (None, NOT_RUN, {}, 'ok', [], {'status': 'insufficient_data'}, {'status': 'error', 'error': 'boom'},
                  {'status': 'unavailable'}, {'status': 'disabled'}, {'status': 'weird'},
                  {**ML_CLEAR, 'status': 'OK'}, {**ML_CLEAR, 'anomalous': None}, {**ML_CLEAR, 'anomalous': 0},
                  {**ML_CLEAR, 'anomalous': 'false'}, {**ML_CLEAR, 'score': float('nan')},
                  {**ML_CLEAR, 'threshold': None}, {**ML_CLEAR, 'score': True}, {**ML_CLEAR, 'score': float('inf')})
        for ml, verified in ((ml, verified) for ml in bad_ml for verified in (True, False)):
            route = state(RULE_CLEAR, ml, window_verified=verified)
            self.assertEqual((route['state'], route['reason']), ('insufficient', 'ml_unusable'), ml)
            self.assertNotIn(route['ml_state'], ('clear', 'hit'))

    def test_inputs_are_not_mutated_and_provenance_states_are_named(self):
        before = (dict(RULE_HIT), dict(ML_CLEAR))
        route = state(RULE_CLEAR, ML_CLEAR)
        self.assertEqual((RULE_HIT, ML_CLEAR), before)
        self.assertEqual((route['rule_state'], route['ml_state']), ('clear', 'clear'))
        self.assertEqual(state(RULE_CLEAR, {'status': 'error'})['ml_state'], 'error')
        self.assertEqual(state({'status': 'disabled'}, None)['rule_state'], 'disabled')
        self.assertEqual(state(RULE_CLEAR, None)['ml_state'], 'absent')
        self.assertEqual(state(RULE_CLEAR, NOT_RUN)['ml_state'], 'not_run')


class SequentialProducerTests(unittest.TestCase):
    """``sequential_first_stage`` is what every producer calls: ML runs only after a valid rule clear."""

    def run_it(self, rule, ml):
        calls = []

        def run_ml():
            calls.append(1)
            return ml
        result, route = sequential_first_stage(rule, run_ml)
        return result, route, len(calls)

    def test_rule_hit_keeps_priority_over_a_simultaneous_semif_owner_hit(self):
        ml, route = sequential_first_stage(RULE_HIT, lambda: ML_CLEAR, semif_owner_hit=True)
        self.assertEqual(ml, {'status': 'not_run', 'reason': 'rule_hit'})
        self.assertEqual((route['state'], route['reason'], route['rule_state'], route['ml_state']),
                         ('suspect', 'rule_hit', 'hit', 'not_run'))
        self.assertNotIn('semif_owner_hit', route)

    def test_rule_hit_short_circuits_ml_and_records_an_explicit_not_run(self):

        ml, route, calls = self.run_it(RULE_HIT, ML_HIT)
        self.assertEqual(calls, 0)
        self.assertEqual(ml, {'status': 'not_run', 'reason': 'rule_hit'})
        self.assertEqual((route['state'], route['reason'], route['ml_state']), ('suspect', 'rule_hit', 'not_run'))

    def test_unusable_rule_holds_without_running_ml(self):
        for rule in (None, {'status': 'error'}, {'status': 'insufficient_data'}, {'status': 'ok'}, 'junk'):
            ml, route, calls = self.run_it(rule, ML_HIT)
            self.assertEqual(calls, 0, rule)
            self.assertEqual((ml['status'], ml['reason']), ('not_run', 'rule_not_clear'))
            self.assertEqual((route['state'], route['reason']), ('insufficient', 'rule_unusable'))

    def test_rule_clear_runs_ml_exactly_once_and_keeps_its_output_unchanged(self):
        for ml_in, expected in ((ML_CLEAR, ('no_signal', 'both_clear')), (ML_HIT, ('suspect', 'ml_hit')),
                                ({'status': 'error', 'error': 'boom'}, ('insufficient', 'ml_unusable')),
                                (None, ('insufficient', 'ml_unusable'))):
            ml, route, calls = self.run_it(RULE_CLEAR, ml_in)
            self.assertEqual(calls, 1)
            self.assertEqual(ml, ml_in)
            self.assertEqual((route['state'], route['reason']), expected)


class RequestUnitV2PolicyTests(unittest.TestCase):
    """Mixed /2 request-unit aggregate through the routing table: any anomaly -> HIT, else any unscorable -> HELD,
    else CLEAR (unknown ownership alone never changes a valid clear and is never promoted to "verified")."""

    BASE = {'analyzer': 'pyod-request-screening', 'unit': 'request', 'request_count': 3,
            'detail': {'feature_schema': 'ap-eye.ml-request-features/2'}}

    def route(self, **fields):
        return route_first_stage(RULE_CLEAR, {**self.BASE, **fields})

    def test_any_anomaly_is_a_hit_even_beside_unscorable_requests(self):
        route = self.route(status='ok', anomalous=True, score=0.9, threshold=0.5, scored_count=2, unscorable_count=1)
        self.assertEqual((route['state'], route['reason']), ('suspect', 'ml_hit'))

    def test_unscorable_without_an_anomaly_is_held_never_clear(self):
        route = self.route(status='insufficient_data', reason='unscorable_requests', scored_count=2, unscorable_count=1,
                           held_reasons={'missing_feature': 1})
        self.assertEqual((route['state'], route['reason']), ('insufficient', 'ml_unusable'))

    def test_all_scored_clear_is_no_signal_even_when_every_owner_is_unknown(self):
        route = self.route(status='ok', anomalous=False, score=0.1, threshold=0.5, scored_count=3, unscorable_count=0,
                           coverage={'owner_unknown': 3, 'owner_known': 0, 'owner_other': 0})
        self.assertEqual((route['state'], route['reason']), ('no_signal', 'both_clear'))  # "no signal", not "owner verified"


if __name__ == '__main__':
    unittest.main()
