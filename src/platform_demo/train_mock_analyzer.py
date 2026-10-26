#!/usr/bin/env python3
"""Train the mock analyzer's IsolationForest on the synthetic baseline windows (#48).

This mimics what an organization does with its own API traffic: train offline, save a model file,
and let the analyzer function load it. Without scikit-learn the script only prints a notice so the
demo still starts (the mock analyzer then reports "unavailable").
"""

from __future__ import annotations

import json
from pathlib import Path

from mock_analyzer import MODEL_PATH, NAME, VERSION

TRAFFIC = Path(__file__).resolve().parent / "fixtures" / "traffic.json"


def main() -> int:
    try:
        import joblib
        import numpy as np
        import sklearn
        from sklearn.ensemble import IsolationForest
    except ImportError:
        print(f"scikit-learn not installed: {NAME} will report unavailable (pip install -r requirements.txt)")
        return 0
    traffic = json.loads(TRAFFIC.read_text(encoding="utf-8"))
    windows = np.asarray(traffic["baseline_windows"], dtype=float)
    model = IsolationForest(n_estimators=200, random_state=0).fit(windows)
    MODEL_PATH.parent.mkdir(exist_ok=True)
    joblib.dump({"model": model, "features": list(traffic["features"]), "api_id": traffic["route"],
                 "trained_windows": len(windows), "sklearn_version": sklearn.__version__}, MODEL_PATH)
    print(f"Trained {NAME} {VERSION} on {len(windows)} synthetic windows -> {MODEL_PATH.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
