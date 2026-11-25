"""Live first-stage selector: GuardedSemIf on the common features, handed to stage2 (#172, #176)."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from ap_eye.model.stage2 import first_stage_state, prepare_input
from ap_eye.ops.live_analysis import first_stage_selector, semif_result

BASE = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)
API, ACTOR, SECONDS = 'GET /api/memo/{id}', 'actor-1', 300


def stamp(moment):
    return moment.isoformat().replace('+00:00', 'Z')


def events(windows, burst=False):
    """Three own-object reads per window; the last window is the observed one."""
    rows = []
    for index in range(windows):
        start = BASE + timedelta(seconds=SECONDS * index)
        count = 40 if burst and index == windows - 1 else 3
        for request in range(count):
            object_id = str(1000 + request) if count > 3 else '7'
            rows.append({'timestamp': stamp(start + timedelta(seconds=5 + request * 7)), 'api_id': API,
                         'actor': ACTOR, 'record_id': object_id, 'status': 200})
    return rows


def score(normal):
    return lambda _row: {'option_ids': ['normal', 'suspect', 'insufficient'],
                         'probabilities': [normal, (1 - normal) / 2, (1 - normal) / 2]}


def run(windows, *, burst=False, scorer=score(.99)):
    observed = BASE + timedelta(seconds=SECONDS * (windows - 1))
    return semif_result(events(windows, burst), api_id=API, actor=ACTOR, start=stamp(observed), seconds=SECONDS,
                        coverage_start=stamp(BASE), coverage_end=stamp(observed + timedelta(seconds=SECONDS)),
                        case_id='case-1', scorer=scorer)


class LiveSemIfTests(unittest.TestCase):
    def test_usual_window_is_normal(self):
        result, used = run(13)
        self.assertEqual((result['status'], result['decision'], result['alert']), ('ok', 'normal', False))
        self.assertEqual(len(used), 13 * 3)  # 12 baseline windows + observed

    def test_numeric_guard_flags_burst_even_when_model_says_normal(self):
        result, _ = run(13, burst=True)
        self.assertEqual((result['decision'], result['alert']), ('suspect', True))
        self.assertTrue(result['detail']['numeric_guard_triggered'])
        # The stage2 job queue accepts this result and sends only numeric signals.
        self.assertEqual(first_stage_state(result), 'suspect')
        self.assertTrue(prepare_input(result)['evidence'])

    def test_numeric_guard_is_not_hidden_by_model_insufficient(self):
        insufficient = lambda _row: {'option_ids': ['normal', 'suspect', 'insufficient'],
                                     'probabilities': [.1, .1, .8]}
        result, _ = run(13, burst=True, scorer=insufficient)
        self.assertEqual((result['decision'], result['alert']), ('suspect', True))
        self.assertEqual(first_stage_state(result), 'suspect')

    def test_model_suspect_is_flagged(self):
        result, _ = run(13, scorer=score(.5))
        self.assertEqual(result['decision'], 'suspect')

    def test_short_history_is_insufficient_not_normal(self):
        result, used = run(6)
        self.assertEqual((result['status'], result['alert']), ('insufficient_baseline', None))
        self.assertIn('found 5', result['reason'])
        self.assertEqual(first_stage_state(result), 'insufficient')
        prepare_input(result)  # stage2 enqueue must not reject it
        self.assertEqual(len(used), 6 * 3)

    def test_model_unavailable_without_guard_alert_is_not_normal(self):
        def missing(_row):
            from ap_eye.analyzers.contract import AnalyzerUnavailable
            raise AnalyzerUnavailable('SemIf not installed')
        result, _ = run(13, scorer=missing)
        self.assertEqual((result['status'], result['alert']), ('unavailable', None))
        self.assertTrue(result['reason'])

    def test_selector_defaults_to_rules_and_rejects_unknown(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('AP_EYE_FIRST_STAGE', None)
            self.assertEqual(first_stage_selector(), 'rules')
        with mock.patch.dict(os.environ, {'AP_EYE_FIRST_STAGE': 'semif'}):
            self.assertEqual(first_stage_selector(), 'semif')
        with mock.patch.dict(os.environ, {'AP_EYE_FIRST_STAGE': 'ml'}), self.assertRaises(ValueError):
            first_stage_selector()


def with_origin(rows, *, observed_start=None, ips=('ip-1',), ua_kind='browser'):
    """#234: the operations path now stores the request origin (pseudonymized) on each event."""
    out = []
    for index, row in enumerate(rows):
        late = observed_start is not None and row['timestamp'] >= observed_start
        ip = ips[index % len(ips)] if late else ips[0]
        out.append({**row, 'ip': ip, 'ip_kind': 'private', 'ua': 'ua-tool' if late else 'ua-browser',
                    'ua_kind': ua_kind if late else 'browser'})
    return out


