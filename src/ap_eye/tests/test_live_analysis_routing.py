"""Import evaluation persists the rule branch, ML branch and the server-derived route separately."""
from contextlib import nullcontext
from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch

from ap_eye.analyzers import behavior_rules
from ap_eye.ops import live_analysis, stage2_jobs
from ap_eye.screening import features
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


class AnalysisInputCompatibilityTests(unittest.TestCase):
    def test_utc_conversion_and_missing_timezone_errors(self):
        expected = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
        for parse, message in ((live_analysis._utc, 'window start needs a timezone'),
                               (features.stamp, 'timestamp needs timezone'),
                               (behavior_rules._time, 'timestamps must include a timezone')):
            with self.subTest(message=message):
                for text in ('2026-12-16T15:00:00Z', '2026-12-17T00:00:00+09:00'):
                    moment = parse(text)
                    self.assertEqual(expected, moment)
                    self.assertIs(moment.tzinfo, timezone.utc)
                with self.assertRaisesRegex(ValueError, message):
                    parse('2026-12-17T00:00:00')

    def test_persisted_digests_keep_escaping_and_signed_zero_rules(self):
        # Captured before #367 at 081d0ae. Only current jobs normalize signed zero for JSONB.
        value = {'result': {'note': '한글', 'scores': [-0.0, 2.5]}, 'batch_id': 'old'}
        for digest, expected in (
            (live_analysis._digest, '67dc974f4408970eb4ebfae3fb55f37c3c8d176bbb3cd024b12d9593ee8570f6'),
            (features.fingerprint, '5f9dc429373c9abd474a10a7d88c21b45790b73a0c40b594e05e6f72ea5bdb6a'),
            (stage2_jobs.digest, 'ae1778af84aac81f23b955ae02a4b0be9495dafa3057e0b2825ab2b6fa2a46e8'),
            (stage2_jobs.legacy_source_signature, '44f390bf080aef224082f861283d91bd9085cde60a2d381cae1b0566470f39a4'),
        ):
            with self.subTest(digest=digest.__name__):
                self.assertEqual(expected, digest(value))
                with self.assertRaises(ValueError):
                    digest({'result': float('nan')})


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
        self.assertIs(payload['window_complete'], True)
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


