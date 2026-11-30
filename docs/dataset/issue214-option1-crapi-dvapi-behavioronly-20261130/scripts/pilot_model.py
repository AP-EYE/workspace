"""Minimal re-statement of the behavior-only model logic (copied by value from the pilot's opt1x/model.py; same estimator/hyperparameters as PR #272).

Window values come from data/<app>/windows.json (screening-features/6 serving-path output; label-free feature vectors).
"""
from __future__ import annotations

import json
import pathlib

import numpy as np

FEATURE_VERSION = "screening-features/6"
TRACK_A = ["request_count", "requests_per_second", "auth_failure_ratio", "not_found_ratio", "other_error_ratio",
           "request_bytes_mean", "duration_ms_mean", "ua_distinct_count", "ua_automation_ratio"]
HYPERPARAMS = dict(n_estimators=100, contamination="auto", random_state=172, n_jobs=1)
# threshold = (1 - budget) quantile of held-out NORMAL calibration scores; "max_cal" = max calibration score
FP_BUDGETS = {"fp5": 0.05, "fp10": 0.10}
APPS = {"crapi": "crapi-iforest-pilotA.joblib", "dvapi": "dvapi-iforest-pilotA.joblib"}
# variants reported in results.json["tracks"] (B == A for both apps; baselines are refit on the same train split)
VARIANTS = {"A": TRACK_A,
            "A_no_ua": [c for c in TRACK_A if not c.startswith("ua_")],
            "A_request_count_only": ["request_count"]}
ROOT = pathlib.Path(__file__).resolve().parent.parent


def load_windows(app: str) -> list[dict]:
    return json.loads((ROOT / "data" / app / "windows.json").read_text(encoding="utf-8"))


def load_results(app: str) -> dict:
    return json.loads((ROOT / "data" / app / "results.json").read_text(encoding="utf-8"))


def load_bola(app: str) -> dict:
    return json.loads((ROOT / "data" / app / "bola_detail.json").read_text(encoding="utf-8"))


def matrix(windows: list[dict], columns: list[str]) -> np.ndarray:
    return np.array([[float(w["values"][c]) for c in columns] for w in windows], dtype=float).reshape(len(windows), len(columns))


def split(windows: list[dict]) -> dict[str, list[dict]]:
    return {s: [w for w in windows if w["split"] == s] for s in ("train", "calibration", "evaluation", "attack")}


def fit(X: np.ndarray):
    from sklearn.ensemble import IsolationForest
    return IsolationForest(**HYPERPARAMS).fit(X)


def score(model, X: np.ndarray) -> np.ndarray:
    return -model.score_samples(X)   # higher = more anomalous


def thresholds(model, X_cal: np.ndarray) -> dict[str, float]:
    s = score(model, X_cal)
    out = {k: float(np.quantile(s, 1.0 - b)) for k, b in FP_BUDGETS.items()}
    out["max_cal"] = float(s.max())
    return out
