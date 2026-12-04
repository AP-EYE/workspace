"""PyOD ML screening analyzer tests (#175). Synthetic fixture only; no detection-quality claim."""
import copy
import json
import math
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import skops.io as skops_io
from pyod.models.hbos import HBOS
from pyod.models.iforest import IForest

from ap_eye.analyzers import check_result, run_analyzer
from ap_eye.analyzers.ml_bundle import load_bundle
from ap_eye.analyzers.ml_detectors import create_detector
from ap_eye.analyzers.ml_screening import NAME, VERSION, create_ml_analyzer
from ap_eye.analyzers.train_ml_screening import main as train_cli
from ap_eye.analyzers.train_ml_screening import train_bundle

FIXTURE = Path(__file__).resolve().parent / "data" / "ml_screening.json"
PARAMS = {"iforest": {"contamination": 0.1, "random_state": 0}, "hbos": {"contamination": 0.1}}
ADDED = ("gmm", "inne", "kpca", "loda", "mcd", "qmcd", "rgraph", "cblof")
PARAMS.update({name: {"contamination": 0.1} for name in ("ocsvm", "pca", "copod", "ecod") + ADDED})
PARAMS["inne"] = {"contamination": 0.1, "random_state": 0}


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class MlScreeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.data = fixture()

    def train(self, name="iforest", filename=None, **override):
        args = dict(detector_name=name, features=self.data["features"], api_id=self.data["api_id"],
                    baseline_windows=self.data["baseline_windows"], params=PARAMS[name],
                    output_path=self.dir / (filename or f"{name}.joblib"))
        args.update(override)
        return train_bundle(**args)

    def run_ml(self, name="iforest", path=None, data=None):
        analyzer = create_ml_analyzer(detector_name=name, model_path=path or self.dir / f"{name}.joblib")
        return run_analyzer(analyzer, data or self.data)

    def test_registered_detectors_share_analyzer_path(self):
        for name in ("iforest", "hbos", "ocsvm", "pca", "copod", "ecod") + ADDED:
            with self.subTest(detector=name):
                self.train(name)
                result = self.run_ml(name)
                self.assertEqual(result["status"], "ok", result)
                self.assertIsNone(check_result(result, NAME, VERSION, self.data["api_id"]))
                self.assertEqual((result["analyzer"], result["version"]), ("pyod-screening", "0.1.0"))
                self.assertEqual(result["detail"]["detector_name"], name)
                self.assertTrue(math.isfinite(result["score"]) and math.isfinite(result["threshold"]))
                self.assertIs(type(result["anomalous"]), bool)
                self.assertEqual(result["anomalous"], result["score"] > result["threshold"])
                self.assertIn("BOLA", result["detail"]["caveat"])
                self.assertFalse(result["detail"]["threshold_validated"])
                self.assertEqual(result["detail"]["trained_windows"], len(self.data["baseline_windows"]))

    def test_cblof_training_is_reproducible_with_default_seed(self):
        """CBLOF wraps KMeans (seed defaults to None); train_bundle pins random_state=0 so the same data
        gives the same bundle run to run (#297)."""
        first = self.train("cblof", filename="cblof-a.joblib")
        second = self.train("cblof", filename="cblof-b.joblib")
        self.assertEqual(first.params.get("random_state"), 0)
        self.assertEqual(first.threshold, second.threshold)
        self.assertEqual(list(first.model.decision_scores_), list(second.model.decision_scores_))

    def test_cblof_fit_failure_names_the_cause(self):
        """CBLOF fit failure wraps the pyod error with seed/baseline context (#297)."""
        from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, SYNTHETIC_BASELINE_WINDOWS
        from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES

        original = ValueError("Could not form valid cluster separation...")
        output_path = self.dir / "cblof-fail.joblib"

        with patch("pyod.models.cblof.CBLOF.fit", side_effect=original) as fit:
            with self.assertRaisesRegex(ValueError, r"random_state=131") as raised:
                train_bundle(detector_name="cblof", features=list(WINDOW_FEATURES), api_id=DEFAULT_API_ID,
                             baseline_windows=SYNTHETIC_BASELINE_WINDOWS, output_path=output_path,
                             params={"contamination": 0.1, "random_state": 131})
            fit.assert_called_once()

        self.assertIn("cblof could not form valid cluster separation on these baseline_windows",
                      str(raised.exception))
        self.assertIs(raised.exception.__cause__, original)
        self.assertFalse(output_path.exists())

    def test_added_detectors_score_one_real_four_feature_window_end_to_end(self):
        """train_bundle -> save -> load -> create_ml_analyzer -> run_analyzer on the production 4-feature window row."""
        from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, SYNTHETIC_BASELINE_WINDOWS
        from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES, window_to_vector
        vector = window_to_vector({"api_id": DEFAULT_API_ID, "requests": 58, "distinct_ratio": 0.9,
                                   "median_gap_seconds": 5.0, "error_ratio": 0.02})
        self.assertEqual(len(vector["observed_window"]), 4)
        outlier = dict(vector, observed_window=[5000, 0.01, 0.01, 0.95])
        for name in ADDED:
            with self.subTest(detector=name):
                path = self.dir / f"four-{name}.skops"
                train_bundle(detector_name=name, features=list(WINDOW_FEATURES), api_id=DEFAULT_API_ID,
                             baseline_windows=SYNTHETIC_BASELINE_WINDOWS, params=PARAMS[name], output_path=path)
                self.assertEqual(load_bundle(path).features, list(WINDOW_FEATURES))
                self.assertEqual(len(load_bundle(path).features), 4)
                analyzer = create_ml_analyzer(detector_name=name, model_path=path)
                for label, data in (("typical", vector), ("outlier", outlier)):
                    result = run_analyzer(analyzer, data)
                    self.assertEqual(result["status"], "ok", (label, result))
                    self.assertIsNone(check_result(result, NAME, VERSION, DEFAULT_API_ID))
                    self.assertEqual(result["detail"]["detector_name"], name)
                    self.assertTrue(math.isfinite(result["score"]) and math.isfinite(result["threshold"]))
                    self.assertIs(type(result["anomalous"]), bool)
                    self.assertEqual(result["anomalous"], result["score"] > result["threshold"])
                    self.assertEqual(result["detail"]["trained_windows"], len(SYNTHETIC_BASELINE_WINDOWS))
                # a 3-value row against a 4-feature model never reaches the detector
                short = run_analyzer(analyzer, dict(vector, observed_window=vector["observed_window"][:3]))
                self.assertEqual(short["status"], "error")

    def test_added_detectors_via_cli_with_four_features(self):
        from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, SYNTHETIC_BASELINE_WINDOWS
        from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
        src = self.dir / "four.json"
        src.write_text(json.dumps({"api_id": DEFAULT_API_ID, "features": list(WINDOW_FEATURES),
                                   "baseline_windows": SYNTHETIC_BASELINE_WINDOWS}), encoding="utf-8")
        for name in ADDED:
            with self.subTest(detector=name):
                out = self.dir / f"cli-{name}.skops"
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                    self.assertEqual(train_cli(["--detector", name, "--input", str(src), "--output", str(out),
                                                "--params", json.dumps(PARAMS[name])]), 0)
                bundle = load_bundle(out)
                self.assertEqual((bundle.detector_name, bundle.features), (name, list(WINDOW_FEATURES)))
                self.assertTrue(math.isfinite(bundle.threshold))

    def test_bundle_has_exactly_the_planned_keys(self):
        bundle = self.train("hbos")
        raw = load_bundle(self.dir / "hbos.joblib").to_dict()  # skops bytes under a .joblib name
        self.assertEqual(set(raw), {"schema_version", "model", "detector_name", "features", "api_id", "trained_windows",
                                    "pyod_version", "sklearn_version", "numpy_version", "joblib_version", "params",
                                    "threshold", "threshold_source", "threshold_validated", "unit", "feature_schema"})
        self.assertEqual(raw["threshold_source"], "pyod.threshold_")
        self.assertIs(raw["threshold_validated"], False)
        self.assertEqual(raw["params"], PARAMS["hbos"])
        self.assertEqual(load_bundle(self.dir / "hbos.joblib").threshold, bundle.threshold)

    def test_bad_observed_window_values_are_errors(self):
        self.train()
        for bad in ([1, 2], [1, 2, "x"], [1, 2, None], [1, 2, True], [1, 2, float("nan")], [1, 2, float("inf")],
                    [1, 2, -float("inf")], "abc"):
            with self.subTest(bad=bad):
                data = dict(self.data, observed_window=bad)
                self.assertEqual(self.run_ml(data=data)["status"], "error")

    def test_missing_observed_window_is_error(self):
        self.train()
        data = {k: v for k, v in self.data.items() if k != "observed_window"}
        self.assertEqual(self.run_ml(data=data)["status"], "error")

    def test_pyod_not_importable_is_unavailable(self):
        self.train()
        with patch.dict(sys.modules, {"pyod": None}):
            result = self.run_ml()
        self.assertEqual(result["status"], "unavailable")

    def test_missing_model_file_is_unavailable(self):
        self.assertEqual(self.run_ml(path=self.dir / "nope.joblib")["status"], "unavailable")

    def test_corrupt_bundle_is_unavailable(self):
        self.train()
        good = (self.dir / "iforest.joblib").read_bytes()
        for label, content in (("truncated", good[:len(good) // 2]), ("garbage", b"not a joblib file at all"),
                               ("empty", b"")):
            with self.subTest(label):
                path = self.dir / f"{label}.joblib"
                path.write_bytes(content)
                self.assertEqual(self.run_ml(path=path)["status"], "unavailable")

    def test_bad_schema_or_missing_keys_is_unavailable(self):
        self.train()
        raw = load_bundle(self.dir / "iforest.joblib").to_dict()
        for label, change in (("schema", lambda b: b.update(schema_version=99)),
                              ("missing", lambda b: b.pop("api_id")),
                              ("threshold", lambda b: b.update(threshold=b["threshold"] + 1.0)),
                              ("not-a-dict", None)):
            with self.subTest(label):
                broken = copy.copy(raw)
                if change:
                    change(broken)
                else:
                    broken = ["x"]
                path = self.dir / f"{label}.joblib"
                path.write_bytes(skops_io.dumps(broken))
                self.assertEqual(self.run_ml(path=path)["status"], "unavailable")

    def test_feature_order_mismatch_is_unavailable(self):
        self.train()
        data = dict(self.data, features=list(reversed(self.data["features"])))
        self.assertEqual(self.run_ml(data=data)["status"], "unavailable")

    def test_api_id_mismatch_is_unavailable(self):
        self.train()
        self.assertEqual(self.run_ml(data=dict(self.data, api_id="GET /other"))["status"], "unavailable")

    def test_detector_name_mismatch_is_unavailable(self):
        self.train("iforest")
        self.assertEqual(self.run_ml("hbos", path=self.dir / "iforest.joblib")["status"], "unavailable")

    def test_unknown_detector_name_is_rejected(self):
        with self.assertRaises(ValueError):
            create_ml_analyzer(detector_name="os.system", model_path=self.dir / "x")
        with self.assertRaises(ValueError):
            create_detector("pyod.models.knn.KNN", {})

    def test_score_equal_to_threshold_is_not_anomalous(self):
        bundle = self.train()
        with patch.object(IForest, "decision_function", return_value=[bundle.threshold]):
            result = self.run_ml()
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["score"], result["threshold"])
        self.assertIs(result["anomalous"], False)

    def test_inference_never_fits_and_ignores_request_baseline(self):
        self.train()
        other = copy.deepcopy(self.data)
        other["baseline_windows"] = [[1000.0, 1.0, 9.0]] * 5
        with patch.object(IForest, "fit", side_effect=AssertionError("fit called at inference")):
            first, second = self.run_ml(), self.run_ml(data=other)
        self.assertEqual(first["status"], "ok", first)
        self.assertEqual(second["status"], "ok", second)
        self.assertEqual((first["score"], first["threshold"]), (second["score"], second["threshold"]))

    def test_runtime_bug_in_detector_is_error_not_unavailable(self):
        self.train("hbos")
        with patch.object(HBOS, "decision_function", side_effect=RuntimeError("boom")):
            result = self.run_ml("hbos")
        self.assertEqual(result["status"], "error")
        self.assertIn("RuntimeError", result["error"])

    def test_outlier_scores_above_normal_window(self):
        # Sanity of score orientation only (higher = more unusual); not a detection-quality claim.
        self.train()
        normal = self.run_ml(data=dict(self.data, observed_window=[50.0, 30.0, 2.0]))
        extreme = self.run_ml()
        self.assertGreater(extreme["score"], normal["score"])

    def test_train_validation_rejects_bad_input(self):
        rows = self.data["baseline_windows"]
        bad_cases = {
            "empty api_id": dict(api_id=""),
            "no features": dict(features=[]),
            "duplicate features": dict(features=["a", "a", "b"]),
            "no windows": dict(baseline_windows=[]),
            "ragged": dict(baseline_windows=[rows[0], rows[1][:2]]),
            "nan": dict(baseline_windows=[[float("nan"), 1, 1]] + rows[1:]),
            "inf": dict(baseline_windows=[[float("inf"), 1, 1]] + rows[1:]),
            "bool": dict(baseline_windows=[[True, 1, 1]] + rows[1:]),
        }
        for label, override in bad_cases.items():
            with self.subTest(label), self.assertRaises(ValueError):
                self.train(filename=f"{label}.joblib", **override)
            self.assertFalse((self.dir / f"{label}.joblib").exists())

    def test_train_refuses_overwrite_unless_forced(self):
        self.train()
        with self.assertRaises(FileExistsError):
            self.train()
        self.train(overwrite=True)

    def test_cli_exit_codes(self):
        src = self.dir / "in.json"
        src.write_text(json.dumps({k: self.data[k] for k in ("api_id", "features", "baseline_windows")}), encoding="utf-8")
        out = self.dir / "cli.joblib"
        base = ["--detector", "hbos", "--input", str(src), "--output", str(out), "--params", '{"contamination": 0.1}']
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(train_cli(base), 0)
            self.assertEqual(train_cli(base), 1)  # no silent overwrite
            self.assertEqual(train_cli(base + ["--force"]), 0)
            self.assertEqual(train_cli(base[:-1] + ["not json"]), 1)
            src.write_text('{"api_id": "x", "features": ["a"], "baseline_windows": []}', encoding="utf-8")
            self.assertEqual(train_cli(base + ["--force"]), 1)
        self.assertEqual(self.run_ml("hbos", path=out)["status"], "ok")


if __name__ == "__main__":
    unittest.main()
