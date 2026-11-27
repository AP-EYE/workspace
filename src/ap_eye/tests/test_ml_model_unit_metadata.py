"""Model-list metadata must say whether a model was trained on requests or legacy windows (no DB needed)."""
import base64
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA, REQUEST_FEATURES, REQUEST_UNIT
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
from ap_eye.ops import ml_models


def row(**over):
    base = {'id': 'a' * 32, 'name': 'm', 'detector_name': 'iforest', 'features': list(ESTIMATOR_FEATURES), 'api_id': 'x',
            'trained_windows': 60, 'threshold': 0.5, 'threshold_validated': False, 'username': 'u',
            'at': datetime(2026, 11, 1, tzinfo=timezone.utc), 'unit': None, 'feature_schema': None}
    return {**base, **over}


class ModelUnitMetadata(unittest.TestCase):
    def test_sql_selects_unit_and_schema(self):
        self.assertIn("payload->>'unit'", ml_models.METADATA_SQL)
        self.assertIn("payload->>'feature_schema'", ml_models.METADATA_SQL)

    def test_explicit_unit_is_exposed(self):
        meta = ml_models._metadata(row(unit=REQUEST_UNIT, feature_schema=REQUEST_FEATURE_SCHEMA), None)
        self.assertEqual((meta['unit'], meta['feature_schema']), (REQUEST_UNIT, REQUEST_FEATURE_SCHEMA))

    def test_historical_rows_infer_only_from_exact_feature_contract(self):
        self.assertEqual(ml_models._metadata(row(features=list(ESTIMATOR_FEATURES)), None)['unit'], 'request')
        self.assertEqual(ml_models._metadata(row(features=list(WINDOW_FEATURES)), None)['unit'], 'window')
        self.assertEqual(ml_models._metadata(row(features=['a', 'b']), None)['unit'], 'unknown')
        # the 8 persisted names alone (no *_was_missing columns) or the old /1 four-feature list are NOT the contract
        self.assertEqual(ml_models._metadata(row(features=list(REQUEST_FEATURES)), None)['unit'], 'unknown')
        self.assertEqual(ml_models._metadata(row(features=['method_read_only', 'has_query', 'request_body_bytes',
                                                           'duration_ms']), None)['unit'], 'unknown')
        self.assertEqual(ml_models._metadata(row(features=None), None)['unit'], 'unknown')

    def test_explicit_unit_wins_over_features(self):
        self.assertEqual(ml_models._metadata(row(unit='window', features=list(ESTIMATOR_FEATURES)), None)['unit'], 'window')

    def test_validate_upload_stores_unit_and_schema(self):
        bundle = SimpleNamespace(detector_name='iforest', features=list(ESTIMATOR_FEATURES), api_id='x', trained_windows=60,
                                 threshold=0.5, threshold_validated=False, unit=REQUEST_UNIT,
                                 feature_schema=REQUEST_FEATURE_SCHEMA)
        with patch('ap_eye.analyzers.ml_bundle.load_bundle_bytes', return_value=bundle):
            payload, _ = ml_models.validate_upload('m', 'iforest', base64.b64encode(b'x').decode())
        self.assertEqual((payload['unit'], payload['feature_schema']), (REQUEST_UNIT, REQUEST_FEATURE_SCHEMA))


if __name__ == '__main__':
    unittest.main()
