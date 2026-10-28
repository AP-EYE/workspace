"""Mock organization analyzer (#48): a scikit-learn model plugged in through the #47 contract.

It stands in for a model an organization trains on its own API traffic. The analyzer frame in
``ap_eye/analyzers/contract.py`` is not changed: the model is wrapped in one function that takes the contract input
and returns ``make_result(...)``. The training data is the eight synthetic baseline windows, so the
score says nothing about detection accuracy.

Modes (environment variable ``AP_EYE_MOCK_ANALYZER``)
    on     default; load the trained model and score the observed window
    off    behave as a disconnected analyzer          -> status "unavailable"
    error  behave as an analyzer that crashes          -> status "error"

Without scikit-learn or without the model file the analyzer reports "unavailable" and the rest of
the demo keeps running.
"""

from __future__ import annotations

import os
from pathlib import Path

import _path  # noqa: F401  (adds src/ to the import path)
from ap_eye.analyzers import Analyzer, AnalyzerUnavailable, make_result

NAME = "mock-iforest"
VERSION = "0.1.0"
NOTICE = "모의 분석기, 정확도 평가 아님"
MODE_ENV = "AP_EYE_MOCK_ANALYZER"
MODEL_PATH = Path(__file__).resolve().parent / "models" / "mock-iforest.joblib"


def _predict(data: dict) -> dict:
    mode = os.environ.get(MODE_ENV, "on").strip().lower()
    if mode == "off":
        raise AnalyzerUnavailable(f"분석기가 꺼져 있습니다 ({MODE_ENV}=off)")
    if mode == "error":
        raise RuntimeError(f"분석기 강제 오류 ({MODE_ENV}=error)")
    if mode != "on":
        raise ValueError(f"알 수 없는 {MODE_ENV} 값: {mode}")
    try:
        import joblib
        import numpy as np
        import sklearn
    except ImportError as missing:
        raise AnalyzerUnavailable("scikit-learn이 설치되지 않았습니다 (pip install -r requirements.txt)") from missing
    if not MODEL_PATH.exists():
        raise AnalyzerUnavailable("모델 파일이 없습니다 (python train_mock_analyzer.py)")

    bundle = joblib.load(MODEL_PATH)  # only load model files this project produced
    if bundle["features"] != data["features"]:
        raise ValueError(f"모델 특징 {bundle['features']}이 입력 특징 {data['features']}과 다릅니다")
    model = bundle["model"]
    observed = np.asarray([data["observed_window"]], dtype=float)
    # scikit-learn: higher score_samples = more normal. The contract wants higher = more unusual.
    score = float(-model.score_samples(observed)[0])
    threshold = float(-model.offset_)
    return make_result(NAME, VERSION, data["api_id"], "ok",
                       score=round(score, 3), threshold=round(threshold, 3), anomalous=score > threshold,
                       detail={"mock": True, "notice": NOTICE, "model": "IsolationForest",
                               "library": f"scikit-learn {sklearn.__version__}",
                               "trained_windows": bundle["trained_windows"]})


MOCK_ANALYZER = Analyzer(NAME, VERSION, _predict)
