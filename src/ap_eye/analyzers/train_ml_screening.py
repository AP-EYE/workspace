#!/usr/bin/env python3
"""Train a PyOD detector bundle for the ``pyod-screening`` analyzer (#175).

Input JSON uses the analyzer vector contract keys ``api_id``, ``features`` and ``baseline_windows``
(``observed_window`` is ignored). Run from ``src/``:

    python -m ap_eye.analyzers.train_ml_screening --detector iforest --input data.json --output model.skops
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from .ml_bundle import (SCHEMA_VERSION, THRESHOLD_SOURCE, BundleError, DetectorBundle, calibrated_threshold_source,
                        is_valid_threshold_source, save_bundle, validate_training_input, validate_vector)
from .ml_detectors import DETECTOR_NAMES, create_detector
from collections import Counter

from .ml_request_adapter import (ABLATION_FEATURE_SCHEMA, ESTIMATOR_FEATURES, EXTRA_FEATURES, LEGACY_REQUEST_FEATURE_SCHEMA,
                                 PROJECTION_FIELDS, REQUEST_FEATURE_SCHEMA, REQUEST_FEATURES, REQUEST_UNIT,
                                 ablation_features, ablation_row, request_row, unscorable_reason)


LEGACY_UNIT = 'window'  # generic/legacy training is NEVER labelled as the per-request contract
LEGACY_FEATURE_SCHEMA = 'legacy-window-vector'


def train_bundle(*, detector_name: str, features: list, api_id: str, baseline_windows: list,
                 params: dict | None = None, output_path: Path | str, overwrite: bool = False,
                 unit: str = LEGACY_UNIT, feature_schema: str = LEGACY_FEATURE_SCHEMA,
                 calibration_rows: list | None = None, calibration_fp_budget: float | None = None,
                 calibration_report: dict | None = None) -> DetectorBundle:
    from importlib.metadata import version as package_version

    import numpy as np
    import pyod
    import sklearn

    params = {} if params is None else dict(params)
    if detector_name == "cblof" and "random_state" not in params:
        # CBLOF wraps KMeans, whose seed defaults to None -> the same data can fit differently or fail run to
        # run. Pin a default so a bundle is reproducible; callers can still override random_state in params (#297).
        params["random_state"] = 0
    if unit == REQUEST_UNIT or feature_schema in (REQUEST_FEATURE_SCHEMA, ABLATION_FEATURE_SCHEMA,
                                                  LEGACY_REQUEST_FEATURE_SCHEMA):
        production = (unit == REQUEST_UNIT and feature_schema == REQUEST_FEATURE_SCHEMA
                      and list(features) == list(ESTIMATOR_FEATURES))
        kept = [name for name in ESTIMATOR_FEATURES if name in set(features)]
        ablation = (unit == REQUEST_UNIT and feature_schema == ABLATION_FEATURE_SCHEMA
                    and list(features) == kept and 0 < len(kept) < len(ESTIMATOR_FEATURES))
        if not (production or ablation):
            raise ValueError("the request label requires the /2 request feature contract (16 estimator features in "
                             "contract order); use train_request_bundle")
    validate_training_input(api_id, features, baseline_windows)
    output_path = Path(output_path)
    if output_path.exists() and not overwrite:
        raise FileExistsError(f"{output_path} already exists (pass overwrite/--force to replace it)")
    detector = create_detector(detector_name, params)
    try:
        detector.fit(np.asarray(baseline_windows, dtype=float))
    except ValueError as exc:
        if detector_name == "cblof" and "cluster separation" in str(exc).lower():
            # CBLOF's KMeans can fail to separate clusters on some data/seed combinations even with a pinned
            # seed; surface the cause instead of the bare sklearn message (#297).
            raise ValueError(
                "cblof could not form valid cluster separation on these baseline_windows "
                f"(random_state={params.get('random_state')!r}); try more baseline rows or a different "
                "random_state in params"
            ) from exc
        raise
    scores = np.asarray(getattr(detector, "decision_scores_", []), dtype=float)
    threshold = getattr(detector, "threshold_", None)
    if scores.size == 0 or not np.all(np.isfinite(scores)):
        raise ValueError("trained detector has missing or non-finite decision_scores_")
    if (isinstance(threshold, bool) or not isinstance(threshold, (int, float, np.integer, np.floating))
            or not math.isfinite(threshold)):
        raise ValueError("trained detector has a missing or non-finite threshold_")
    threshold_source = THRESHOLD_SOURCE
    if calibration_rows is not None or calibration_fp_budget is not None:
        # Freeze a threshold from HELD-OUT normal calibration rows only (never the train rows): the
        # (1 - fp_budget) quantile of their decision scores. model.threshold_ is set to the same number so serving
        # and the bundle agree; the pyod train-contamination threshold is kept in the report, not lost silently.
        if not calibration_rows or not isinstance(calibration_fp_budget, float) or not 0.0 < calibration_fp_budget < 1.0:
            raise ValueError("calibration needs non-empty calibration_rows and a float fp budget in (0, 1)")
        for index, row in enumerate(calibration_rows):
            validate_vector(row, len(features), f"calibration_rows[{index}]")
        cal_scores = np.asarray(detector.decision_function(np.asarray(calibration_rows, dtype=float)), dtype=float)
        if not np.all(np.isfinite(cal_scores)):
            raise ValueError("non-finite calibration scores")
        calibrated = float(np.quantile(cal_scores, 1.0 - calibration_fp_budget))
        threshold_source = calibrated_threshold_source(calibration_fp_budget, len(calibration_rows))
        if not is_valid_threshold_source(threshold_source):
            raise ValueError("fp budget cannot be encoded in a valid threshold source")
        if calibration_report is not None:
            calibration_report.update({
                "pyod_train_threshold": float(threshold), "calibrated_threshold": calibrated,
                "fp_budget": calibration_fp_budget, "calibration_rows": len(calibration_rows),
                "calibration_alert_rate": float(np.mean(cal_scores > calibrated)),
                "calibration_alerts": int(np.sum(cal_scores > calibrated)),
                "train_alert_rate_at_calibrated": float(np.mean(scores > calibrated)),
                "calibration_alert_rate_at_pyod_threshold": float(np.mean(cal_scores > threshold)),
                "calibration_score_min": float(cal_scores.min()), "calibration_score_max": float(cal_scores.max()),
                "calibration_distinct_scores": int(np.unique(cal_scores).size)})
        detector.threshold_ = calibrated
        threshold = calibrated
    bundle = DetectorBundle(
        schema_version=SCHEMA_VERSION, model=detector, detector_name=detector_name, features=list(features),
        api_id=api_id, trained_windows=len(baseline_windows), pyod_version=pyod.__version__,
        sklearn_version=sklearn.__version__, numpy_version=np.__version__, joblib_version=package_version("joblib"),
        params=dict(params), threshold=float(threshold), threshold_source=threshold_source,
        threshold_validated=False, unit=unit, feature_schema=feature_schema)
    save_bundle(bundle, output_path, overwrite=overwrite)
    return bundle


LABEL_LIKE_KEYS = ("label", "labels", "ground_truth", "attack", "is_attack", "target", "y", "class")


def validate_request_projections(requests: object, api_id: str) -> list[dict]:
    """Reject, loudly and without echoing values: labels/extra keys, another API, or another feature schema.

    Training takes safe /2 projections only. Missing/invalid *values* are handled by exclusion (counted); a wrong
    key set (e.g. a /1 projection, an identifier-bearing extra column, a label) is a contract error.
    """
    if not isinstance(requests, list) or not requests:
        raise ValueError("requests must be a non-empty list of /2 request projections")
    allowed = set(PROJECTION_FIELDS) | {"feature_schema"}
    for index, item in enumerate(requests):
        if not isinstance(item, dict):
            raise ValueError(f"requests[{index}] is not a projection object")
        extra = sorted(set(item) - allowed)
        if extra:
            label = [key for key in extra if key.lower() in LABEL_LIKE_KEYS]
            raise ValueError(f"requests[{index}] has non-contract keys ({', '.join(extra)})"
                             + ("; labels are never training input" if label else ""))
        if "feature_schema" in item and item["feature_schema"] != REQUEST_FEATURE_SCHEMA:
            raise ValueError(f"requests[{index}] projection feature_schema is not {REQUEST_FEATURE_SCHEMA}")
        if not isinstance(item.get("request_key"), str) or not item["request_key"]:
            raise ValueError(f"requests[{index}] has no request_key")
        if item.get("api_id") != api_id:
            raise ValueError("training is single-API: every projection must have the declared api_id")
        features = item.get("features")
        if not isinstance(features, dict) or set(features) - set(REQUEST_FEATURES) - set(EXTRA_FEATURES) \
                or not set(REQUEST_FEATURES) <= set(features):
            raise ValueError(f"requests[{index}] features do not match the {REQUEST_FEATURE_SCHEMA} key set"
                             " (or an unrecognized extra key)")
    keys = [item["request_key"] for item in requests]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate request_key in training projections")
    return requests


def validate_split_manifest(manifest: object, requests: list[dict]) -> set[str]:
    """``{"train": [...], "calibration": [...], "evaluation": [...]}`` of request_keys. Returns the train keys.

    Splits must be disjoint, every named key must exist, and training only ever sees the ``train`` keys, so
    calibration/evaluation requests can not leak into the fit."""
    if not isinstance(manifest, dict) or not manifest.get("train"):
        raise ValueError("split_manifest with a non-empty 'train' list of request_keys is required")
    present = {item["request_key"] for item in requests}
    seen: set = set()
    for name, keys in manifest.items():
        if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
            raise ValueError(f"split_manifest[{name!r}] must be a list of request_key strings")
        if seen & set(keys) or len(set(keys)) != len(keys):
            raise ValueError("split_manifest splits must be disjoint")
        seen |= set(keys)
        if name == "train" and not set(keys) <= present:
            raise ValueError("split_manifest train names a request_key that is not in the projections")
    return set(manifest["train"])


def request_training_rows(requests: list, exclude=()) -> tuple[list[list[float]], int]:
    """Rows for per-request training via the SAME ``request_row`` the serving path uses.

    Requests that are unscorable (a mandatory acquisition field missing, or an invalid value) are excluded
    and counted, never zero-filled. Optional unknowns (-1) are KEPT: they become 0 plus ``_was_missing=1``.
    Duplicates are kept: two real requests with identical features are two samples.
    """
    rows, skipped = [], 0
    for projection in requests:
        features = projection.get("features") if isinstance(projection, dict) else None
        row = ablation_row(features, exclude) if exclude else request_row(features)
        if row is None:
            skipped += 1
        else:
            rows.append(row)
    return rows, skipped


def train_request_bundle_with_report(*, detector_name: str, api_id: str, requests: list, params: dict | None = None,
                                     output_path: Path | str, overwrite: bool = False,
                                     split_manifest: dict | None = None,
                                     ablation_exclude: tuple = (),
                                     calibration_fp_budget: float | None = None) -> tuple[DetectorBundle, dict]:
    """Train on /2 request projections. ``ablation_exclude`` (e.g. ``('owner_is_other',)``) makes an owner-OUT
    EXPERIMENT bundle with its own schema id; it can never be activated in the production slot."""
    requests = validate_request_projections(requests, api_id)
    in_train = requests
    if split_manifest is not None:
        keys = validate_split_manifest(split_manifest, requests)
        in_train = [item for item in requests if item["request_key"] in keys]
    unknown = [name for name in ablation_exclude if name not in REQUEST_FEATURES]
    if unknown:
        raise ValueError(f"unknown ablation feature(s): {', '.join(unknown)}")
    rows, skipped = request_training_rows(in_train, ablation_exclude)
    cal_rows, cal_skipped, cal_report = None, 0, {}
    if calibration_fp_budget is not None:
        if split_manifest is None or not split_manifest.get("calibration"):
            raise ValueError("calibration needs a split_manifest with a non-empty 'calibration' list")
        cal_keys = set(split_manifest["calibration"])
        if not cal_keys <= {item["request_key"] for item in requests}:
            raise ValueError("split_manifest calibration names a request_key that is not in the projections")
        cal_rows, cal_skipped = request_training_rows(
            [item for item in requests if item["request_key"] in cal_keys], ablation_exclude)
    reasons = Counter(unscorable_reason(item["features"]) for item in in_train
                      if unscorable_reason(item["features"]) is not None)
    features = ablation_features(ablation_exclude) if ablation_exclude else list(ESTIMATOR_FEATURES)
    bundle = train_bundle(detector_name=detector_name, features=features, api_id=api_id, baseline_windows=rows,
                          params=params, output_path=output_path, overwrite=overwrite, unit=REQUEST_UNIT,
                          feature_schema=ABLATION_FEATURE_SCHEMA if ablation_exclude else REQUEST_FEATURE_SCHEMA,
                          calibration_rows=cal_rows, calibration_fp_budget=calibration_fp_budget,
                          calibration_report=cal_report)
    report = {"projections": len(requests), "excluded_by_split": len(requests) - len(in_train),
              "trained": len(rows), "excluded_unscorable": skipped, "excluded_reasons": dict(reasons),
              "split_manifest": split_manifest is not None, "feature_schema": bundle.feature_schema,
              "estimator_dim": len(features), "ablation_exclude": list(ablation_exclude),
              "threshold_source": bundle.threshold_source, "threshold": float(bundle.threshold),
              "calibration_excluded_unscorable": cal_skipped, "calibration": cal_report}
    return bundle, report


def train_request_bundle(*, detector_name: str, api_id: str, requests: list, params: dict | None = None,
                         output_path: Path | str, overwrite: bool = False, split_manifest: dict | None = None,
                         ablation_exclude: tuple = (), calibration_fp_budget: float | None = None) -> tuple[DetectorBundle, int]:
    """Train on request projections (one row per request). Returns (bundle, excluded_unscorable_requests)."""
    bundle, report = train_request_bundle_with_report(
        detector_name=detector_name, api_id=api_id, requests=requests, params=params, output_path=output_path,
        overwrite=overwrite, split_manifest=split_manifest, ablation_exclude=ablation_exclude,
        calibration_fp_budget=calibration_fp_budget)
    return bundle, report["excluded_unscorable"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--detector", required=True, choices=DETECTOR_NAMES)
    parser.add_argument("--input", required=True, type=Path, help="JSON with api_id, features, baseline_windows")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--params", default="{}", help="detector constructor params as a JSON object string")
    parser.add_argument("--calibration-fp-budget", type=float, default=None,
                        help="freeze the threshold at the (1-budget) quantile of the split_manifest 'calibration' rows' "
                             "scores (request models only); recorded in threshold_source")
    parser.add_argument("--report", type=Path, default=None, help="write the training/calibration report JSON here")
    parser.add_argument("--force", action="store_true", help="overwrite an existing output file")
    args = parser.parse_args(argv)
    try:
        params = json.loads(args.params)
        if not isinstance(params, dict):
            raise ValueError("--params must be a JSON object")
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("input must be a JSON object")
        if "requests" in data and "baseline_windows" in data:
            raise ValueError("input may hold either requests (per-request model) or baseline_windows (legacy), not both")
        if "requests" in data:  # per-request samples (the production unit, /2 owner-aware contract)
            if "api_id" not in data:
                raise ValueError("input is missing: api_id")
            if "split_manifest" not in data:
                raise ValueError("input is missing: split_manifest (train/calibration/evaluation request_keys)")
            bundle, report = train_request_bundle_with_report(
                detector_name=args.detector, api_id=data["api_id"], requests=data["requests"], params=params,
                output_path=args.output, overwrite=args.force, split_manifest=data.get("split_manifest"),
                ablation_exclude=tuple(data.get("ablation_exclude") or ()),
                calibration_fp_budget=args.calibration_fp_budget)
            if args.report is not None:
                args.report.write_text(json.dumps(report, sort_keys=True, indent=1), encoding="utf-8")
            print(f"{report['excluded_unscorable']} request(s) excluded for missing/invalid features (not zero-filled); "
                  f"report={json.dumps(report, sort_keys=True)}", file=sys.stderr)
        else:
            if args.calibration_fp_budget is not None:
                raise ValueError("--calibration-fp-budget applies to per-request models only")
            # Legacy aggregate-window vectors: labelled unit=window, so the registry refuses to activate it and
            # request scoring never uses it. It can never be relabelled as a request model from this CLI.
            print("legacy window model: trained with unit=window; it cannot be activated for per-request scoring",
                  file=sys.stderr)
            missing = [key for key in ("api_id", "features", "baseline_windows") if key not in data]
            if missing:
                raise ValueError(f"input is missing: {', '.join(missing)}")
            bundle = train_bundle(detector_name=args.detector, features=data["features"], api_id=data["api_id"],
                                  baseline_windows=data["baseline_windows"], params=params,
                                  output_path=args.output, overwrite=args.force)
    except (ValueError, OSError, ImportError, TypeError, BundleError) as failure:
        print(f"training failed: {type(failure).__name__}: {failure}", file=sys.stderr)
        return 1
    print(f"Trained {bundle.detector_name} on {bundle.trained_windows} samples -> {args.output} "
          f"(threshold {bundle.threshold:.6g}, unvalidated)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
