"""Traffic charts count observed requests, including anonymous users, without fabricating zeros."""
import unittest
from ap_eye.ops.traffic_chart import summarize


class TrafficChartTests(unittest.TestCase):
    def test_gaps_are_unknown_and_errors_are_counted_in_their_utc_bucket(self):
        rows = [{'timestamp': '2026-10-30T09:00:00+09:00', 'api_id': 'GET /a', 'status': 200},
                {'timestamp': '2026-10-30T00:02:00Z', 'api_id': 'GET /a', 'status': 404},
                {'timestamp': '2026-10-30T00:02:20Z', 'api_id': 'POST /b', 'status': 500}]
        result = summarize(rows, 0)
        self.assertEqual(result['total'], 3)
        self.assertEqual([row['requests'] for row in result['timeline']], [1, None, 2])
        self.assertEqual(result['statuses'], {'2xx': 1, '4xx': 1, '5xx': 1})
        self.assertEqual(result['timeline'][-1]['client_errors'], 1)
        self.assertEqual(result['timeline'][-1]['server_errors'], 1)
        self.assertEqual(result['apis'][0], {'api_id': 'GET /a', 'requests': 2})

    def test_range_is_relative_to_last_observation_and_includes_boundary(self):
        rows = [{'timestamp': f'2026-10-30T{hour}:00:00Z', 'api_id': 'GET /a', 'status': 200}
                for hour in ('00', '01', '02')]
        result = summarize(rows, 60)
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['start'], '2026-10-30T01:00:00+00:00')
        self.assertEqual(result['latest_at'], '2026-10-30T02:00:00+00:00')
        self.assertLessEqual(len(result['timeline']), 61)

    def test_empty_input_is_unavailable_not_zero_traffic(self):
        self.assertFalse(summarize([], 60)['available'])
