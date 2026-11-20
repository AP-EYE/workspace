import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ap_eye.analyzers import train_ml_screening
from ap_eye.analyzers.ml_bundle import load_bundle
from ap_eye.analyzers.ml_default_bundle import (DEFAULT_API_ID, ENV_VAR, SYNTHETIC_BASELINE_WINDOWS,
                                                default_model_path, ensure_default_bundle)
from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES


class DefaultBundleTest(unittest.TestCase):
    def test_creates_then_leaves_existing_file_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "dir" / "m.joblib"
            self.assertEqual(ensure_default_bundle(path), path)
            self.assertTrue(path.exists())
            bundle = load_bundle(path)
            self.assertEqual(bundle.detector_name, "iforest")
            self.assertEqual(bundle.api_id, DEFAULT_API_ID)
            self.assertEqual(bundle.features, list(WINDOW_FEATURES))
            self.assertEqual(bundle.trained_windows, len(SYNTHETIC_BASELINE_WINDOWS))
            before_stat, before_bytes = path.stat().st_mtime_ns, path.read_bytes()
            with patch.object(train_ml_screening, "train_bundle", side_effect=AssertionError("retrained")):
                self.assertEqual(ensure_default_bundle(path), path)
            self.assertEqual(path.stat().st_mtime_ns, before_stat)
            self.assertEqual(path.read_bytes(), before_bytes)

    def test_existing_foreign_file_is_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.joblib"
            path.write_bytes(b"not a bundle")
            with patch.object(train_ml_screening, "train_bundle", side_effect=AssertionError("retrained")):
                ensure_default_bundle(path)
            self.assertEqual(path.read_bytes(), b"not a bundle")

    def test_baseline_shape_and_variation(self):
        self.assertGreaterEqual(len(SYNTHETIC_BASELINE_WINDOWS), 20)
        for column in range(len(WINDOW_FEATURES)):
            self.assertGreater(len({row[column] for row in SYNTHETIC_BASELINE_WINDOWS}), 5)

    def test_default_path_resolution_at_call_time(self):
        with patch.dict(os.environ, {ENV_VAR: "/some/where/m.joblib"}):
            self.assertEqual(default_model_path(), Path("/some/where/m.joblib"))
        env = {k: v for k, v in os.environ.items() if k != ENV_VAR}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(default_model_path(),
                             Path(tempfile.gettempdir()) / "ap-eye" / "ml" / "ops-default-iforest.joblib")


if __name__ == "__main__":
    unittest.main()
