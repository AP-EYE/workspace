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

from .ml_bundle import (SCHEMA_VERSION, THRESHOLD_SOURCE, BundleError, DetectorBundle, save_bundle,
                        validate_training_input)
from .ml_detectors import DETECTOR_NAMES, create_detector


def train_bundle(*, detector_name: str, features: list, api_id: str, baseline_windows: list,
                 params: dict | None = None, output_path: Path | str, overwrite: bool = False) -> DetectorBundle:
    from importlib.metadata import version as package_version

    import numpy as np
    import pyod
    import sklearn

    params = {} if params is None else params
    validate_training_input(api_id, features, baseline_windows)
    output_path = Path(output_path)
    if output_path.exists() and not overwrite:
        raise FileExistsError(f"{output_path} already exists (pass overwrite/--force to replace it)")
    detector = create_detector(detector_name, params)
    detector.fit(np.asarray(baseline_windows, dtype=float))
    scores = np.asarray(getattr(detector, "decision_scores_", []), dtype=float)
    threshold = getattr(detector, "threshold_", None)
    if scores.size == 0 or not np.all(np.isfinite(scores)):
        raise ValueError("trained detector has missing or non-finite decision_scores_")
    if (isinstance(threshold, bool) or not isinstance(threshold, (int, float, np.integer, np.floating))
            or not math.isfinite(threshold)):
        raise ValueError("trained detector has a missing or non-finite threshold_")
    bundle = DetectorBundle(
        schema_version=SCHEMA_VERSION, model=detector, detector_name=detector_name, features=list(features),
        api_id=api_id, trained_windows=len(baseline_windows), pyod_version=pyod.__version__,
        sklearn_version=sklearn.__version__, numpy_version=np.__version__, joblib_version=package_version("joblib"),
        params=dict(params), threshold=float(threshold), threshold_source=THRESHOLD_SOURCE,
        threshold_validated=False)
    save_bundle(bundle, output_path, overwrite=overwrite)
    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--detector", required=True, choices=DETECTOR_NAMES)
    parser.add_argument("--input", required=True, type=Path, help="JSON with api_id, features, baseline_windows")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--params", default="{}", help="detector constructor params as a JSON object string")
    parser.add_argument("--force", action="store_true", help="overwrite an existing output file")
    args = parser.parse_args(argv)
    try:
        params = json.loads(args.params)
        if not isinstance(params, dict):
            raise ValueError("--params must be a JSON object")
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("input must be a JSON object")
        missing = [key for key in ("api_id", "features", "baseline_windows") if key not in data]
        if missing:
            raise ValueError(f"input is missing: {', '.join(missing)}")
        bundle = train_bundle(detector_name=args.detector, features=data["features"], api_id=data["api_id"],
                              baseline_windows=data["baseline_windows"], params=params,
                              output_path=args.output, overwrite=args.force)
    except (ValueError, OSError, ImportError, TypeError, BundleError) as failure:
        print(f"training failed: {type(failure).__name__}: {failure}", file=sys.stderr)
        return 1
    print(f"Trained {bundle.detector_name} on {bundle.trained_windows} windows -> {args.output} "
          f"(threshold {bundle.threshold:.6g}, unvalidated)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
