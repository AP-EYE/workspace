"""Security tests for the skops bundle codec (#175). Real fitted PyOD detectors; nothing here is skipped.

Malicious/legacy payloads are only ever *created*; the pickle payload is never loaded.
"""
import copy
import io
import json
import pickle
import unittest
import warnings
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import skops.io as skops_io
from pyod.models.hbos import HBOS
from pyod.models.iforest import IForest

from ap_eye.analyzers import ml_bundle
from ap_eye.analyzers import run_analyzer
from ap_eye.analyzers.ml_bundle import (BundleError, TRUSTED_TYPES_BY_DETECTOR, dump_bundle_bytes, load_bundle,
                                        load_bundle_bytes, save_bundle)
from ap_eye.analyzers.ml_screening import create_ml_analyzer
from ap_eye.analyzers.train_ml_screening import main as train_cli
from ap_eye.analyzers.train_ml_screening import train_bundle

FIXTURE = Path(__file__).resolve().parent / "data" / "ml_screening.json"
PARAMS = {"iforest": {"contamination": 0.1, "random_state": 0}, "hbos": {"contamination": 0.1},
          "ocsvm": {"contamination": 0.1}, "pca": {"contamination": 0.1},
          "copod": {"contamination": 0.1}, "ecod": {"contamination": 0.1},
          "gmm": {"contamination": 0.1}, "inne": {"contamination": 0.1, "random_state": 0},
          "kpca": {"contamination": 0.1}, "loda": {"contamination": 0.1}, "mcd": {"contamination": 0.1},
          "qmcd": {"contamination": 0.1}, "rgraph": {"contamination": 0.1},
          "cblof": {"contamination": 0.1, "random_state": 0}}  # CBLOF: pin the KMeans seed for determinism (#297); default random_state=None flakes (~4% fit failures on some 100x4 data)
ADDED = ("gmm", "inne", "kpca", "loda", "mcd", "qmcd", "rgraph", "cblof")  # PyOD registry expansion (8)
NEW_DETECTORS = ("ocsvm", "pca", "copod", "ecod") + ADDED
EXPECTED_TRUSTED = {"iforest": ("pyod.models.iforest.IForest", "sklearn.tree._tree.Tree"),
                    "hbos": ("pyod.models.hbos.HBOS",),
                    "ocsvm": ("pyod.models.ocsvm.OCSVM",), "pca": ("pyod.models.pca.PCA",),
                    "copod": ("pyod.models.copod.COPOD",), "ecod": ("pyod.models.ecod.ECOD",),
                    "gmm": ("pyod.models.gmm.GMM",), "inne": ("pyod.models.inne.INNE",),
                    "kpca": ("pyod.models.kpca.KPCA", "pyod.models.kpca.PyODKernelPCA"),
                    "loda": ("pyod.models.loda.LODA",), "mcd": ("pyod.models.mcd.MCD",),
                    "qmcd": ("pyod.models.qmcd.QMCD",), "rgraph": ("pyod.models.rgraph.RGraph",),
                    "cblof": ("pyod.models.cblof.CBLOF",)}
SENTINEL: list = []  # must stay empty: nothing in a rejected payload may execute


def marker_function():  # a module-level function skops could reference; calling it would mutate SENTINEL
    SENTINEL.append("function ran")


class MarkerClass:
    def __init__(self):
        SENTINEL.append("class ran")


class SubIForest(IForest):
    pass


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


class BundleSecurityBase(unittest.TestCase):
    bundles: dict = {}
    blobs: dict = {}

    @classmethod
    def setUpClass(cls):
        data = fixture()
        cls.data = data
        with TemporaryDirectory() as tmp:
            for name in ("iforest", "hbos") + NEW_DETECTORS:
                bundle = train_bundle(detector_name=name, features=data["features"], api_id=data["api_id"],
                                      baseline_windows=data["baseline_windows"], params=PARAMS[name],
                                      output_path=Path(tmp) / f"{name}.skops")
                cls.bundles[name] = bundle
                cls.blobs[name] = (Path(tmp) / f"{name}.skops").read_bytes()

    def setUp(self):
        SENTINEL.clear()
        self.addCleanup(lambda: self.assertEqual(SENTINEL, []))
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def raw(self, name="iforest"):
        return copy.deepcopy(load_bundle_bytes(self.blobs[name]).to_dict())

    def spies(self):
        """Patch skops get_untrusted_types / loads with call-recording wrappers."""
        return (patch.object(skops_io, "get_untrusted_types", wraps=skops_io.get_untrusted_types),
                patch.object(skops_io, "loads", wraps=skops_io.loads))

    def assert_rejected_before_inspection(self, data, **kwargs):
        inspect, loads = self.spies()
        with inspect as inspect_spy, loads as loads_spy:
            with self.assertRaises(BundleError):
                load_bundle_bytes(data, **kwargs)
        inspect_spy.assert_not_called()
        loads_spy.assert_not_called()


