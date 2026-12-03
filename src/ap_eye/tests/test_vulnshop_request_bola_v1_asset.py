"""#214 기본 모델 asset(ml_assets/vulnshop_request_bola_v1/)이 유효한 request 번들인지만 확인한다.

재학습은 하지 않는다(DB 필요, train_default_bundle.py 쪽에서 수동으로 재현). 여기서는 커밋된
.skops가 깨지지 않았는지, 계약(schema/unit/feature_schema/api_id)이 맞는지만 가볍게 본다.
"""
import unittest
from pathlib import Path

ASSET_DIR = Path(__file__).parent.parent / 'analyzers' / 'ml_assets' / 'vulnshop_request_bola_v1'


class VulnshopRequestBolaV1AssetTests(unittest.TestCase):
    def test_packaged_bundle_is_a_valid_calibrated_request_model(self):
        from ap_eye.analyzers.ml_bundle import load_bundle

        bundle = load_bundle(ASSET_DIR / 'model' / 'vulnshop-b1-request-v2-final.skops', detector_name='iforest')
        self.assertEqual(bundle.unit, 'request')
        self.assertEqual(bundle.feature_schema, 'ap-eye.ml-request-features/2')
        self.assertEqual(bundle.api_id, 'GET /api/users/{id}')
        self.assertTrue(bundle.threshold_validated)
        self.assertEqual(bundle.model.threshold_, bundle.threshold)

    def test_raw_logs_and_labels_are_present_and_well_formed(self):
        import json

        for name in ('training_access.jsonl', 'calibration_access.jsonl', 'heldout_access.jsonl'):
            path = ASSET_DIR / 'raw' / name
            self.assertTrue(path.exists(), name)
            lines = path.read_text(encoding='utf-8').splitlines()
            self.assertGreater(len(lines), 0, name)
            first = json.loads(lines[0])
            self.assertIn('request_id', first)
            self.assertIn('evidence', first)
        for name in ('calibration_labels.jsonl', 'heldout_labels.jsonl'):
            path = ASSET_DIR / 'labels' / name
            self.assertTrue(path.exists(), name)
            lines = path.read_text(encoding='utf-8').splitlines()
            first = json.loads(lines[0])
            self.assertIn('confirmed_bola', first)
            self.assertIn('confirmed_self_read', first)
            # 라벨이 feature 벡터에 들어가는 키를 흉내 내지 않는지 확인(모델 입력 오염 방지)
            self.assertNotIn('features', first)


if __name__ == '__main__':
    unittest.main()
