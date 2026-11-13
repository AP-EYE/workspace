"""No-DB checks for the opt-in acceptance runners' #141 contract."""
import inspect
import unittest
from datetime import datetime, timezone

from ap_eye.analyzers.behavior_rules import run_replay
from ap_eye.analyzers.rule_config import load_rules, validate_rules
from ap_eye.tests import run_auto_ingest_e2e, run_memos_target_browser, run_ops_browser


class AcceptanceRunnerContractTests(unittest.TestCase):
    def test_auto_ingest_applies_fixed_five_minute_burst_without_baseline(self):
        config = run_auto_ingest_e2e.burst_rules(load_rules())
        self.assertEqual(validate_rules(config)['window_seconds'], 300)
        self.assertEqual(config['rules']['fixture_burst']['all'],
                         [{'metric': 'requests', 'op': 'gte', 'value': 10}])
        self.assertNotIn('limits', config)
        self.assertNotIn('/api/analyzers/baseline', inspect.getsource(run_auto_ingest_e2e))
        self.assertNotIn('normal_starts', inspect.getsource(run_auto_ingest_e2e))

    def test_memos_replay_empty_five_minute_window_is_insufficient_data(self):
        config = load_rules()
        config['rules'] = {'fixture_burst': {'enabled': True, 'alert': True,
                            'all': [{'metric': 'requests', 'op': 'gte', 'value': 10}]}}
        now = datetime(2026, 11, 12, 12, 3, tzinfo=timezone.utc)
        payload = run_memos_target_browser.empty_window_replay('GET /api/memo/{id}', 'actor', config, now)
        self.assertEqual(payload['observed_start'], '2026-11-12T12:05:00+00:00')
        self.assertNotIn('normal_starts', payload)
        result = run_replay([], **{k: payload[k] for k in ('api_id', 'actor', 'observed_start', 'config')})
        self.assertEqual((result['status'], result['alert']), ('insufficient_data', None))

    def test_ops_browser_uses_no_removed_baseline_route_or_normal_starts(self):
        source = inspect.getsource(run_ops_browser)
        self.assertNotIn('/api/analyzers/baseline', source)
        self.assertNotIn('normal_starts', source)
        self.assertIn("'insufficient_data'", source)


if __name__ == '__main__':
    unittest.main()
