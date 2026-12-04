"""Import evaluation persists the rule branch, ML branch and the server-derived route separately."""
from contextlib import nullcontext
import os
import unittest
from unittest.mock import patch

from ap_eye.ops import live_analysis
from ap_eye.tests.sample_rules import fixed_rules
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_first_stage_routing import ML_CLEAR, ML_HIT


_ML_MODE_PATCH = None


def setUpModule():
    # These tests exercise the explicit per-request mode (window compatibility is the default; see test_ml_mode_policy).
    # Restored in tearDownModule (not addModuleCleanup: pytest does not run module cleanups), so no other module sees it.
    global _ML_MODE_PATCH
    from unittest.mock import patch as _patch
    _ML_MODE_PATCH = _patch.dict(os.environ, {'AP_EYE_ML_MODE': 'request'})
    _ML_MODE_PATCH.start()


def tearDownModule():
    _ML_MODE_PATCH.stop()


SEMIF = {'status': 'ok', 'decision': 'suspect', 'alert': True, 'detail': {'numeric_guard_triggered': True}}
OWNER_SEMIF = {'status': 'ok', 'decision': 'suspect', 'alert': True,
               'detail': {'owner_rule_triggered': True}}


class Connection:
    def __init__(self):
        self.rows = []

    def transaction(self):
        return nullcontext()

    def execute(self, statement, args):
        self.rows.append((statement, args[2].obj))
        return self

    def fetchone(self):
        return {'id': 'saved'}


CLEAR_RULE = {'status': 'ok', 'alert': False, 'decision': 'normal', 'signals': {}}
REAL_EVALUATE = live_analysis.evaluate_events


def clear_rule_engine(*args, **kwargs):
    observed, _decision, used = REAL_EVALUATE(*args, **kwargs)
    return observed, dict(CLEAR_RULE), used


def evaluate(ml, *, rule_clear=False, selector='rules', min_valid_start=None, rule_engine=None, semif=SEMIF):
    batch = {**event_batch(), 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
             'min_valid_start': min_valid_start}
    conn = Connection()
    engine = rule_engine or (clear_rule_engine if rule_clear else REAL_EVALUATE)
    with patch.object(live_analysis, 'build_request_ml_result', return_value=ml) as ml_producer, \
            patch.object(live_analysis, 'evaluate_events', side_effect=engine), \
            patch.object(live_analysis, 'semif_result', return_value=(semif, batch['events'])), \
            patch.object(live_analysis, 'first_stage_selector', return_value=selector), \
            patch.object(live_analysis, 'enqueue') as enqueued:
        live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
    statement, payload = conn.rows[-1]
    enqueued.assert_called_once()
    evaluate.ml_calls = ml_producer.call_count
    return statement, payload, enqueued.call_args.args[2]


def rule_with(status, **fields):
    def engine(*args, **kwargs):
        observed, _decision, used = REAL_EVALUATE(*args, **kwargs)
        return observed, {'status': status, **fields}, used
    return engine


NOT_RUN_RULE_HIT = {'status': 'not_run', 'reason': 'rule_hit'}


