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


if __name__ == '__main__':
    unittest.main()