class OwnerOnlyPolicyAndInProgressOwnerTests(unittest.TestCase):
    """#301 review fixes: owner_only:true gate for semif owner escalation, public exception,
    policy reload on re-evaluation, and immediate in-progress owner observation helper."""

    @staticmethod
    def _batch(api_id, owner_is_other_values, *, start='2026-10-01T00:00:00Z'):
        from datetime import datetime, timedelta, timezone
        origin = datetime.fromisoformat(start.replace('Z', '+00:00')).astimezone(timezone.utc)
        events = []
        for idx, flag in enumerate(owner_is_other_values):
            when = (origin + timedelta(seconds=idx * 5)).isoformat().replace('+00:00', 'Z')
            events.append({'timestamp': when, 'api_id': api_id, 'actor': 'alice',
                           'record_id': f'obj-{idx}', 'status': 200, 'owner_is_other': flag})
        return {'events': events, 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
                'min_valid_start': None}

    def _run_import(self, batch, *, ownership_config=None, rule_clear=True, ml=ML_CLEAR, selector='semif'):
        from ap_eye.screening.ownership import Ownership
        from ap_eye.ops import stage2_jobs
        ownership = Ownership(ownership_config) if ownership_config is not None else None
        conn = Connection()
        engine = clear_rule_engine if rule_clear else REAL_EVALUATE
        with patch.object(live_analysis, 'load_ownership_from_env', return_value=ownership), \
                patch.object(live_analysis, 'build_request_ml_result', return_value=ml) as ml_producer, \
                patch.object(live_analysis, 'evaluate_events', side_effect=engine), \
                patch.object(live_analysis, 'first_stage_selector', return_value=selector), \
                patch.object(live_analysis, 'enqueue') as enqueued:
            live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
        payload = conn.rows[-1][1]
        _, _, rederived_route = stage2_jobs.routing_inputs(payload)
        return payload, rederived_route, ml_producer.call_count, enqueued

    def test_owner_only_matrix_self_cross_public_false_and_unconfigured(self):
        api = 'GET /api/users/{id}'
        protected = {'owners': {api: {'owner': '/user/id', 'owner_only': True}}}
        not_owner_only = {'owners': {api: {'owner': '/user/id', 'owner_only': False}}}
        omitted_flag = {'owners': {api: {'owner': '/user/id'}}}
        other_route = {'owners': {'GET /api/other/{id}': {'owner': '/user/id', 'owner_only': True}}}

        # 1) owner_only=True + cross-owner -> escalates via semif_owner_hit, ML skipped, stage2_jobs agrees.
        payload, rederived, ml_calls, _ = self._run_import(self._batch(api, [0, 1]), ownership_config=protected)
        self.assertIs(payload['result']['detail'].get('owner_rule_triggered'), True)
        self.assertEqual((payload['routing']['state'], payload['routing']['reason'], payload['routing']['ml_state']),
                         ('suspect', 'semif_owner_hit', 'not_run'))
        self.assertEqual(rederived, payload['routing'])
        self.assertEqual(ml_calls, 0)

        # 2) owner_only=True + self-only -> no owner hit.
        payload, rederived, ml_calls, _ = self._run_import(self._batch(api, [0, 0]), ownership_config=protected)
        self.assertFalse((payload['result'].get('detail') or {}).get('owner_rule_triggered', False))
        self.assertEqual(payload['routing']['reason'], 'both_clear')
        self.assertEqual(rederived, payload['routing'])
        self.assertEqual(ml_calls, 1)

        # 3) owner_only=True + public visibility exception (owner_is_other=-1) -> no owner hit.
        payload, rederived, ml_calls, _ = self._run_import(self._batch(api, [-1, -1]), ownership_config=protected)
        self.assertFalse((payload['result'].get('detail') or {}).get('owner_rule_triggered', False))
        self.assertEqual(payload['routing']['reason'], 'both_clear')
        self.assertEqual(rederived, payload['routing'])
        self.assertEqual(ml_calls, 1)

        # 4) owner_only=False / omitted / unconfigured route / no ownership config -> cross-owner never triggers owner escalation.
        for label, cfg in (('owner_only=False', not_owner_only), ('flag omitted', omitted_flag),
                           ('other route', other_route), ('no config', None)):
            with self.subTest(case=label):
                payload, rederived, ml_calls, _ = self._run_import(self._batch(api, [0, 1]), ownership_config=cfg)
                self.assertFalse((payload['result'].get('detail') or {}).get('owner_rule_triggered', False))
                self.assertNotEqual(payload['routing']['reason'], 'semif_owner_hit')
                self.assertEqual(rederived, payload['routing'])
                self.assertEqual(ml_calls, 1)

    def test_policy_change_re_evaluates_retained_batch_and_rule_hit_takes_priority(self):
        api = 'GET /api/users/{id}'
        batch = self._batch(api, [0, 1])
        off_cfg = {'owners': {api: {'owner': '/user/id', 'owner_only': False}}}
        on_cfg = {'owners': {api: {'owner': '/user/id', 'owner_only': True}}}
        p1, _, _, _ = self._run_import(batch, ownership_config=off_cfg)
        self.assertNotEqual(p1['routing']['reason'], 'semif_owner_hit')
        p2, _, _, _ = self._run_import(batch, ownership_config=on_cfg)
        self.assertEqual(p2['routing']['reason'], 'semif_owner_hit')
        # Rule hit always beats owner hit.
        hit_batch = self._batch(api, [1] * 20)
        p3, rederived, ml_calls, _ = self._run_import(hit_batch, ownership_config=on_cfg, rule_clear=False)
        self.assertEqual((p3['routing']['reason'], ml_calls), ('rule_hit', 0))
        self.assertEqual(rederived, p3['routing'])

    def test_in_progress_owner_observation_signals_immediately_without_running_semif_model(self):
        from datetime import datetime, timedelta, timezone
        api = 'GET /api/memo/{id}'
        start_dt = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
        now_dt = start_dt + timedelta(seconds=30)
        events = [
            {'timestamp': (start_dt + timedelta(seconds=5)).isoformat().replace('+00:00', 'Z'),
             'api_id': api, 'actor': 'alice', 'record_id': '1', 'status': 200, 'owner_is_other': 0},
            {'timestamp': (start_dt + timedelta(seconds=15)).isoformat().replace('+00:00', 'Z'),
             'api_id': api, 'actor': 'alice', 'record_id': '2', 'status': 200, 'owner_is_other': 1},
        ]
        # Positive owner_only=True in progress -> suspect immediately, GuardedSemIf never runs.
        with patch.object(live_analysis.GuardedSemIf, 'predict', side_effect=AssertionError('model must not run')):
            res, used = live_analysis.semif_in_progress_result(
                events, api_id=api, actor='alice', start=start_dt.isoformat().replace('+00:00', 'Z'),
                seconds=300, coverage_start=start_dt.isoformat().replace('+00:00', 'Z'),
                now=now_dt, owner_only=True,
            )
        self.assertEqual((res['status'], res['decision'], res['alert']), ('ok', 'suspect', True))
        self.assertIs(res['detail']['owner_rule_triggered'], True)
        self.assertEqual(res['signals']['owner_is_other']['observed']['owner_other_ratio'], 0.5)
        self.assertEqual(len(used), 2)

        # owner_only=False or unknown-only -> explicit insufficient/held, never normal.
        res_off, _ = live_analysis.semif_in_progress_result(
            events, api_id=api, actor='alice', start=start_dt.isoformat().replace('+00:00', 'Z'),
            seconds=300, coverage_start=start_dt.isoformat().replace('+00:00', 'Z'),
            now=now_dt, owner_only=False,
        )
        self.assertEqual((res_off['status'], res_off['decision'], res_off['alert']),
                         ('insufficient_data', 'insufficient', None))
        unknown_events = [{**e, 'owner_is_other': -1} for e in events]
        res_unk, _ = live_analysis.semif_in_progress_result(
            unknown_events, api_id=api, actor='alice', start=start_dt.isoformat().replace('+00:00', 'Z'),
            seconds=300, coverage_start=start_dt.isoformat().replace('+00:00', 'Z'),
            now=now_dt, owner_only=True,
        )
        self.assertEqual((res_unk['status'], res_unk['decision'], res_unk['alert']),
                         ('insufficient_data', 'insufficient', None))

        # Routine-sharing 12-window baseline exception still suppresses in-progress owner alert.
        history_events = []
        for w in range(12):
            w_start = start_dt - timedelta(seconds=300 * (12 - w))
            history_events.append({
                'timestamp': (w_start + timedelta(seconds=10)).isoformat().replace('+00:00', 'Z'),
                'api_id': api, 'actor': 'alice', 'record_id': f'h{w}', 'status': 200,
                'owner_is_other': 1 if w == 0 else 0,
            })
        res_routine, _ = live_analysis.semif_in_progress_result(
            history_events + events, api_id=api, actor='alice',
            start=start_dt.isoformat().replace('+00:00', 'Z'), seconds=300,
            coverage_start=(start_dt - timedelta(seconds=300 * 12)).isoformat().replace('+00:00', 'Z'),
            now=now_dt, owner_only=True,
        )
        self.assertEqual((res_routine['status'], res_routine['decision'], res_routine['alert']),
                         ('insufficient_data', 'insufficient', None))


