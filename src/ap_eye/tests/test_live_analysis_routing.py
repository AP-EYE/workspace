"""Import evaluation persists the rule branch, ML branch and the server-derived route separately."""
from contextlib import nullcontext
import unittest
from unittest.mock import patch

from ap_eye.ops import live_analysis
from ap_eye.tests.sample_rules import fixed_rules
from ap_eye.tests.test_default_analyzer import event_batch
from ap_eye.tests.test_first_stage_routing import ML_CLEAR, ML_HIT

SEMIF = {'status': 'ok', 'decision': 'suspect', 'alert': True, 'detail': {'numeric_guard_triggered': True}}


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


def evaluate(ml, *, rule_clear=False, selector='rules', min_valid_start=None):
    batch = {**event_batch(), 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
             'min_valid_start': min_valid_start}
    conn = Connection()
    engine = clear_rule_engine if rule_clear else REAL_EVALUATE
    with patch.object(live_analysis, 'build_ml_result', return_value=ml),             patch.object(live_analysis, 'evaluate_events', side_effect=engine), \
            patch.object(live_analysis, 'semif_result', return_value=(SEMIF, batch['events'])), \
            patch.object(live_analysis, 'first_stage_selector', return_value=selector), \
            patch.object(live_analysis, 'enqueue') as enqueued:
        live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
    statement, payload = conn.rows[-1]
    enqueued.assert_called_once()
    return statement, payload, enqueued.call_args.args[2]


class ImportRoutingTests(unittest.TestCase):
    def test_rule_hit_and_ml_clear_persists_both_branches_and_a_suspect_route(self):
        _, payload, queued = evaluate(ML_CLEAR)
        self.assertIs(payload['rule_result']['alert'], True)
        self.assertEqual(payload['rule_result'], payload['result'])
        self.assertEqual(payload['ml_result'], ML_CLEAR)  # the actual ML output is never rewritten
        self.assertEqual((payload['routing']['state'], payload['routing']['rule_state'], payload['routing']['ml_state']),
                         ('suspect', 'hit', 'clear'))
        self.assertIs(payload['window_verified'], False)
        self.assertEqual(queued['routing'], payload['routing'])

    def test_ml_hit_with_a_clear_rule_is_a_suspect_route_but_keeps_the_rule_status(self):
        _, payload, _ = evaluate(ML_HIT, rule_clear=True)
        self.assertEqual((payload['result']['status'], payload['result']['alert']), ('ok', False))  # a valid clear stays clear
        self.assertEqual(payload['rule_result'], payload['result'])
        self.assertIs(payload['window_verified'], False)
        self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('suspect', 'ml_hit'))

    def test_clear_rule_and_clear_ml_without_a_watermark_route_to_no_signal_and_keep_the_false_metadata(self):
        _, payload, queued = evaluate(ML_CLEAR, rule_clear=True)
        self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('no_signal', 'both_clear'))
        self.assertIs(payload['window_verified'], False)  # completeness is never faked
        self.assertIs(payload['routing']['window_verified'], False)
        self.assertEqual(payload['ml_result'], ML_CLEAR)
        self.assertEqual(payload['rule_result']['status'], 'ok')
        self.assertEqual(queued['routing'], payload['routing'])

    def test_unusable_ml_holds_instead_of_clearing(self):
        for ml in ({'status': 'error', 'error': 'boom'}, {'status': 'insufficient_data'}, None, {'status': 'weird'}):
            _, payload, _ = evaluate(ml)
            self.assertEqual(payload['routing']['ml_state'] in ('hit', 'clear'), False)
            self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('suspect', 'rule_hit'))
        for ml in ({'status': 'error', 'error': 'boom'}, {'status': 'insufficient_data'}, None, {'status': 'weird'}):
            _, payload, _ = evaluate(ml, rule_clear=True)
            self.assertEqual((payload['routing']['state'], payload['routing']['reason']), ('insufficient', 'branch_unusable'))

    def test_semif_selector_keeps_the_rule_branch_and_does_not_substitute_for_it(self):
        _, payload, _ = evaluate(ML_CLEAR, selector='semif')
        self.assertEqual(payload['result'], SEMIF)  # the displayed first stage stays the selected one
        self.assertNotEqual(payload['rule_result'], SEMIF)
        self.assertEqual(payload['rule_result']['status'], 'ok')
        self.assertEqual(payload['routing']['rule_state'], 'hit')
        self.assertEqual(payload['first_stage_selector'], 'semif')

    def test_changed_rule_ml_or_route_revises_the_saved_record(self):
        statement, _, _ = evaluate(ML_CLEAR)
        for column in ("'rule_result'", "'routing'", "'ml_result'", "'window_verified'"):
            self.assertIn(f"payload->{column} IS DISTINCT FROM", statement)


if __name__ == '__main__':
    unittest.main()
