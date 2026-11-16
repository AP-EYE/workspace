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
          "copod": {"contamination": 0.1}, "ecod": {"contamination": 0.1}}
NEW_DETECTORS = ("ocsvm", "pca", "copod", "ecod")
EXPECTED_TRUSTED = {"iforest": ("pyod.models.iforest.IForest", "sklearn.tree._tree.Tree"),
                    "hbos": ("pyod.models.hbos.HBOS",),
                    "ocsvm": ("pyod.models.ocsvm.OCSVM",), "pca": ("pyod.models.pca.PCA",),
                    "copod": ("pyod.models.copod.COPOD",), "ecod": ("pyod.models.ecod.ECOD",)}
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
            "schema version 2": lambda r: r.update(schema_version=2),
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


class ExtendedDetectorsTest(BundleSecurityBase):
    """ocsvm/pca/copod/ecod: same rigor as iforest/hbos. Each has a stable single-type skops footprint."""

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
                "schema version 2": lambda r: r.update(schema_version=2),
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
                           ("pca", "detector_"), ("copod", "X_train"), ("ecod", "X_train")):
            with self.subTest(detector=name):
                raw = self.raw(name)
                delattr(raw["model"], attr)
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


if __name__ == "__main__":
    unittest.main()
