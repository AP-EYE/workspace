"""#289 multi-detector request BOLA asset (ml_assets/request_bola_multimodel_v1/) reproduction check.

Does not retrain (the dataset lives in-tree under docs/dataset/issue289-development-v1, no DB needed --
see train_bundles.py to regenerate). Only serving-valid bundles are committed under ``model/``. For every
committed ``.skops`` this: (1) confirms it loads and satisfies the request-bundle contract
(unit/feature_schema/threshold_validated/threshold); (2) re-scores the development split ONE REQUEST AT A
TIME (batch-of-1, exactly how the dashboard serves) and checks per-request recall is 100% and the FPR still
matches ``metrics.json`` within a tight tolerance; (3) asserts the committed detector is batch-invariant,
reliable and flagged serving_valid in metrics.json (the gate for being committed at all).
"""
import json
import unittest
from pathlib import Path

ASSET_DIR = Path(__file__).parent.parent / 'analyzers' / 'ml_assets' / 'request_bola_multimodel_v1'


def _committed_detectors() -> list[str]:
    return sorted(path.stem for path in (ASSET_DIR / 'model').glob('*.skops'))


class RequestBolaMultimodelV1AssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from ap_eye.analyzers.ml_assets.request_bola_multimodel_v1.train_bundles import (API_ID, _label,
                                                                                          _load_split)
        from ap_eye.analyzers.ml_request_adapter import request_row

        cls.api_id = API_ID
        cls.metrics = json.loads((ASSET_DIR / 'metrics.json').read_text(encoding='utf-8'))
        dev_pos_vectors, dev_neg_vectors = [], []
        for row in _load_split('development'):
            label = _label(row['truth'])
            vector = request_row(row['features'])
            if label is None or vector is None:
                continue
            (dev_pos_vectors if label == 'positive' else dev_neg_vectors).append(vector)
        cls.dev_pos_vectors = dev_pos_vectors
        cls.dev_neg_vectors = dev_neg_vectors

    def test_every_committed_bundle_is_serving_valid_in_metrics(self):
        detectors = _committed_detectors()
        self.assertTrue(detectors, 'no .skops bundles committed under model/')
        self.assertEqual(detectors, sorted(self.metrics['shipped']),
                         'committed .skops set must equal metrics.json["shipped"]')
        for name in detectors:
            entry = self.metrics['detectors'][name]
            self.assertTrue(entry.get('loads_ok'), name)
            self.assertTrue(entry.get('serving_valid'), name)
            self.assertTrue(entry.get('batch_invariant'), name)
            self.assertTrue(entry.get('reliable'), name)
            self.assertTrue(entry.get('recall100_reachable'), name)

    def test_each_bundle_loads_and_matches_the_request_contract(self):
        from ap_eye.analyzers.ml_bundle import load_bundle

        for name in _committed_detectors():
            with self.subTest(detector=name):
                bundle = load_bundle(ASSET_DIR / 'model' / f'{name}.skops', detector_name=name)
                self.assertEqual(bundle.unit, 'request')
                self.assertEqual(bundle.feature_schema, 'ap-eye.ml-request-features/2')
                self.assertEqual(bundle.api_id, self.api_id)
                self.assertFalse(bundle.threshold_validated)
                self.assertEqual(bundle.model.threshold_, bundle.threshold)

    def test_per_request_serving_recall_is_100pct_and_reproduces_metrics(self):
        import numpy as np

        from ap_eye.analyzers.ml_bundle import load_bundle

        dev_pos_arr = np.asarray(self.dev_pos_vectors, dtype=float)
        dev_neg_arr = np.asarray(self.dev_neg_vectors, dtype=float)
        for name in _committed_detectors():
            with self.subTest(detector=name):
                expected = self.metrics['detectors'][name]
                bundle = load_bundle(ASSET_DIR / 'model' / f'{name}.skops', detector_name=name)

                def per_request(arr):
                    return np.asarray([float(bundle.model.decision_function(arr[i:i + 1])[0])
                                       for i in range(len(arr))], dtype=float)

                pos = per_request(dev_pos_arr)
                neg = per_request(dev_neg_arr)
                # batch-invariance: one-at-a-time scores must equal the whole-batch scores
                self.assertTrue(np.allclose(pos, bundle.model.decision_function(dev_pos_arr)), name)
                self.assertTrue(np.allclose(neg, bundle.model.decision_function(dev_neg_arr)), name)
                tp = int(np.sum(pos > bundle.threshold)); fn = int(len(pos) - tp)
                fp = int(np.sum(neg > bundle.threshold)); tn = int(len(neg) - fp)
                recall = tp / (tp + fn) if (tp + fn) else None
                fpr = fp / (fp + tn) if (fp + tn) else None
                self.assertEqual(recall, 1.0, f'{name}: per-request serving recall must be 100%')
                self.assertEqual(tp, expected['serve_tp'], name)
                self.assertEqual(fp, expected['serve_fp'], name)
                self.assertEqual(recall, expected['serve_recall'], name)
                self.assertAlmostEqual(fpr, expected['serve_fpr'], delta=0.005, msg=name)


if __name__ == '__main__':
    unittest.main()
