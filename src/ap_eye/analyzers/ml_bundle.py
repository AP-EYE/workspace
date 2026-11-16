"""Trained-detector bundle: structure, validation, save and load (#175).

Bundles are joblib (pickle) files. Only load bundle files this project produced.
"""

from __future__ import annotations

import math
import numbers
import pickle
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib

SCHEMA_VERSION = 1
THRESHOLD_SOURCE = "pyod.threshold_"
BUNDLE_KEYS = ("schema_version", "model", "detector_name", "features", "api_id", "trained_windows", "pyod_version",
               "sklearn_version", "numpy_version", "joblib_version", "params", "threshold", "threshold_source",
               "threshold_validated")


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
    joblib_version: str
    params: dict
    threshold: float
    threshold_source: str
    threshold_validated: bool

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


def save_bundle(bundle: DetectorBundle, path: Path | str, *, overwrite: bool = False) -> Path:
    path = Path(path)
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} already exists (pass overwrite/--force to replace it)")
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle.to_dict(), path)
    return path


def load_bundle(path: Path | str) -> DetectorBundle:
    """Load and validate a bundle. Every expected failure is a BundleError; other exceptions are real bugs."""
    path = Path(path)
    try:
        raw = joblib.load(path)
    except OSError as failure:  # includes FileNotFoundError, permission errors
        raise BundleError(f"model file cannot be read: {failure}") from failure
    # joblib/pickle surface truncated or garbage files as these types (observed: truncated array data -> ValueError,
    # non-pickle bytes -> KeyError). They are caught only around the load call itself, never around scoring.
    except (EOFError, pickle.UnpicklingError, zlib.error, ImportError, ValueError, KeyError) as failure:
        raise BundleError(f"model file is corrupt or cannot be unpickled: {type(failure).__name__}: {failure}") from failure
    if not isinstance(raw, dict):
        raise BundleError("model file does not contain a bundle object")
    missing = [key for key in BUNDLE_KEYS if key not in raw]
    if missing:
        raise BundleError(f"bundle is missing keys: {', '.join(missing)}")
    if raw["schema_version"] != SCHEMA_VERSION:
        raise BundleError(f"bundle schema_version {raw['schema_version']!r} is not supported (expected {SCHEMA_VERSION})")
    if (not isinstance(raw["features"], list) or not isinstance(raw["api_id"], str)
            or not isinstance(raw["detector_name"], str) or not is_finite_number(raw["threshold"])
            or not callable(getattr(raw["model"], "decision_function", None))
            or not hasattr(raw["model"], "threshold_")):
        raise BundleError("bundle fields have invalid types")
    if float(raw["model"].threshold_) != float(raw["threshold"]):
        raise BundleError("bundle threshold does not match the stored model's threshold_")
    return DetectorBundle(**{key: raw[key] for key in BUNDLE_KEYS})
