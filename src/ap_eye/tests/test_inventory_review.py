"""Review hints must not confuse missing collection with confirmed API exposure."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from ap_eye.ops.server import create_app, inventory_review


class InventoryReviewTests(unittest.TestCase):
    now = datetime(2026, 10, 31, tzinfo=timezone.utc)

    def review(self, status, last_seen):
        return inventory_review([{'api_id': 'GET /memo', 'status': status, 'last_seen': last_seen}],
                                after_days=30, now=self.now)[0]['review_flags']

    def test_spec_only_without_observations_is_not_a_stale_api(self):
        self.assertEqual(self.review('spec_only', None), ['unobserved'])

    def test_shadow_candidate_is_independent_of_observation_age(self):
        self.assertEqual(self.review('traffic_only', '2026-10-30T00:00:00Z'), ['shadow'])
        self.assertEqual(self.review('traffic_only', '2026-09-30T00:00:00Z'), ['shadow', 'stale'])

    def test_cutoff_is_strict_and_timezone_aware(self):
        self.assertEqual(self.review('both', '2026-10-01T09:00:00+09:00'), [])
        self.assertEqual(self.review('both', '2026-10-01T08:59:59+09:00'), ['stale'])
        self.assertEqual(self.review('both', '2026-11-01T00:00:00Z'), [])

    def test_hints_do_not_change_the_stored_source_state(self):
        api = {'api_id': 'GET /memo', 'status': 'both', 'last_seen': '2026-09-30T00:00:00Z'}
        row = inventory_review([api], after_days=30, now=self.now)[0]
        self.assertEqual(row['status'], 'both')
        self.assertNotIn('review_flags', api)

    def test_invalid_stale_window_is_rejected_before_database_access(self):
        for days in ('0', '-1', 'nan', 'inf', 'unknown'):
            with self.subTest(days=days), patch.dict('os.environ', {'AP_EYE_GONE_AFTER_DAYS': days}):
                with self.assertRaises(ValueError):
                    create_app('postgresql://localhost/not_used')


if __name__ == '__main__':
    unittest.main()