class InProgressWindowSelectionAndEnqueueTests(unittest.TestCase):
    """#290 review fixes: newest window selection, coverage, completed-only enqueue, semantic revised."""

    @staticmethod
    def _batch_events(windows):
        """windows: list of (start_iso, count)"""
        from datetime import datetime, timedelta, timezone
        from ap_eye.tests.test_default_analyzer import API as BATCH_API
        events = []
        for start_iso, count in windows:
            origin = datetime.fromisoformat(start_iso.replace('Z', '+00:00')).astimezone(timezone.utc)
            for idx in range(count):
                when = (origin + timedelta(seconds=idx)).isoformat().replace('+00:00', 'Z')
                events.append({'timestamp': when, 'api_id': BATCH_API, 'actor': 'alice',
                               'record_id': f'r{idx}', 'status': 200})
        return {'events': events, 'environment': 'test', 'source_id': 's', 'source_name': 'fixture',
                'min_valid_start': None}

    def _run_at(self, now_iso, windows, *, min_valid_start=None, rule_clear=False):
        from datetime import datetime, timezone
        now_dt = datetime.fromisoformat(now_iso.replace('Z', '+00:00')).astimezone(timezone.utc)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now_dt.astimezone(tz or timezone.utc)

        batch = self._batch_events(windows)
        batch['min_valid_start'] = min_valid_start
        conn = Connection()
        engine = clear_rule_engine if rule_clear else REAL_EVALUATE
        with patch.object(live_analysis, 'datetime', Clock), \
                patch.object(live_analysis, 'build_request_ml_result', return_value=ML_CLEAR), \
                patch.object(live_analysis, 'evaluate_events', side_effect=engine), \
                patch.object(live_analysis, 'first_stage_selector', return_value='rules'), \
                patch.object(live_analysis, 'enqueue') as enqueued:
            saved = live_analysis.evaluate_import(conn, 'b', batch, 'tester', fixed_rules(), None)
        return saved, [row[1] for row in conn.rows], enqueued

    def test_newest_in_progress_window_is_selected_even_when_completed_window_exists(self):
        # Window A (00:00..00:05) is complete; window B (00:05..00:10) is in progress at 00:05:30.
        saved, payloads, enqueued = self._run_at(
            '2026-10-01T00:05:30Z',
            [('2026-10-01T00:00:00Z', 3), ('2026-10-01T00:05:00Z', 2)],
        )
        # #312: the completed window A is evaluated too (a bulk read no longer drops it).
        self.assertEqual(saved, 2)
        self.assertEqual([p['start'] for p in payloads], ['2026-10-01T00:00:00Z', '2026-10-01T00:05:00Z'])
        self.assertIs(payloads[0]['window_complete'], True)
        latest = payloads[1]
        self.assertEqual(latest['start'], '2026-10-01T00:05:00Z')
        self.assertIs(latest['window_complete'], False)
        self.assertIs(latest['window_verified'], False)
        self.assertEqual(latest['request_coverage'], {
            'completed_windows': 1, 'evaluated_windows': 1, 'omitted_windows': 1,
            'evaluated_requests': 2, 'omitted_requests': 3,
        })
        # Stage 2 is enqueued for the closed window A only, never for the open window B.
        self.assertEqual(enqueued.call_count, 1)
        self.assertEqual(enqueued.call_args.args[2]['start'], '2026-10-01T00:00:00Z')

    def test_in_progress_rule_hit_never_enqueues_stage2(self):
        saved, payloads, enqueued = self._run_at(
            '2026-10-01T00:01:00Z',
            [('2026-10-01T00:00:00Z', 25)],  # triggers burst/many_objects rule hit
        )
        self.assertEqual(saved, 1)
        self.assertIs(payloads[0]['window_complete'], False)
        self.assertIs(payloads[0]['rule_result']['alert'], True)
        enqueued.assert_not_called()

    def test_exact_boundary_end_marks_complete_and_excludes_future_and_cutoff_windows(self):
        # 00:05:00Z is exact end of 00:00..00:05 (complete); 00:10:00Z is future (excluded).
        saved, payloads, enqueued = self._run_at(
            '2026-10-01T00:05:00Z',
            [('2026-10-01T00:00:00Z', 2), ('2026-10-01T00:10:00Z', 4)],
        )
        self.assertEqual(saved, 1)
        self.assertEqual(payloads[0]['start'], '2026-10-01T00:00:00Z')
        self.assertIs(payloads[0]['window_complete'], True)
        enqueued.assert_called_once()
        # Cutoff excludes earlier window, empty eligible saves 0.
        saved2, payloads2, enqueued2 = self._run_at(
            '2026-10-01T00:05:00Z',
            [('2026-10-01T00:00:00Z', 2)],
            min_valid_start='2026-10-01T00:05:00Z',
        )
        self.assertEqual((saved2, len(payloads2)), (0, 0))
        enqueued2.assert_not_called()

    def test_decision_summary_ignores_counts_and_metadata_but_captures_verdict_and_routing(self):
        base = {
            'input_digest': 'a', 'batch_id': 'b1', 'window_complete': False, 'window_verified': False,
            'anchor_request_id': 'req1', 'first_stage_selector': 'rules', 'rules_revision': 'r1',
            'result': {'status': 'ok', 'decision': 'normal', 'alert': False, 'score': 0.1,
                       'reason': '1 requests', 'observed': {'requests': 1},
                       'observed_variables': {'requests': {'value': 1}},
                       'signals': {'burst': {'matched': False, 'observed': {'requests': 1}}}},
            'rule_result': {'status': 'ok', 'alert': False, 'observed': {'requests': 1},
                            'signals': {'burst': {'matched': False, 'observed': {'requests': 1}}}},
            'routing': {'state': 'no_signal', 'reason': 'both_clear', 'rule_state': 'clear', 'ml_state': 'clear'},
        }
        same_decision = {
            **base,
            'input_digest': 'z', 'batch_id': 'b2', 'window_complete': True, 'window_verified': True,
            'anchor_request_id': 'req2', 'rules_revision': 'r2',
            'result': {**base['result'], 'score': 0.25, 'reason': '5 requests',
                       'observed': {'requests': 5}, 'observed_variables': {'requests': {'value': 5}},
                       'signals': {'burst': {'matched': False, 'observed': {'requests': 5}}}},
            'rule_result': {**base['rule_result'], 'observed': {'requests': 5},
                            'signals': {'burst': {'matched': False, 'observed': {'requests': 5}}}},
        }
        self.assertEqual(live_analysis._decision_summary(base), live_analysis._decision_summary(same_decision))
        hit = {**base, 'result': {**base['result'], 'alert': True,
                                  'signals': {'burst': {'matched': True, 'observed': {'requests': 20}}}}}
        self.assertNotEqual(live_analysis._decision_summary(base), live_analysis._decision_summary(hit))
        owner_hit = {**base, 'result': {**base['result'], 'detail': {'owner_rule_triggered': True}}}
        self.assertNotEqual(live_analysis._decision_summary(base), live_analysis._decision_summary(owner_hit))
        routed = {**base, 'routing': {**base['routing'], 'reason': 'ml_hit', 'state': 'suspect', 'ml_state': 'hit'}}
        self.assertNotEqual(live_analysis._decision_summary(base), live_analysis._decision_summary(routed))


if __name__ == '__main__':
    unittest.main()
