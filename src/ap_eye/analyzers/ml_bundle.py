"""Trained-detector bundle: structure, validation, save and load (#175).

Bundles are skops archives (no pickle/joblib deserialization). Loading trusts only a hardcoded,
per-detector allowlist of types; an archive containing any other type is rejected before it is loaded.
Archive size limits are checked before skops inspects the archive.
"""

from __future__ import annotations

import io
import math
import numbers
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

# Schema 2 (per-request ML): bundles carry the sample ``unit`` and a ``feature_schema`` id. Schema 1 bundles were
# trained on 300 s aggregate windows (4D/17D) and are rejected: they cannot score one request.
SCHEMA_VERSION = 2
LEGACY_WINDOW_SCHEMA_VERSION = 1
THRESHOLD_SOURCE = "pyod.threshold_"
# Threshold frozen from a held-out normal calibration split: the (1 - fp_budget) quantile of its decision scores.
# Source format ``calibration-quantile/fp=<budget>/n=<calibration rows>``; model.threshold_ is set to the same value
# so serving (score > threshold_) and bundle.threshold stay one number (never silently overwritten).
_CALIBRATED_SOURCE_RE = re.compile(r"^calibration-quantile/fp=(0\.\d+|1)/n=[1-9]\d*$")


def calibrated_threshold_source(fp_budget: float, rows: int) -> str:
    return f"calibration-quantile/fp={fp_budget:g}/n={int(rows)}"


def is_valid_threshold_source(value: Any) -> bool:
    return isinstance(value, str) and (value == THRESHOLD_SOURCE or bool(_CALIBRATED_SOURCE_RE.match(value)))
BUNDLE_KEYS = ("schema_version", "model", "detector_name", "features", "api_id", "trained_windows", "pyod_version",
               "sklearn_version", "numpy_version", "joblib_version", "params", "threshold", "threshold_source",
               "threshold_validated", "unit", "feature_schema")

# Fixed allowlists taken from a probe of trusted, freshly trained detectors (skops.io.get_untrusted_types).
# KNN and LOF are intentionally absent (LOF: footprint depends on data size/algorithm, same cause): its untrusted-types set varies with hyperparameters (metric -> EuclideanDistance64 /
# ManhattanDistance64; algorithm -> KDTree / BallTree), so no single fixed tuple is both complete and verified.
# Also excluded (see ml_detectors.py for the full list and reasons): abod/kde/sampling (same type instability),
# loci/rod/sos (no feature-count extractor), lmdd/mad (unserializable/univariate), cof/sod (fail the one-row
# decision_function contract). CBLOF is supported for default parameters only. Verified with pyod 3.6.8 / sklearn 1.9.1 / skops 0.16.0.
# Never extended from uploaded content. The first entry of each tuple is the detector's root class.
TRUSTED_TYPES_BY_DETECTOR = {
    "iforest": ("pyod.models.iforest.IForest", "sklearn.tree._tree.Tree"),
    "hbos": ("pyod.models.hbos.HBOS",),
    "ocsvm": ("pyod.models.ocsvm.OCSVM",),
    "pca": ("pyod.models.pca.PCA",),
    "copod": ("pyod.models.copod.COPOD",),
    "ecod": ("pyod.models.ecod.ECOD",),
    "gmm": ("pyod.models.gmm.GMM",),
    "inne": ("pyod.models.inne.INNE",),
    # KPCA pickles its own wrapper estimator too; both types are pyod's (verified for default/linear/poly kernels).
    "kpca": ("pyod.models.kpca.KPCA", "pyod.models.kpca.PyODKernelPCA"),
    "loda": ("pyod.models.loda.LODA",),
    "mcd": ("pyod.models.mcd.MCD",),
    "qmcd": ("pyod.models.qmcd.QMCD",),
    "rgraph": ("pyod.models.rgraph.RGraph",),
    "cblof": ("pyod.models.cblof.CBLOF",),
}

# Resource limits. MAX_UPLOAD_BYTES is applied by callers that accept uploads (pass max_upload_bytes=);
# file loading does not impose it. The archive limits below are always applied, before type inspection.
# A default-parameter PyOD IForest (n_estimators=100) serializes to ~2.63 MB via skops; the cap
# must comfortably exceed that so an admin doesn't have to tune hyperparameters just to fit an
# upload limit. 6 MB covers that with headroom while staying well under the archive-level caps below.
MAX_UPLOAD_BYTES = 6_000_000
MAX_UNCOMPRESSED_TOTAL_BYTES = 64_000_000
MAX_ZIP_ENTRIES = 4096
MAX_SCHEMA_ENTRY_BYTES = 8_000_000
_SCHEMA_ENTRY = "schema.json"


