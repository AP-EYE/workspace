"""Fit the Track-A IsolationForest on the TRAIN split of data/<app>/windows.json and persist it with joblib.

    C:/Python314/python.exe scripts/train_and_package.py     # writes models/*.joblib and models/SHA256SUMS

The bundle is a dict {model, columns, feature_version, hyperparameters, thresholds, threshold_validated=False, ...}.
Thresholds are computed from calibration windows only.
"""
from __future__ import annotations

import hashlib
import pathlib
import sys

import joblib
import numpy as np
import sklearn

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pilot_model as P  # noqa: E402


def build(app: str) -> dict:
    res = P.load_results(app)
    assert res["columns"]["track_A"] == P.TRACK_A, "column list drifted from results.json"
    assert res["feature_version"] == P.FEATURE_VERSION
    sp = P.split(P.load_windows(app))
    assert all(w["label"] == "normal" for s in ("train", "calibration", "evaluation") for w in sp[s]), "non-normal window in a normal split"
    model = P.fit(P.matrix(sp["train"], P.TRACK_A))
    thr = P.thresholds(model, P.matrix(sp["calibration"], P.TRACK_A))
    return {"model": model, "app": app, "variant": "A", "experiment": "behavior-only (owner-aware gate FAIL; owner_other_ratio/sequential_owner_count not computable)", "columns": list(P.TRACK_A), "feature_version": P.FEATURE_VERSION,
            "algorithm": "sklearn.ensemble.IsolationForest", "hyperparameters": dict(P.HYPERPARAMS),
            "score_convention": "score = -model.score_samples(X); higher = more anomalous; anomalous iff score > threshold",
            "thresholds": thr,
            "threshold_method": "fp5/fp10: (1-budget) quantile of held-out normal calibration scores; max_cal: max calibration score",
            "threshold_validated": False, "n_train_windows": len(sp["train"]), "n_cal_windows": len(sp["calibration"]),
            "trained_on": "fixture-generated synthetic NORMAL traffic only (#214 'unknown' records never used)",
            "status": "offline research artifact; NOT activated in any dashboard/serving path",
            "versions": {"scikit-learn": sklearn.__version__, "numpy": np.__version__, "joblib": joblib.__version__}}


def main() -> int:
    out = P.ROOT / "models"
    lines = []
    for app, name in P.APPS.items():
        path = out / name
        joblib.dump(build(app), path, compress=3)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}")
        print(digest, name, path.stat().st_size, "bytes")
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
