"""Metric denominators must not hide unscored BOLA or amplify window sample size."""
import unittest
from ap_eye.experiments.traffic_ml_eval import calibrate_threshold, metrics


class EvaluationTests(unittest.TestCase):
    def test_missing_positive_stays_in_total_recall_denominator(self):
        rows = [{'gold': True, 'prediction': True}, {'gold': True, 'prediction': False},
                {'gold': True, 'prediction': None}, {'gold': False, 'prediction': True},
                {'gold': False, 'prediction': False}, {'gold': False, 'prediction': None}]
        value = metrics(rows, 'prediction')
        self.assertEqual(value['detection_rate_all_positive'], 1 / 3)
        self.assertEqual(value['recall_scored_only'], .5)
        self.assertEqual(value['false_positive_rate_all_negative'], 1 / 3)
        self.assertEqual(value['abstention_rate'], 1 / 3)

    def test_empty_metrics_are_undefined_not_perfect(self):
        value = metrics([], 'prediction')
        self.assertIsNone(value['precision'])
        self.assertIsNone(value['detection_rate_all_positive'])

    def test_small_calibration_set_uses_upper_normal_score(self):
        self.assertEqual(calibrate_threshold([.1, .5, .2, .3]), .5)
        self.assertEqual(calibrate_threshold(range(100)), 95)
        with self.assertRaises(ValueError): calibrate_threshold([float('nan')])
        with self.assertRaises(ValueError): calibrate_threshold([])