class BundleError(Exception):
    """The bundle file is missing, unreadable, corrupt or does not match the expected schema."""


@dataclass
class DetectorBundle:
    schema_version: int
    model: Any
    detector_name: str
    features: list
    api_id: str
    trained_windows: int
    pyod_version: str
    sklearn_version: str
    numpy_version: str
    joblib_version: str  # provenance only (kept for schema compatibility); not the serializer
    params: dict
    threshold: float
    threshold_source: str
    threshold_validated: bool
    unit: str = "request"
    feature_schema: str = ""

    def to_dict(self) -> dict:
        return {key: getattr(self, key) for key in BUNDLE_KEYS}


def is_finite_number(value: Any) -> bool:
    return isinstance(value, numbers.Real) and not isinstance(value, bool) and math.isfinite(value)


def validate_vector(values: Any, size: int, label: str) -> list[float]:
    if not isinstance(values, (list, tuple)) or len(values) != size:
        raise ValueError(f"{label} must be a list with one value per feature")
    if not all(is_finite_number(value) for value in values):
        raise ValueError(f"{label} must contain only finite real numbers (no bool/NaN/inf/text)")
    return [float(value) for value in values]


def validate_training_input(api_id: Any, features: Any, baseline_windows: Any) -> None:
    if not isinstance(api_id, str) or not api_id:
        raise ValueError("api_id must be a non-empty string")
    if not isinstance(features, list) or not features or not all(isinstance(name, str) and name for name in features):
        raise ValueError("features must be a non-empty list of non-empty names")
    if len(set(features)) != len(features):
        raise ValueError("features must not contain duplicates")
    if not isinstance(baseline_windows, list) or not baseline_windows:
        raise ValueError("baseline_windows must be a non-empty list")
    for index, row in enumerate(baseline_windows):
        validate_vector(row, len(features), f"baseline_windows[{index}]")


def _concrete_name(obj: Any) -> str:
    cls = type(obj)
    return f"{cls.__module__}.{cls.__qualname__}"


# Ground truth for how many features a fitted model was trained on, read from the model itself (the bundle's
# `features` list is just uploader-controlled metadata). One explicit extractor per detector; a detector with no
# entry, or a model missing the attribute, is rejected (fail closed) -- never silently skipped. Verified on real
# fitted models: HBOS does NOT validate input width at scoring time (a narrower request scores silently), so it
# needs this; the others either expose n_features_in_ (directly or on the wrapped sklearn estimator) or keep X_train.
_TRUE_FEATURE_COUNT: dict[str, Callable[[Any], Any]] = {
    "iforest": lambda model: model.n_features_in_,
    "hbos": lambda model: model.bin_edges_.shape[1],
    "ocsvm": lambda model: model.detector_.n_features_in_,
    "pca": lambda model: model.detector_.n_features_in_,
    "copod": lambda model: model.X_train.shape[1],
    "ecod": lambda model: model.X_train.shape[1],
    "gmm": lambda model: model.means_.shape[1],
    "inne": lambda model: model._centroids.shape[2],
    "kpca": lambda model: model.kpca.n_features_in_,
    "loda": lambda model: model.projections_.shape[1],
    "mcd": lambda model: model.covariance_.shape[0],
    "qmcd": lambda model: model._fitted_data.shape[1],
    "rgraph": lambda model: model.X_train.shape[1],
    "cblof": lambda model: model.cluster_centers_.shape[1],
}


def _check_true_feature_count(name: str, model: Any, declared: int) -> None:
    extractor = _TRUE_FEATURE_COUNT.get(name)
    if extractor is None:
        raise BundleError(f"no feature-dimension check registered for detector {name!r}")
    try:
        actual = extractor(model)
    except (AttributeError, IndexError, TypeError):
        raise BundleError(f"bundle model does not expose its trained feature count ({name})") from None
    if isinstance(actual, bool) or not isinstance(actual, numbers.Integral) or actual != declared:
        raise BundleError("bundle model's trained feature count does not match the number of features")