class LiveOriginTests(unittest.TestCase):
    """#234: IP and User-Agent features reach the live semif judgment."""

    def judge(self, rows, scorer=score(.99)):
        observed = BASE + timedelta(seconds=SECONDS * 12)
        return semif_result(rows, api_id=API, actor=ACTOR, start=stamp(observed), seconds=SECONDS,
                            coverage_start=stamp(BASE), coverage_end=stamp(observed + timedelta(seconds=SECONDS)),
                            case_id='case-origin', scorer=scorer)

    def test_new_ips_and_tool_user_agent_trip_the_numeric_guard(self):
        """Same three own-object reads per window; only the origin changes in the observed window."""
        observed = stamp(BASE + timedelta(seconds=SECONDS * 12))
        result, used = self.judge(with_origin(events(13), observed_start=observed, ips=('a', 'b', 'c'), ua_kind='tool'))
        self.assertEqual((result['decision'], result['alert']), ('suspect', True))
        self.assertTrue(result['detail']['numeric_guard_triggered'])
        self.assertIn('reference_deviation_ua_automation_ratio', result['signals'])
        self.assertIn('reference_deviation_ip_distinct_count', result['signals'])
        self.assertTrue(all('ip' in event for event in used))

    def test_unknown_ua_kind_does_not_hide_the_numeric_guard(self):
        """PR #236 review: one observed request with an unknown UA kind makes ua_automation_ratio -1.
        The burst (40 requests vs 3) must still be suspect through the computable features."""
        observed = stamp(BASE + timedelta(seconds=SECONDS * 12))
        rows = with_origin(events(13, burst=True))
        first_late = next(i for i, row in enumerate(rows) if row['timestamp'] >= observed)
        rows[first_late] = {**rows[first_late], 'ua_kind': 'unknown'}
        result, _ = self.judge(rows)
        self.assertEqual((result['status'], result['decision'], result['alert']), ('ok', 'suspect', True))
        self.assertTrue(result['detail']['numeric_guard_triggered'])
        self.assertIn('ua_automation_ratio', result['detail']['missing_features'])
        self.assertNotIn('ua_automation_ratio', result['signals']['first_stage_selection']['observed'])

    def test_unknown_ua_kind_without_a_numeric_alert_is_not_normal(self):
        observed = stamp(BASE + timedelta(seconds=SECONDS * 12))
        rows = with_origin(events(13))
        first_late = next(i for i, row in enumerate(rows) if row['timestamp'] >= observed)
        rows[first_late] = {**rows[first_late], 'ua_kind': 'unknown'}
        result, _ = self.judge(rows)
        self.assertEqual((result['status'], result['decision'], result['alert']), ('unavailable', 'insufficient', None))

    def test_unchanged_origin_stays_normal(self):
        result, _ = self.judge(with_origin(events(13)))
        self.assertEqual((result['decision'], result['alert']), ('normal', False))

    def test_events_stored_before_234_still_work(self):
        """Old stored events have no origin: those features are excluded, the rest still judge."""
        result, _ = self.judge(events(13))
        self.assertEqual((result['status'], result['decision']), ('ok', 'normal'))


class RetainedInputTests(unittest.TestCase):
    def test_adding_the_origin_does_not_look_like_lost_evidence(self):
        """#234 upgrade: events stored without origin match the same requests read again with it."""
        from ap_eye.ops.live_analysis import retained_input_start
        old = events(2)
        new = with_origin(old)
        first = old[0]['timestamp']
        self.assertEqual(retained_input_start(first, new, {'events': old}),
                         retained_input_start(first, old, {'events': old}))

    def test_request_differing_only_in_origin_does_not_hide_a_lost_one(self):
        """PR #236 review: stored with the origin, a lost request is not replaced by another request
        that has the same five contract keys but a different IP/UA."""
        from ap_eye.ops.live_analysis import retained_input_start
        stored = with_origin(events(2))
        lost = stored[2]
        swapped = stored[:2] + [{**lost, 'ip': 'ip-other', 'ua': 'ua-other'}] + stored[3:]
        first = stored[0]['timestamp']
        unchanged = retained_input_start(first, stored, {'events': stored})
        self.assertGreater(retained_input_start(first, swapped, {'events': stored}), unchanged)
        self.assertEqual(retained_input_start(first, swapped, {'events': stored}),
                         retained_input_start(first, stored[:2] + stored[3:], {'events': stored}))


if __name__ == '__main__':
    unittest.main()