class RoundTripTest(BundleSecurityBase):
    def test_real_detectors_roundtrip_exactly_and_untrusted_types_match_constants(self):
        self.assertEqual(TRUSTED_TYPES_BY_DETECTOR, EXPECTED_TRUSTED)
        rows = np.asarray(self.data["baseline_windows"] + [self.data["observed_window"]], dtype=float)
        for name in ("iforest", "hbos"):
            with self.subTest(detector=name):
                original = self.bundles[name]
                blob = dump_bundle_bytes(original)
                self.assertEqual(set(skops_io.get_untrusted_types(data=blob)), set(TRUSTED_TYPES_BY_DETECTOR[name]))
                for kwargs in ({}, {"detector_name": name}):
                    loaded = load_bundle_bytes(blob, **kwargs)
                    self.assertEqual(loaded.threshold, original.threshold)
                    self.assertEqual(float(loaded.model.threshold_), float(original.model.threshold_))
                    np.testing.assert_array_equal(loaded.model.decision_function(rows),
                                                  original.model.decision_function(rows))
                    self.assertEqual({k: v for k, v in loaded.to_dict().items() if k != "model"},
                                     {k: v for k, v in original.to_dict().items() if k != "model"})
                    self.assertIs(type(loaded.model), type(original.model))

    def test_probe_sizes_fit_archive_limits(self):
        for name, blob in self.blobs.items():
            with self.subTest(detector=name):
                with zipfile.ZipFile(io.BytesIO(blob)) as archive:
                    infos = archive.infolist()
                self.assertLessEqual(len(infos), ml_bundle.MAX_ZIP_ENTRIES)
                self.assertLessEqual(sum(i.file_size for i in infos), ml_bundle.MAX_UNCOMPRESSED_TOTAL_BYTES)
                schema = next(i for i in infos if i.filename == "schema.json")
                self.assertLessEqual(schema.file_size, ml_bundle.MAX_SCHEMA_ENTRY_BYTES)

    def test_file_and_bytes_loaders_agree_and_extension_is_irrelevant(self):
        bundle = self.bundles["hbos"]
        for filename in ("m.joblib", "m.skops", "m.bin"):
            with self.subTest(filename=filename):
                path = save_bundle(bundle, self.dir / filename)
                from_file = load_bundle(path)
                from_bytes = load_bundle_bytes(path.read_bytes())
                self.assertEqual(from_file.threshold, from_bytes.threshold)
                self.assertEqual(from_file.features, from_bytes.features)
                self.assertTrue(zipfile.is_zipfile(path))

    def test_save_bundle_refuses_overwrite_and_creates_parents(self):
        bundle = self.bundles["hbos"]
        path = save_bundle(bundle, self.dir / "a" / "b" / "m.joblib")
        with self.assertRaises(FileExistsError):
            save_bundle(bundle, path)
        before = path.read_bytes()
        save_bundle(bundle, path, overwrite=True)
        self.assertEqual(load_bundle(path).threshold, load_bundle_bytes(before).threshold)

    def test_cli_writes_skops_and_keeps_force_semantics(self):
        src = self.dir / "in.json"
        src.write_text(json.dumps({k: self.data[k] for k in ("api_id", "features", "baseline_windows")}), encoding="utf-8")
        out = self.dir / "cli.joblib"
        args = ["--detector", "hbos", "--input", str(src), "--output", str(out), "--params", '{"contamination": 0.1}']
        from contextlib import redirect_stderr, redirect_stdout
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(train_cli(args), 0)
            self.assertEqual(train_cli(args), 1)
            self.assertEqual(train_cli(args + ["--force"]), 0)
        self.assertTrue(zipfile.is_zipfile(out))
        self.assertEqual(load_bundle(out).detector_name, "hbos")

    def test_analyzer_model_bytes_source(self):
        blob = self.blobs["iforest"]
        by_bytes = run_analyzer(create_ml_analyzer(detector_name="iforest", model_bytes=blob), self.data)
        path = self.dir / "m.joblib"
        path.write_bytes(blob)
        by_path = run_analyzer(create_ml_analyzer(detector_name="iforest", model_path=path), self.data)
        self.assertEqual(by_bytes["status"], "ok", by_bytes)
        self.assertEqual((by_bytes["score"], by_bytes["threshold"]), (by_path["score"], by_path["threshold"]))
        with self.assertRaises(ValueError):
            create_ml_analyzer(detector_name="iforest")
        with self.assertRaises(ValueError):
            create_ml_analyzer(detector_name="iforest", model_path=path, model_bytes=blob)
        wrong = run_analyzer(create_ml_analyzer(detector_name="hbos", model_bytes=blob), self.data)
        self.assertEqual(wrong["status"], "unavailable")
        garbage = run_analyzer(create_ml_analyzer(detector_name="iforest", model_bytes=b"junk"), self.data)
        self.assertEqual(garbage["status"], "unavailable")