def _validate_bundle_dict(raw: Any, expected_detector: str | None = None) -> DetectorBundle:
    """Single validation entry point for file, DB-bytes and training-save paths."""
    if not isinstance(raw, dict):
        raise BundleError("model file does not contain a bundle object")
    if raw.get("schema_version") == LEGACY_WINDOW_SCHEMA_VERSION and not isinstance(raw.get("schema_version"), bool):
        raise BundleError("bundle schema_version 1 is a legacy aggregate-window model and cannot score "
                          "individual requests; retrain a per-request bundle (schema 2)")
    missing = [key for key in BUNDLE_KEYS if key not in raw]
    if missing:
        raise BundleError(f"bundle is missing keys: {', '.join(missing)}")
    version = raw["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise BundleError("bundle schema_version must be an integer")
    if version == LEGACY_WINDOW_SCHEMA_VERSION:
        raise BundleError("bundle schema_version 1 is a legacy aggregate-window model and cannot score "
                          "individual requests; retrain a per-request bundle (schema 2)")
    if version != SCHEMA_VERSION:
        raise BundleError(f"bundle schema_version {version!r} is not supported (expected {SCHEMA_VERSION})")
    if not isinstance(raw["unit"], str) or not raw["unit"] or not isinstance(raw["feature_schema"], str) \
            or not raw["feature_schema"]:
        raise BundleError("bundle unit and feature_schema must be non-empty strings")
    # Bundle format (schema_version=2) and request feature schema (/2) are separate concepts. A bundle that CLAIMS
    # the owner-aware request schema must carry exactly its 16 estimator columns, in persisted-then-indicator order
    # (ml_request_adapter.ESTIMATOR_FEATURES); otherwise it would be scored on a differently ordered vector.
    from .ml_request_adapter import ESTIMATOR_FEATURES, REQUEST_FEATURE_SCHEMA, REQUEST_UNIT
    if raw["feature_schema"] == REQUEST_FEATURE_SCHEMA and (raw["unit"] != REQUEST_UNIT
                                                           or raw["features"] != list(ESTIMATOR_FEATURES)):
        raise BundleError("bundle claims the request feature schema /2 but its unit or feature order differs")
    name = raw["detector_name"]
    if not isinstance(name, str) or name not in TRUSTED_TYPES_BY_DETECTOR:
        raise BundleError("bundle detector_name is not a supported detector")
    if expected_detector is not None and name != expected_detector:
        raise BundleError(f"bundle detector {name!r} does not match expected detector {expected_detector!r}")
    if not isinstance(raw["api_id"], str) or not raw["api_id"]:
        raise BundleError("bundle api_id must be a non-empty string")
    features = raw["features"]
    if (not isinstance(features, list) or not features
            or not all(isinstance(item, str) and item for item in features) or len(set(features)) != len(features)):
        raise BundleError("bundle features must be a non-empty list of distinct non-empty names")
    windows = raw["trained_windows"]
    if isinstance(windows, bool) or not isinstance(windows, int) or windows <= 0:
        raise BundleError("bundle trained_windows must be a positive integer")
    for key in ("pyod_version", "sklearn_version", "numpy_version", "joblib_version"):
        if not isinstance(raw[key], str):
            raise BundleError(f"bundle {key} must be a string")
    params = raw["params"]
    if not isinstance(params, dict) or not all(isinstance(key, str) for key in params):
        raise BundleError("bundle params must be an object with string keys")
    if not is_valid_threshold_source(raw["threshold_source"]):
        raise BundleError(f"bundle threshold_source must be {THRESHOLD_SOURCE!r} or a calibration-quantile source")
    if not isinstance(raw["threshold_validated"], bool):
        raise BundleError("bundle threshold_validated must be a boolean")
    model = raw["model"]
    if _concrete_name(model) != TRUSTED_TYPES_BY_DETECTOR[name][0]:
        raise BundleError(f"bundle model type {_concrete_name(model)[:100]!r} does not match detector {name!r}")
    if not callable(getattr(model, "decision_function", None)) or not hasattr(model, "threshold_"):
        raise BundleError("bundle model lacks decision_function or threshold_")
    if not is_finite_number(raw["threshold"]) or not is_finite_number(model.threshold_):
        raise BundleError("bundle threshold and model threshold_ must be finite real numbers")
    if float(model.threshold_) != float(raw["threshold"]):
        raise BundleError("bundle threshold does not match the stored model's threshold_")
    _check_true_feature_count(name, model, len(features))
    return DetectorBundle(**{key: raw[key] for key in BUNDLE_KEYS})


def _validate_archive(data: bytes) -> None:
    """Resource checks on the zip structure only; nothing is extracted or deserialized."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES:
                raise BundleError(f"bundle archive has too many entries (limit {MAX_ZIP_ENTRIES})")
            names = [info.filename for info in infos]
            if len(set(names)) != len(names):
                raise BundleError("bundle archive has duplicate entry names")
            if _SCHEMA_ENTRY not in names:
                raise BundleError("bundle archive has no schema entry")
            total = 0
            for info in infos:
                if info.flag_bits & 0x1:
                    raise BundleError("bundle archive has encrypted entries")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise BundleError("bundle archive uses an unsupported compression method")
                limit = MAX_SCHEMA_ENTRY_BYTES if info.filename == _SCHEMA_ENTRY else MAX_UNCOMPRESSED_TOTAL_BYTES
                if info.file_size > limit:
                    raise BundleError(f"bundle archive entry {info.filename[:40]!r} is too large")
                total += info.file_size
                if total > MAX_UNCOMPRESSED_TOTAL_BYTES:
                    raise BundleError(f"bundle archive uncompressed size exceeds {MAX_UNCOMPRESSED_TOTAL_BYTES} bytes")
            # Bounded real read: never trust declared sizes alone. (zipfile also checks CRC at entry end.)
            actual = 0
            for info in infos:
                limit = MAX_SCHEMA_ENTRY_BYTES if info.filename == _SCHEMA_ENTRY else MAX_UNCOMPRESSED_TOTAL_BYTES
                seen = 0
                with archive.open(info) as stream:
                    while chunk := stream.read(1 << 20):
                        seen += len(chunk)
                        actual += len(chunk)
                        if seen > limit or actual > MAX_UNCOMPRESSED_TOTAL_BYTES:
                            raise BundleError("bundle archive decompresses beyond the allowed size")
    except BundleError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, ValueError, RuntimeError,
            NotImplementedError) as failure:
        raise BundleError(f"model data is not a valid skops archive: {type(failure).__name__}") from failure


def _select_detector(untrusted: list[str], expected_detector: str | None) -> str:
    """Pick one of the fixed allowlists. The choice never adds trust; it only selects a hardcoded tuple."""
    if expected_detector is not None:
        if not isinstance(expected_detector, str) or expected_detector not in TRUSTED_TYPES_BY_DETECTOR:
            raise BundleError(f"unknown detector {str(expected_detector)[:40]!r}")
        selected = expected_detector
    else:
        roots = [name for name, allowed in TRUSTED_TYPES_BY_DETECTOR.items() if allowed[0] in untrusted]
        if len(roots) != 1:
            raise BundleError("model data must contain exactly one supported detector")
        selected = roots[0]
    unexpected = sorted(set(untrusted) - set(TRUSTED_TYPES_BY_DETECTOR[selected]))
    if unexpected:
        shown = ", ".join(item[:80] for item in unexpected[:5])
        raise BundleError(f"model data contains untrusted types: {shown}")
    return selected


def dump_bundle_bytes(bundle: DetectorBundle) -> bytes:
    raw = bundle.to_dict()
    _validate_bundle_dict(raw)
    import skops.io as skops_io  # lazy: optional ML dependency
    return skops_io.dumps(raw)


def load_bundle_bytes(data: bytes, *, detector_name: str | None = None,
                      max_upload_bytes: int | None = None) -> DetectorBundle:
    """Validate then load skops bytes. Order: size checks, get_untrusted_types, loads, structural validation.

    Every expected failure is a BundleError; scoring bugs elsewhere are not masked.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise BundleError("model data must be bytes")
    data = bytes(data)
    if max_upload_bytes is not None and len(data) > max_upload_bytes:
        raise BundleError(f"model data is larger than {max_upload_bytes} bytes")
    _validate_archive(data)
    import skops.io as skops_io  # lazy: optional ML dependency
    try:
        untrusted = list(skops_io.get_untrusted_types(data=data))
    except Exception as failure:  # codec boundary: malformed schema/types of any kind means a rejected file
        raise BundleError(f"model data cannot be inspected: {type(failure).__name__}") from failure
    selected = _select_detector(untrusted, detector_name)
    trusted = list(TRUSTED_TYPES_BY_DETECTOR[selected])
    try:
        raw = skops_io.loads(data, trusted=trusted)
    except Exception as failure:  # codec boundary only; never wraps scoring
        raise BundleError(f"model data cannot be loaded: {type(failure).__name__}") from failure
    return _validate_bundle_dict(raw, selected)


def save_bundle(bundle: DetectorBundle, path: Path | str, *, overwrite: bool = False) -> Path:
    path = Path(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} already exists (pass overwrite/--force to replace it)")
    payload = dump_bundle_bytes(bundle)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def load_bundle(path: Path | str, *, detector_name: str | None = None) -> DetectorBundle:
    """Load and validate a bundle file. The format is never inferred from the extension."""
    try:
        data = Path(path).read_bytes()
    except OSError as failure:  # includes FileNotFoundError, permission errors
        raise BundleError(f"model file cannot be read: {failure}") from failure
    return load_bundle_bytes(data, detector_name=detector_name)