class ImportRoutingTests(unittest.TestCase):
    def test_rule_hit_goes_straight_to_stage_two_without_running_ml(self):
        _, payload, queued = evaluate(ML_CLEAR)
        self.assertEqual(evaluate.ml_calls, 0)  # the ML producer is never called after a rule hit
        self.assertIs(payload['rule_result']['alert'], True)
        self.assertEqual(payload['rule_result'], payload['result'])
        self.assertEqual(payload['ml_result'], NOT_RUN_RULE_HIT)  # explicit, never a masquerading clear
        self.assertEqual((payload['routing']['state'], payload['routing']['reason'], payload['routing']['rule_state'],
                          payload['routing']['ml_state']), ('suspect', 'rule_hit', 'hit', 'not_run'))
        self.assertIs(payload['window_verified'], False)
        self.assertEqual(queued['routing'], payload['routing'])

    def test_rule_clear_runs_ml_once_and_ml_hit_is_suspect_but_keeps_the_rule_status(self):
        _, payload, _ = evaluate(ML_HIT, rule_clear=True)
        self.assertEqual(evaluate.ml_calls, 1)
        self.assertEqual((payload['result']['status'], payload['result']['alert']), ('ok', False))  # a valid clear stays clear
        self.assertEqual(payload['rule_result'], payload['result'])
        self.assertEqual(payload['ml_result'], ML_HIT)
        self.assertIs(payload['window_verified'], False)
        self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('suspect', 'ml_hit'))

    def test_clear_rule_and_clear_ml_without_a_watermark_are_no_signal_with_false_metadata(self):
        _, payload, queued = evaluate(ML_CLEAR, rule_clear=True)
        self.assertEqual(evaluate.ml_calls, 1)  # ML still runs after the valid rule clear
        self.assertEqual((payload['routing']['state'], payload['routing']['reason']),
                         ('no_signal', 'both_clear'))
        self.assertIs(payload['window_verified'], False)  # completeness is never faked
        self.assertIs(payload['routing']['window_verified'], False)
        self.assertEqual(payload['ml_result'], ML_CLEAR)
        self.assertEqual(payload['rule_result']['status'], 'ok')
        self.assertEqual(queued['routing'], payload['routing'])

    def test_unusable_ml_after_a_clear_rule_holds_instead_of_clearing(self):
        for ml in ({'status': 'error', 'error': 'boom'}, {'status': 'insufficient_data'}, None, {'status': 'weird'}):
            _, payload, _ = evaluate(ml, rule_clear=True)
            self.assertEqual(evaluate.ml_calls, 1)
            self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('insufficient', 'ml_unusable'))

    def test_unusable_rule_holds_without_running_ml_even_if_ml_would_hit(self):
        engines = {'error': rule_with('error', error='boom'), 'insufficient': rule_with('insufficient_data', alert=None),
                   'unavailable': rule_with('unavailable'), 'malformed': rule_with('ok', alert='false')}
        for name, engine in engines.items():
            with self.subTest(name):
                _, payload, _ = evaluate(ML_HIT, rule_engine=engine)
                self.assertEqual(evaluate.ml_calls, 0)
                self.assertEqual(payload['ml_result'], {'status': 'not_run', 'reason': 'rule_not_clear'})
                self.assertEqual((payload['routing']['state'], payload['routing']['reason'], payload['routing']['ml_state']),
                                 ('insufficient', 'rule_unusable', 'not_run'))

    def test_semif_selector_keeps_the_rule_branch_and_does_not_substitute_for_it(self):
        _, payload, _ = evaluate(ML_CLEAR, selector='semif')
        self.assertEqual(payload['result'], SEMIF)  # the displayed first stage stays the selected one
        self.assertNotEqual(payload['rule_result'], SEMIF)
        self.assertEqual(payload['rule_result']['status'], 'ok')
        self.assertEqual(payload['routing']['rule_state'], 'hit')
        self.assertEqual(evaluate.ml_calls, 0)  # SemIf's suspect never stands in for, or triggers, the rule/ML sequence
        self.assertEqual(payload['first_stage_selector'], 'semif')
        # An independent clear rule branch still lets ML run even though SemIf says suspect.
        _, payload, _ = evaluate(ML_CLEAR, selector='semif', rule_clear=True)
        self.assertEqual((evaluate.ml_calls, payload['result'], payload['routing']['state']), (1, SEMIF, 'no_signal'))

    def test_semif_owner_hit_goes_to_stage_two_without_running_ml(self):
        _, payload, queued = evaluate(ML_CLEAR, selector='semif', rule_clear=True, semif=OWNER_SEMIF)
        self.assertEqual(payload['result'], OWNER_SEMIF)
        self.assertIs(payload['rule_result']['alert'], False)
        self.assertEqual(evaluate.ml_calls, 0)
        self.assertEqual(payload['ml_result'], {'status': 'not_run', 'reason': 'semif_owner_hit'})
        self.assertEqual((payload['routing']['state'], payload['routing']['reason'], payload['routing']['rule_state'],
                          payload['routing']['ml_state']), ('suspect', 'semif_owner_hit', 'clear', 'not_run'))
        self.assertEqual(payload['routing']['version'], 'ap-eye.first-stage-routing/3')
        self.assertEqual(queued['routing'], payload['routing'])

    def test_changed_rule_ml_or_route_revises_the_saved_record(self):
        statement, _, _ = evaluate(ML_CLEAR)
        for column in ("'rule_result'", "'routing'", "'ml_result'", "'window_verified'"):
            self.assertIn(f"payload->{column} IS DISTINCT FROM", statement)


class OwnerRuleRetentionTests(unittest.TestCase):
    """The /2 ``owner_is_other`` feature does not replace the owner rule: the rule -> request-ML order is unchanged and
    the rule is NOT removed to raise ML invocation counts (owner-aware ML is not a learned replacement for it)."""

    def values(self, ratio):
        return {'values': {'owner_other_ratio': ratio}, 'support': {'owner_other_ratio': 1}}

    def test_owner_rule_still_flags_another_users_object_on_its_own(self):
        self.assertTrue(live_analysis.owner_rule(self.values(1.0), [])['matched'])
        self.assertIsNone(live_analysis.owner_rule(self.values(0.0), []))
        self.assertIsNone(live_analysis.owner_rule(self.values(-1), []))  # unknown ownership is never a hit

    def test_a_rule_hit_still_never_invokes_request_ml_and_a_clear_invokes_it_once(self):
        evaluate(ML_CLEAR)
        self.assertEqual(0, evaluate.ml_calls)
        evaluate(ML_CLEAR, rule_clear=True)
        self.assertEqual(1, evaluate.ml_calls)


if __name__ == '__main__':
    unittest.main()