class UntrustedTypeTest(BundleSecurityBase):
    def test_custom_class_and_function_in_params_or_model_are_rejected_unexecuted(self):
        def with_params(value):
            raw = self.raw("hbos")
            raw["params"] = {"x": value}
            return skops_io.dumps(raw)

        def with_model_attr():
            raw = self.raw("hbos")
            raw["model"].extra_ = MarkerClass()
            return skops_io.dumps(raw)

        SENTINEL.clear()  # constructing the sentinel-bearing class below is not a load
        payloads = {"class in params": with_params(MarkerClass()), "function in params": with_params(marker_function),
                    "class in model": with_model_attr()}
        SENTINEL.clear()
        for label, blob in payloads.items():
            for kwargs in ({}, {"detector_name": "hbos"}):
                with self.subTest(label=label, **kwargs):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy, self.assertRaises(BundleError) as caught:
                        load_bundle_bytes(blob, **kwargs)
                    self.assertIn("untrusted", str(caught.exception))
                    loads_spy.assert_not_called()  # unknown type: loads itself is never invoked
                    self.assertEqual(SENTINEL, [])

    def test_every_loads_call_receives_exactly_the_hardcoded_list(self):
        for name in ("iforest", "hbos"):
            for kwargs in ({}, {"detector_name": name}):
                with self.subTest(detector=name, **kwargs):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy:
                        load_bundle_bytes(self.blobs[name], **kwargs)
                    self.assertEqual(loads_spy.call_count, 1)
                    trusted = loads_spy.call_args.kwargs["trusted"]
                    self.assertIs(type(trusted), list)
                    self.assertEqual(trusted, list(TRUSTED_TYPES_BY_DETECTOR[name]))
                    self.assertIsNot(trusted, TRUSTED_TYPES_BY_DETECTOR[name])
                    self.assertEqual(len(loads_spy.call_args.args), 1)

    def test_loads_trusted_is_never_derived_from_the_payload(self):
        # A payload whose untrusted set equals the constants is accepted, but a superset never widens trust.
        raw = self.raw("hbos")
        raw["params"] = {"x": MarkerClass()}
        SENTINEL.clear()
        blob = skops_io.dumps(raw)
        inspect, loads = self.spies()
        with inspect, loads as loads_spy, self.assertRaises(BundleError):
            load_bundle_bytes(blob)
        loads_spy.assert_not_called()

    def test_selector_and_mixed_roots_and_subclass(self):
        with self.assertRaises(BundleError):
            load_bundle_bytes(self.blobs["hbos"], detector_name="nope")
        for bad in (None.__class__, 5, "os.system", "pyod.models.hbos.HBOS"):
            with self.subTest(bad=bad), self.assertRaises(BundleError):
                load_bundle_bytes(self.blobs["hbos"], detector_name=bad)
        # explicit HBOS against an IForest payload
        inspect, loads = self.spies()
        with inspect, loads as loads_spy, self.assertRaises(BundleError):
            load_bundle_bytes(self.blobs["iforest"], detector_name="hbos")
        loads_spy.assert_not_called()
        inspect, loads = self.spies()
        with inspect, loads as loads_spy, self.assertRaises(BundleError):
            load_bundle_bytes(self.blobs["hbos"], detector_name="iforest")
        loads_spy.assert_not_called()
        # two different roots mixed in one payload, with and without an explicit selector
        mixed = self.raw("iforest")
        mixed["params"] = {"other": self.raw("hbos")["model"]}
        blob = skops_io.dumps(mixed)
        for kwargs in ({}, {"detector_name": "iforest"}, {"detector_name": "hbos"}):
            with self.subTest(mixed=kwargs):
                inspect, loads = self.spies()
                with inspect, loads as loads_spy, self.assertRaises(BundleError):
                    load_bundle_bytes(blob, **kwargs)
                loads_spy.assert_not_called()
        # a subclass of IForest is a different concrete type and is not trusted
        sub = SubIForest(contamination=0.1, random_state=0)
        sub.fit(np.asarray(self.data["baseline_windows"], dtype=float))
        raw = self.raw("iforest")
        raw["model"] = sub
        raw["threshold"] = float(sub.threshold_)
        subclass_blob = skops_io.dumps(raw)
        self.assertIn(f"{SubIForest.__module__}.SubIForest", skops_io.get_untrusted_types(data=subclass_blob))
        for kwargs in ({}, {"detector_name": "iforest"}):
            with self.subTest(subclass=kwargs):
                inspect, loads = self.spies()
                with inspect, loads as loads_spy, self.assertRaises(BundleError):
                    load_bundle_bytes(subclass_blob, **kwargs)
                loads_spy.assert_not_called()

    def test_garbage_empty_truncated_and_pickle_payloads(self):
        good = self.blobs["iforest"]
        # Legacy pickle created but NEVER loaded.
        legacy = pickle.dumps({"schema_version": 1, "model": print, "payload": "x"})
        cases = {"empty": b"", "garbage": b"not a skops file at all", "truncated half": good[:len(good) // 2],
                 "truncated tail": good[:-30], "pickle": legacy, "zip magic only": b"PK\x03\x04",
                 "non bytes": None, "text": "text"}
        for label, payload in cases.items():
            with self.subTest(label=label):
                inspect, loads = self.spies()
                with inspect, loads as loads_spy, self.assertRaises(BundleError):
                    load_bundle_bytes(payload)
                loads_spy.assert_not_called()
        path = self.dir / "legacy.joblib"
        path.write_bytes(legacy)
        with self.assertRaises(BundleError):
            load_bundle(path)
        with self.assertRaises(BundleError):
            load_bundle(self.dir / "missing.joblib")
        flipped = bytearray(good)
        flipped[len(flipped) // 2] ^= 0xFF
        with self.assertRaises(BundleError):
            load_bundle_bytes(bytes(flipped))


class TamperedBundleTest(BundleSecurityBase):
    """Every payload below deserializes fine under skops; only the structural validation can reject it."""

    def reject(self, raw, **kwargs):
        blob = skops_io.dumps(raw)
        with self.assertRaises(BundleError):
            load_bundle_bytes(blob, **kwargs)

    def test_good_baseline_is_accepted(self):
        load_bundle_bytes(skops_io.dumps(self.raw()))

    def test_scalar_and_metadata_tampering(self):
        cases = {
            "missing key": lambda r: r.pop("api_id"),
            "missing model": lambda r: r.pop("model"),
            "schema bool": lambda r: r.update(schema_version=True),
            "schema version 3": lambda r: r.update(schema_version=3),
            "schema string": lambda r: r.update(schema_version="1"),
            "schema float": lambda r: r.update(schema_version=1.0),
            "api_id int": lambda r: r.update(api_id=5),
            "api_id empty": lambda r: r.update(api_id=""),
            "features empty list": lambda r: r.update(features=[]),
            "features blank name": lambda r: r.update(features=["", "b", "c"]),
            "features duplicate": lambda r: r.update(features=["a", "a", "b"]),
            "features non-str": lambda r: r.update(features=["a", 1, "c"]),
            "features tuple": lambda r: r.update(features=("a", "b", "c")),
            "features count vs model": lambda r: r.update(features=r["features"] + ["extra"]),
            "threshold shifted": lambda r: r.update(threshold=r["threshold"] + 1.0),
            "threshold nan": lambda r: r.update(threshold=float("nan")),
            "threshold inf": lambda r: r.update(threshold=float("inf")),
            "threshold bool": lambda r: r.update(threshold=True),
            "threshold str": lambda r: r.update(threshold="1.0"),
            "trained_windows bool": lambda r: r.update(trained_windows=True),
            "trained_windows zero": lambda r: r.update(trained_windows=0),
            "trained_windows negative": lambda r: r.update(trained_windows=-3),
            "trained_windows str": lambda r: r.update(trained_windows="5"),
            "trained_windows float": lambda r: r.update(trained_windows=5.0),
            "pyod_version int": lambda r: r.update(pyod_version=3),
            "sklearn_version None": lambda r: r.update(sklearn_version=None),
            "numpy_version int": lambda r: r.update(numpy_version=2),
            "joblib_version list": lambda r: r.update(joblib_version=[]),
            "params list": lambda r: r.update(params=[]),
            "params int key": lambda r: r.update(params={1: 2}),
            "threshold_source wrong": lambda r: r.update(threshold_source="other"),
            "threshold_validated int": lambda r: r.update(threshold_validated=1),
            "threshold_validated None": lambda r: r.update(threshold_validated=None),
            "detector unknown": lambda r: r.update(detector_name="knn"),
            "detector not str": lambda r: r.update(detector_name=1),
            "detector vs model mismatch": lambda r: r.update(detector_name="hbos"),
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                raw = self.raw("iforest")
                change(raw)
                try:
                    blob = skops_io.dumps(raw)
                except Exception as failure:  # not even serializable: cannot reach the loader at all
                    self.skipTest(f"{label}: skops refuses to serialize ({type(failure).__name__})")
                with self.assertRaises(BundleError):
                    load_bundle_bytes(blob)

    def test_model_tampering(self):
        def model_threshold(value):
            def change(raw):
                raw["model"].threshold_ = value
                raw["threshold"] = value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
            return change

        cases = {
            "model threshold nan": model_threshold(float("nan")),
            "model threshold bool": model_threshold(True),
            "model threshold str": model_threshold("x"),
            "model threshold mismatch": lambda r: setattr(r["model"], "threshold_", r["threshold"] + 0.5),
            "model not a detector": lambda r: r.update(model={"decision_function": 1}),
            "model is a string": lambda r: r.update(model="IForest"),
            "model is None": lambda r: r.update(model=None),
            "model trained width wrong": lambda r: setattr(r["model"], "bin_edges_", np.zeros((11, 99))),
            "model without threshold_": lambda r: delattr(r["model"], "threshold_"),
        }
        for label, change in cases.items():
            with self.subTest(label=label):
                raw = self.raw("hbos")
                change(raw)
                raw["detector_name"] = "hbos"
                try:
                    blob = skops_io.dumps(raw)
                except Exception as failure:
                    self.skipTest(f"{label}: skops refuses to serialize ({type(failure).__name__})")
                with self.assertRaises(BundleError):
                    load_bundle_bytes(blob, detector_name="hbos")

    def test_non_dict_payload_and_wrong_concrete_class(self):
        for value in (["x"], 5, "bundle", None):
            with self.subTest(value=value), self.assertRaises(BundleError):
                load_bundle_bytes(skops_io.dumps(value), detector_name="hbos")
        raw = self.raw("iforest")
        raw["model"] = self.raw("hbos")["model"]  # HBOS object under an iforest label
        with self.assertRaises(BundleError):
            load_bundle_bytes(skops_io.dumps(raw), detector_name="iforest")
        raw["detector_name"] = "hbos"
        with self.assertRaises(BundleError):
            load_bundle_bytes(skops_io.dumps(raw), detector_name="iforest")

    def test_dump_validates_before_serializing(self):
        bundle = copy.copy(self.bundles["hbos"])
        bundle.threshold = bundle.threshold + 1.0
        with self.assertRaises(BundleError):
            dump_bundle_bytes(bundle)
        with self.assertRaises(BundleError):
            save_bundle(bundle, self.dir / "bad.skops")
        self.assertFalse((self.dir / "bad.skops").exists())


class ResourceLimitTest(BundleSecurityBase):
    def make_zip(self, entries, compression=zipfile.ZIP_STORED):
        buffer = io.BytesIO()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # duplicate-name warning
            with zipfile.ZipFile(buffer, "w", compression) as archive:
                for name, content in entries:
                    archive.writestr(name, content)
        return buffer.getvalue()

    def test_upload_cap_rejected_before_inspection(self):
        blob = self.blobs["hbos"]
        self.assert_rejected_before_inspection(blob, max_upload_bytes=len(blob) - 1)
        self.assertEqual(load_bundle_bytes(blob, max_upload_bytes=len(blob)).detector_name, "hbos")  # exact boundary
        self.assertEqual(ml_bundle.MAX_UPLOAD_BYTES, 6_000_000)

    def test_documented_limits(self):
        self.assertEqual((ml_bundle.MAX_UNCOMPRESSED_TOTAL_BYTES, ml_bundle.MAX_ZIP_ENTRIES,
                          ml_bundle.MAX_SCHEMA_ENTRY_BYTES), (64_000_000, 4096, 8_000_000))

    def test_entry_count_cap(self):
        blob = self.blobs["hbos"]
        with patch.object(ml_bundle, "MAX_ZIP_ENTRIES", 3):
            self.assert_rejected_before_inspection(blob)
        with patch.object(ml_bundle, "MAX_ZIP_ENTRIES", 4096):
            many = self.make_zip([("schema.json", b"{}")] + [(f"{i}.npy", b"x") for i in range(4096)])
            self.assert_rejected_before_inspection(many)

    def test_schema_size_cap(self):
        with patch.object(ml_bundle, "MAX_SCHEMA_ENTRY_BYTES", 100):
            self.assert_rejected_before_inspection(self.blobs["hbos"])
        big = self.make_zip([("schema.json", b" " * (ml_bundle.MAX_SCHEMA_ENTRY_BYTES + 1))], zipfile.ZIP_DEFLATED)
        self.assertLess(len(big), 100_000)
        self.assert_rejected_before_inspection(big)

    def test_total_uncompressed_cap_and_zip_bomb(self):
        with patch.object(ml_bundle, "MAX_UNCOMPRESSED_TOTAL_BYTES", 1000):
            self.assert_rejected_before_inspection(self.blobs["hbos"])
        chunk = b"\0" * (ml_bundle.MAX_UNCOMPRESSED_TOTAL_BYTES // 2 + 1)
        bomb = self.make_zip([("schema.json", b"{}"), ("a.npy", chunk), ("b.npy", chunk)], zipfile.ZIP_DEFLATED)
        self.assertLess(len(bomb), 200_000)  # tiny on the wire, huge when expanded
        self.assert_rejected_before_inspection(bomb)

    def test_duplicate_entries_and_missing_schema_and_non_zip(self):
        self.assert_rejected_before_inspection(self.make_zip([("schema.json", b"{}"), ("schema.json", b"{}")]))
        self.assert_rejected_before_inspection(self.make_zip([("other.json", b"{}")]))
        self.assert_rejected_before_inspection(b"\x00" * 1000)

    def test_encrypted_flag_and_unsupported_compression(self):
        blob = bytearray(self.make_zip([("schema.json", b"{}")]))
        for marker in (b"PK\x03\x04", b"PK\x01\x02"):  # local header flags at +6, central directory flags at +8
            offset = blob.index(marker) + (6 if marker == b"PK\x03\x04" else 8)
            blob[offset] |= 0x01
        self.assert_rejected_before_inspection(bytes(blob))
        bzip = self.make_zip([("schema.json", b"{}")], zipfile.ZIP_BZIP2)
        self.assert_rejected_before_inspection(bzip)

    def test_size_checks_run_before_type_inspection_and_loads(self):
        # Even a valid, trusted archive is rejected without any skops inspection when over a limit.
        order = []
        with patch.object(skops_io, "get_untrusted_types", side_effect=lambda **k: order.append("inspect")), \
                patch.object(skops_io, "loads", side_effect=lambda *a, **k: order.append("loads")):
            with self.assertRaises(BundleError):
                load_bundle_bytes(self.blobs["hbos"], max_upload_bytes=10)
            with patch.object(ml_bundle, "MAX_ZIP_ENTRIES", 1), self.assertRaises(BundleError):
                load_bundle_bytes(self.blobs["hbos"])
        self.assertEqual(order, [])

    def test_declared_size_lie_is_caught_by_bounded_read(self):
        # Shrink the declared uncompressed size in the central directory only: real data is still read and counted.
        blob = bytearray(self.make_zip([("schema.json", b"A" * 5000)], zipfile.ZIP_DEFLATED))
        index = blob.index(b"PK\x01\x02")
        blob[index + 24:index + 28] = (10).to_bytes(4, "little")  # file_size field
        with patch.object(ml_bundle, "MAX_SCHEMA_ENTRY_BYTES", 100):
            self.assert_rejected_before_inspection(bytes(blob))


def holder(name, model):
    """Object that really stores the dimension attribute: PyOD's GMM/MCD expose means_/covariance_ as read-only
    properties delegating to the wrapped sklearn estimator (``detector_``)."""
    return model.detector_ if name in ("gmm", "mcd") else model


def _TRUE_FEATURE_COUNT_NAMES():
    return ml_bundle._TRUE_FEATURE_COUNT


def MlModelUploadLiteral():
    from ap_eye.ops.operations import MlModelUpload
    return MlModelUpload.model_fields["detector_name"].annotation.__args__


class DetectorRegistryConsistencyTest(unittest.TestCase):
    """The detector name list is duplicated in several modules; catch drift between them cheaply."""

    def test_detector_name_lists_agree_everywhere(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES, _CONSTRUCTORS
        from ap_eye.ops.ml_models import DETECTORS as ops_detectors
        from ap_eye.ops.operations import MlModelUpload

        names = set(DETECTOR_NAMES)
        self.assertEqual(names, set(_CONSTRUCTORS))
        self.assertEqual(names, set(TRUSTED_TYPES_BY_DETECTOR))
        self.assertEqual(names, set(ops_detectors))
        literal_values = set(MlModelUpload.model_fields["detector_name"].annotation.__args__)
        self.assertEqual(names, literal_values)
        self.assertEqual(names, set(_TRUE_FEATURE_COUNT_NAMES()))
        self.assertEqual(names, set(EXPECTED_TRUSTED))
        self.assertEqual(names, set(PARAMS))

    def test_ui_select_options_match_the_registry_in_order(self):
        import re
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES
        from ap_eye.ops.ml_models import DETECTORS as ops_detectors

        script = (Path(__file__).resolve().parents[1] / "ops" / "web" / "operations.js").read_text(encoding="utf-8")
        select = re.search(r'<select id="ml-models-detector">(.*?)</select>', script, re.S)
        self.assertIsNotNone(select)
        options = re.findall(r'<option value="([^"]+)">([^<]+)</option>', select.group(1))
        self.assertEqual([value for value, _label in options], list(DETECTOR_NAMES))
        self.assertTrue(all(value == label for value, label in options))
        self.assertEqual(list(ops_detectors), list(DETECTOR_NAMES))
        self.assertEqual(list(MlModelUploadLiteral()), list(DETECTOR_NAMES))


class ExtendedDetectorsTest(BundleSecurityBase):
    """ocsvm/pca/copod/ecod and gmm/inne/kpca/loda/mcd/qmcd/rgraph/cblof: same rigor as iforest/hbos.

    Each has a fixed skops footprint for the verified data/parameters (see analyzers/README.md); the expected
    type lists in EXPECTED_TRUSTED are hardcoded on purpose and never derived from the code under test.
    """

    def test_roundtrip_exact_and_untrusted_types_match_constants(self):
        rows = np.asarray(self.data["baseline_windows"] + [self.data["observed_window"]], dtype=float)
        for name in NEW_DETECTORS:
            with self.subTest(detector=name):
                original = self.bundles[name]
                blob = dump_bundle_bytes(original)
                self.assertEqual(set(skops_io.get_untrusted_types(data=blob)), set(EXPECTED_TRUSTED[name]))
                for kwargs in ({}, {"detector_name": name}):
                    loaded = load_bundle_bytes(blob, **kwargs)
                    self.assertEqual(loaded.detector_name, name)
                    self.assertEqual(loaded.threshold, original.threshold)
                    self.assertEqual(float(loaded.model.threshold_), float(original.model.threshold_))
                    np.testing.assert_array_equal(loaded.model.decision_function(rows),
                                                  original.model.decision_function(rows))
                    self.assertIs(type(loaded.model), type(original.model))

    def test_every_loads_call_receives_exactly_the_hardcoded_list(self):
        for name in NEW_DETECTORS:
            for kwargs in ({}, {"detector_name": name}):
                with self.subTest(detector=name, **kwargs):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy:
                        load_bundle_bytes(self.blobs[name], **kwargs)
                    self.assertEqual(loads_spy.call_count, 1)
                    trusted = loads_spy.call_args.kwargs["trusted"]
                    self.assertIs(type(trusted), list)
                    self.assertEqual(trusted, list(EXPECTED_TRUSTED[name]))

    def test_mismatched_detector_and_foreign_types_are_rejected_unexecuted(self):
        for name in NEW_DETECTORS:
            other = "hbos" if name != "hbos" else "ocsvm"
            for label, blob, kwargs in (("selector mismatch", self.blobs[name], {"detector_name": other}),
                                        ("other selector on this payload", self.blobs[other], {"detector_name": name})):
                with self.subTest(detector=name, case=label):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy, self.assertRaises(BundleError):
                        load_bundle_bytes(blob, **kwargs)
                    loads_spy.assert_not_called()
            with self.subTest(detector=name, case="foreign class in model"):
                raw = self.raw(name)
                raw["model"].extra_ = MarkerClass()
                SENTINEL.clear()
                blob = skops_io.dumps(raw)
                SENTINEL.clear()
                for kwargs in ({}, {"detector_name": name}):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy, self.assertRaises(BundleError) as caught:
                        load_bundle_bytes(blob, **kwargs)
                    self.assertIn("untrusted", str(caught.exception))
                    loads_spy.assert_not_called()
            with self.subTest(detector=name, case="mixed roots"):
                mixed = self.raw(name)
                mixed["params"] = {"other": self.raw(other)["model"]}
                blob = skops_io.dumps(mixed)
                for kwargs in ({}, {"detector_name": name}):
                    inspect, loads = self.spies()
                    with inspect, loads as loads_spy, self.assertRaises(BundleError):
                        load_bundle_bytes(blob, **kwargs)
                    loads_spy.assert_not_called()

    def test_tampered_dict_is_rejected_after_successful_deserialize(self):
        for name in NEW_DETECTORS:
            cases = {
                "threshold shifted": lambda r: r.update(threshold=r["threshold"] + 1.0),
                "threshold nan": lambda r: r.update(threshold=float("nan")),
                "features count vs model": lambda r: r.update(features=r["features"] + ["extra"]),
                "schema version 3": lambda r: r.update(schema_version=3),
                "detector label mismatch": lambda r: r.update(detector_name="hbos" if name != "hbos" else "ocsvm"),
                "detector unknown": lambda r: r.update(detector_name="knn"),
                "model threshold mismatch": lambda r: setattr(r["model"], "threshold_", r["threshold"] + 0.5),
                "model without threshold_": lambda r: delattr(r["model"], "threshold_"),
                "model not a detector": lambda r: r.update(model={"decision_function": 1}),
            }
            load_bundle_bytes(skops_io.dumps(self.raw(name)), detector_name=name)  # untampered baseline loads
            for label, change in cases.items():
                with self.subTest(detector=name, label=label):
                    raw = self.raw(name)
                    change(raw)
                    blob = skops_io.dumps(raw)
                    with self.assertRaises(BundleError):
                        load_bundle_bytes(blob, detector_name=name)

    def test_cli_trains_loadable_bundle_for_each_new_detector(self):
        from contextlib import redirect_stderr, redirect_stdout
        src = self.dir / "in.json"
        src.write_text(json.dumps({k: self.data[k] for k in ("api_id", "features", "baseline_windows")}),
                       encoding="utf-8")
        for name in NEW_DETECTORS:
            with self.subTest(detector=name):
                out = self.dir / f"{name}.skops"
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(train_cli(["--detector", name, "--input", str(src), "--output", str(out),
                                                "--params", '{"contamination": 0.1}']), 0)
                self.assertEqual(load_bundle(out).detector_name, name)


class TrueFeatureCountTest(BundleSecurityBase):
    """The model's real trained dimensionality (not the bundle's metadata) must match `features`, per detector."""

    ALL = ("iforest", "hbos") + NEW_DETECTORS

    def test_registry_covers_every_trusted_detector(self):
        self.assertEqual(set(ml_bundle._TRUE_FEATURE_COUNT), set(TRUSTED_TYPES_BY_DETECTOR))

    def test_extractor_reports_real_training_width_for_every_detector(self):
        width = len(self.data["features"])
        for name in self.ALL:
            with self.subTest(detector=name):
                self.assertEqual(ml_bundle._TRUE_FEATURE_COUNT[name](self.bundles[name].model), width)

    def test_declared_features_one_fewer_or_one_more_than_trained_are_rejected(self):
        for name in self.ALL:
            load_bundle_bytes(skops_io.dumps(self.raw(name)), detector_name=name)  # untampered baseline loads
            for label, change in (("N-1", lambda r: r.update(features=r["features"][:-1])),
                                  ("N+1", lambda r: r.update(features=r["features"] + ["extra"]))):
                with self.subTest(detector=name, case=label):
                    raw = self.raw(name)
                    change(raw)
                    with self.assertRaises(BundleError):
                        load_bundle_bytes(skops_io.dumps(raw), detector_name=name)

    def test_model_missing_its_dimension_attribute_fails_closed(self):
        for name, attr in (("iforest", "detector_"), ("hbos", "bin_edges_"), ("ocsvm", "detector_"),
                           ("pca", "detector_"), ("copod", "X_train"), ("ecod", "X_train"),
                           ("gmm", "means_"), ("inne", "_centroids"), ("kpca", "kpca"), ("loda", "projections_"),
                           ("mcd", "covariance_"), ("qmcd", "_fitted_data"), ("rgraph", "X_train"),
                           ("cblof", "cluster_centers_")):
            with self.subTest(detector=name):
                raw = self.raw(name)
                delattr(holder(name, raw["model"]), attr)
                with self.assertRaises(BundleError):
                    ml_bundle._validate_bundle_dict(raw)

    def test_unregistered_detector_is_rejected_not_skipped(self):
        with patch.dict(ml_bundle._TRUE_FEATURE_COUNT, clear=True):
            with self.assertRaises(BundleError):
                load_bundle_bytes(self.blobs["hbos"], detector_name="hbos")

    def test_hbos_silent_wrong_width_scoring_is_prevented_end_to_end(self):
        rng = np.random.RandomState(0)
        model = HBOS(contamination=0.1).fit(rng.rand(30, 3))
        self.assertFalse(hasattr(model, "n_features_in_"))
        # The underlying hazard: HBOS happily scores a 2-column row although trained on 3 columns.
        self.assertEqual(model.decision_function(rng.rand(1, 2)).shape, (1,))
        raw = self.raw("hbos")
        raw.update(model=model, features=["a", "b"], threshold=float(model.threshold_))
        with self.assertRaises(BundleError):
            load_bundle_bytes(skops_io.dumps(raw), detector_name="hbos")
        raw.update(features=["a", "b", "c"])  # matching metadata loads fine
        self.assertEqual(load_bundle_bytes(skops_io.dumps(raw), detector_name="hbos").features, ["a", "b", "c"])


class AddedDetectorFeatureCountTest(BundleSecurityBase):
    """gmm/inne/kpca/loda/mcd/qmcd/rgraph/cblof: each true feature extractor, wrong metadata and bad attributes."""

    # (detector, dimension-carrying attribute, builder of a same-shaped attribute with a wrong trained width of 99)
    WIDE = {"gmm": ("means_", lambda: np.zeros((2, 99))), "inne": ("_centroids", lambda: np.zeros((2, 3, 99))),
            "loda": ("projections_", lambda: np.zeros((5, 99))), "mcd": ("covariance_", lambda: np.zeros((99, 99))),
            "qmcd": ("_fitted_data", lambda: np.zeros((4, 99))), "rgraph": ("X_train", lambda: np.zeros((4, 99))),
            "cblof": ("cluster_centers_", lambda: np.zeros((8, 99)))}
    four: dict = {}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from ap_eye.analyzers.ml_default_bundle import DEFAULT_API_ID, SYNTHETIC_BASELINE_WINDOWS
        from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
        cls.window_features = list(WINDOW_FEATURES)
        with TemporaryDirectory() as tmp:
            for name in ADDED:
                cls.four[name] = train_bundle(detector_name=name, features=cls.window_features, api_id=DEFAULT_API_ID,
                                              baseline_windows=SYNTHETIC_BASELINE_WINDOWS, params=PARAMS[name],
                                              output_path=Path(tmp) / f"{name}.skops")

    def test_extractor_reads_the_dimension_attribute_for_three_and_four_features(self):
        sources = {"gmm": lambda m: m.means_.shape[1], "inne": lambda m: m._centroids.shape[2],
                   "kpca": lambda m: m.kpca.n_features_in_, "loda": lambda m: m.projections_.shape[1],
                   "mcd": lambda m: m.covariance_.shape[0], "qmcd": lambda m: m._fitted_data.shape[1],
                   "rgraph": lambda m: m.X_train.shape[1], "cblof": lambda m: m.cluster_centers_.shape[1]}
        for name in ADDED:
            with self.subTest(detector=name):
                for bundle, width in ((self.bundles[name], 3), (self.four[name], 4)):
                    self.assertEqual(ml_bundle._TRUE_FEATURE_COUNT[name](bundle.model), width)
                    self.assertEqual(sources[name](bundle.model), width)
                    self.assertEqual(len(bundle.features), width)

    def test_wrong_feature_metadata_is_rejected_before_any_scoring(self):
        for name in ADDED:
            for label, bundle, declared in (("4 trained, 3 declared", self.four[name], ["a", "b", "c"]),
                                            ("3 trained, 4 declared", self.bundles[name], ["a", "b", "c", "d"]),
                                            ("3 trained, 2 declared", self.bundles[name], ["a", "b"])):
                with self.subTest(detector=name, case=label):
                    raw = copy.deepcopy(bundle.to_dict())
                    raw["features"] = declared
                    with patch.object(type(raw["model"]), "decision_function", side_effect=AssertionError("scored")):
                        with self.assertRaises(BundleError):
                            ml_bundle._validate_bundle_dict(raw)
                        with self.assertRaises(BundleError):
                            load_bundle_bytes(skops_io.dumps(raw), detector_name=name)

    def test_model_with_wrong_true_width_but_matching_metadata_is_rejected(self):
        for name, (attr, wide) in self.WIDE.items():
            with self.subTest(detector=name):
                raw = self.raw(name)
                setattr(holder(name, raw["model"]), attr, wide())
                with self.assertRaises(BundleError):
                    ml_bundle._validate_bundle_dict(raw)
        raw = self.raw("kpca")
        raw["model"].kpca.n_features_in_ = 99
        with self.assertRaises(BundleError):
            ml_bundle._validate_bundle_dict(raw)

    def test_missing_or_unusable_dimension_attribute_fails_closed(self):
        for name, attr in (("gmm", "means_"), ("inne", "_centroids"), ("kpca", "kpca"), ("loda", "projections_"),
                           ("mcd", "covariance_"), ("qmcd", "_fitted_data"), ("rgraph", "X_train"),
                           ("cblof", "cluster_centers_")):
            for label, value in (("missing", ml_bundle), ("None", None), ("scalar", 5), ("0-d array", np.zeros(())),
                                 ("string", "x")):
                with self.subTest(detector=name, attr=attr, value=label):
                    raw = self.raw(name)
                    if value is ml_bundle:
                        delattr(holder(name, raw["model"]), attr)
                    else:
                        setattr(holder(name, raw["model"]), attr, value)
                    with self.assertRaises(BundleError):
                        ml_bundle._validate_bundle_dict(raw)
        raw = self.raw("kpca")
        del raw["model"].kpca.n_features_in_
        with self.assertRaises(BundleError):
            ml_bundle._validate_bundle_dict(raw)

    def test_each_detector_roundtrips_four_features_and_scores_a_single_real_row(self):
        row = np.asarray([[58, 0.9, 5.0, 0.02]], dtype=float)
        for name in ADDED:
            with self.subTest(detector=name):
                original = self.four[name]
                blob = dump_bundle_bytes(original)
                self.assertEqual(set(skops_io.get_untrusted_types(data=blob)), set(EXPECTED_TRUSTED[name]))
                loaded = load_bundle_bytes(blob, detector_name=name)
                self.assertEqual(loaded.features, self.window_features)
                loaded_score = loaded.model.decision_function(row)
                np.testing.assert_array_equal(loaded_score, original.model.decision_function(row))
                self.assertEqual(loaded_score.shape, (1,))
                self.assertTrue(np.isfinite(loaded_score).all() and np.isfinite(loaded.threshold))


    def test_cblof_default_extractor_and_exact_trusted_type_on_production_window(self):
        from skops.io import get_untrusted_types
        for seed in range(6):
            with self.subTest(seed=seed):
                model = train_bundle_model("cblof", seed)
                self.assertEqual(model.cluster_centers_.shape, (8, 4))
                self.assertEqual(ml_bundle._TRUE_FEATURE_COUNT["cblof"](model), 4)
                self.assertEqual(set(get_untrusted_types(data=skops_io.dumps(model))), {"pyod.models.cblof.CBLOF"})
                self.assertEqual(model.decision_function(np.asarray([[58, 0.9, 5.0, 0.02]], dtype=float)).shape, (1,))
        self.assertEqual(TRUSTED_TYPES_BY_DETECTOR["cblof"], ("pyod.models.cblof.CBLOF",))


def train_bundle_model(name, seed):
    """Fit a default-parameter detector on the exact production 24x4 baseline (no trust/validation involved)."""
    import importlib
    from ap_eye.analyzers.ml_default_bundle import SYNTHETIC_BASELINE_WINDOWS
    cls = {"cblof": ("cblof", "CBLOF")}[name]
    model = getattr(importlib.import_module(f"pyod.models.{cls[0]}"), cls[1])(contamination=0.1, random_state=seed)
    return model.fit(np.asarray(SYNTHETIC_BASELINE_WINDOWS, dtype=float))


class PyodExclusionTest(unittest.TestCase):
    """Documentation-as-code for PyOD detectors evaluated and deliberately NOT registered.

    Facts verified with pyod 3.6.8 / sklearn 1.9.1 / skops 0.16.0; a pyod/sklearn upgrade that changes one of them
    should fail here so the README exclusion table and registry get re-reviewed rather than silently drifting.
    """

    @staticmethod
    def fit(module, cls_name, rows, cols, seed=0, **params):
        import importlib
        model = getattr(importlib.import_module(f"pyod.models.{module}"), cls_name)(**params)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return model.fit(np.random.RandomState(seed).rand(rows, cols))

    @staticmethod
    def types(model):
        return set(skops_io.get_untrusted_types(data=skops_io.dumps(model)))

    def test_nothing_excluded_is_registered(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES
        for name in ("abod", "kde", "sampling", "loci", "rod", "sos", "cof", "sod", "lmdd", "mad", "knn", "lof"):
            with self.subTest(detector=name):
                self.assertNotIn(name, DETECTOR_NAMES)
                self.assertNotIn(name, TRUSTED_TYPES_BY_DETECTOR)
                self.assertNotIn(name, ml_bundle._TRUE_FEATURE_COUNT)

    def test_abod_kde_sampling_types_vary_with_data_or_parameters(self):
        small, large = self.types(self.fit("abod", "ABOD", 10, 4)), self.types(self.fit("abod", "ABOD", 30, 4))
        self.assertEqual(small, {"pyod.models.abod.ABOD"})
        self.assertGreater(large, small)
        self.assertIn("sklearn.neighbors._kd_tree.KDTree", large)
        kde_default, kde_ball = (self.types(self.fit("kde", "KDE", 24, 4, **p)) for p in ({}, {"algorithm": "ball_tree"}))
        self.assertIn("sklearn.neighbors._kd_tree.KDTree", kde_default)
        self.assertIn("sklearn.neighbors._ball_tree.BallTree", kde_ball)
        self.assertNotEqual(kde_default, kde_ball)
        sample_default, sample_manhattan = (self.types(self.fit("sampling", "Sampling", 24, 4, **p))
                                            for p in ({}, {"metric": "manhattan"}))
        self.assertIn("sklearn.metrics._dist_metrics.EuclideanDistance64", sample_default)
        self.assertIn("sklearn.metrics._dist_metrics.ManhattanDistance64", sample_manhattan)

    def test_loci_and_sos_score_wrong_width_rows_silently_and_expose_no_width(self):
        for module, cls_name in (("loci", "LOCI"), ("sos", "SOS")):
            with self.subTest(detector=module):
                model = self.fit(module, cls_name, 24, 4)
                self.assertEqual(len(self.types(model)), 1)
                self.assertEqual([k for k, v in vars(model).items() if 4 in getattr(v, "shape", ())], [])
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    self.assertEqual(model.decision_function(np.random.RandomState(1).rand(1, 3)).shape, (1,))

    def test_rod_has_no_width_attribute_and_is_silent_for_some_trained_widths(self):
        wide = self.fit("rod", "ROD", 24, 4)
        self.assertEqual([k for k, v in vars(wide).items() if 4 in getattr(v, "shape", ())], [])
        with self.assertRaises(ValueError):
            wide.decision_function(np.random.RandomState(1).rand(1, 3))
        narrow = self.fit("rod", "ROD", 60, 3)
        self.assertEqual(narrow.decision_function(np.random.RandomState(1).rand(1, 2)).shape, (1,))

    def test_cof_and_sod_fit_and_type_are_valid_but_one_row_serving_scoring_fails(self):
        """COF/SOD are excluded for the one-row contract (ml_screening scores decision_function([observed])[0]),
        not because fit or the skops type footprint is bad. Both reproduced on 24x4 and 40x4 data."""
        for rows in (24, 40):
            cof = self.fit("cof", "COF", rows, 4)
            sod = self.fit("sod", "SOD", rows, 4)
            self.assertEqual(self.types(cof), {"pyod.models.cof.COF"})
            self.assertEqual(self.types(sod), {"pyod.models.sod.SOD"})
            one_row = np.random.RandomState(1).rand(1, 4)
            with self.subTest(detector="cof", rows=rows), self.assertRaises(IndexError):
                cof.decision_function(one_row)
            with self.subTest(detector="sod", rows=rows), self.assertRaisesRegex(ValueError, "n_neighbors"):
                sod.decision_function(one_row)

    def test_cblof_is_supported_and_only_tiny_fit_sets_fail(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES
        self.assertIn("cblof", DETECTOR_NAMES)
        for rows in (5, 8):  # below the fit boundary; the production fixture has 24 rows
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.fit("cblof", "CBLOF", rows, 4, random_state=0)
        for rows in (10, 24, 100):  # random_state=0 pinned: default None flakes (~4%) on 100x4 (#297)
            model = self.fit("cblof", "CBLOF", rows, 4, random_state=0)
            self.assertEqual(self.types(model), {"pyod.models.cblof.CBLOF"})
            self.assertEqual(model.decision_function(np.random.RandomState(1).rand(1, 4)).shape, (1,))

    def test_lmdd_cannot_be_serialized_and_mad_is_univariate(self):
        with self.assertRaisesRegex(TypeError, "generator"):
            skops_io.dumps(self.fit("lmdd", "LMDD", 24, 4))
        with self.assertRaisesRegex(ValueError, "univariate"):
            self.fit("mad", "MAD", 24, 4)
        self.fit("mad", "MAD", 24, 1)


class KnnExclusionTest(unittest.TestCase):
    """Documentation-as-code: KNN is evaluated and deliberately NOT supported.

    KNN's skops untrusted-types set depends on hyperparameters (metric -> EuclideanDistance64 / ManhattanDistance64,
    algorithm -> KDTree / BallTree), so a single fixed allowlist tuple would either reject valid admin-trained
    models or be widened to a union of types never verified together. Do not add KNN to the registry without
    designing a per-configuration allowlist first (see analyzers/README.md).
    """

    @staticmethod
    def untrusted(**params):
        from pyod.models.knn import KNN
        model = KNN(**params).fit(np.random.RandomState(0).rand(24, 4))
        return set(skops_io.get_untrusted_types(data=skops_io.dumps(model)))

    def test_knn_types_vary_with_hyperparameters_and_knn_is_excluded(self):
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES, check_detector_name
        default = self.untrusted()
        self.assertNotEqual(default, self.untrusted(metric="manhattan"))
        self.assertNotEqual(default, self.untrusted(algorithm="ball_tree"))
        self.assertIn("pyod.models.knn.KNN", default)
        self.assertNotIn("knn", DETECTOR_NAMES)
        self.assertNotIn("knn", TRUSTED_TYPES_BY_DETECTOR)
        with self.assertRaises(ValueError):
            check_detector_name("knn")

    def test_lof_footprint_depends_on_data_size_and_lof_is_excluded(self):
        from pyod.models.lof import LOF
        from ap_eye.analyzers.ml_detectors import DETECTOR_NAMES

        def types(rows, cols):
            model = LOF().fit(np.random.RandomState(0).rand(rows, cols))
            return set(skops_io.get_untrusted_types(data=skops_io.dumps(model)))

        self.assertEqual(types(24, 4), {"pyod.models.lof.LOF"})  # brute-force fallback on tiny data
        self.assertGreater(types(60, 3), {"pyod.models.lof.LOF"})  # adds EuclideanDistance64 + KDTree
        self.assertNotIn("lof", DETECTOR_NAMES)
        self.assertNotIn("lof", TRUSTED_TYPES_BY_DETECTOR)


class RequestFeatureSchemaBundleTests(unittest.TestCase):
    """Bundle format ``schema_version=2`` and feature schema ``ap-eye.ml-request-features/2`` are different concepts."""

    def request_training(self):
        from ap_eye.tests.test_ml_request_unit import API, synthetic_training
        return API, synthetic_training()

    def test_format_version_and_feature_schema_are_independent_and_dimension_is_the_real_one(self):
        from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        api, training = self.request_training()
        with TemporaryDirectory() as tmp:
            window = train_bundle(detector_name="iforest", features=["a", "b"], api_id=api, params={"random_state": 0},
                                  baseline_windows=[[i, i % 3] for i in range(20)], output_path=Path(tmp) / "w.skops")
            request, _ = train_request_bundle(detector_name="iforest", api_id=api, requests=training,
                                              params={"random_state": 0}, output_path=Path(tmp) / "r.skops")
            self.assertEqual((2, 2), (window.schema_version, request.schema_version))      # one bundle format...
            self.assertNotEqual(window.feature_schema, request.feature_schema)               # ...two feature contracts
            loaded = load_bundle(Path(tmp) / "r.skops")
            self.assertEqual((REQUEST_FEATURE_SCHEMA, list(ESTIMATOR_FEATURES), 16),
                             (loaded.feature_schema, loaded.features, loaded.model.n_features_in_))

    def test_a_forged_v2_claim_is_rejected_whatever_the_model_really_was_trained_on(self):
        from ap_eye.analyzers.ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA
        from ap_eye.analyzers.train_ml_screening import train_request_bundle
        api, training = self.request_training()
        with TemporaryDirectory() as tmp:
            ablation, _ = train_request_bundle(detector_name="iforest", api_id=api, requests=training,
                                               params={"random_state": 0}, output_path=Path(tmp) / "a.skops",
                                               ablation_exclude=("owner_is_other",))
            forged = ablation.to_dict()  # a 14-column model relabelled as the 16-column production contract
            forged.update(features=list(ESTIMATOR_FEATURES), feature_schema=REQUEST_FEATURE_SCHEMA)
            with self.assertRaisesRegex(BundleError, "feature"):
                load_bundle_bytes(skops_io.dumps(forged), detector_name="iforest")
            for key, value in (("feature_schema", ""), ("unit", ""), ("feature_schema", 7)):
                broken = ablation.to_dict()
                broken[key] = value
                with self.assertRaises(BundleError):
                    load_bundle_bytes(skops_io.dumps(broken), detector_name="iforest")


if __name__ == "__main__":
    unittest.main()
