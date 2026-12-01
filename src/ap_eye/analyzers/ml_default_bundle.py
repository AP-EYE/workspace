"""Default placeholder ML bundle for the operations dashboard (#175).

주의: 이 모듈의 기준 데이터(SYNTHETIC_BASELINE_WINDOWS)는 파이프라인 연결 검증용 **합성 자리표시자**
데이터이며, 실측한 정상 트래픽이 **아닙니다**. #174/#175의 실제 데이터 출처 결정은 의도적으로
보류 중이며, 이 모듈은 ATRDF나 내려받은 어떤 데이터셋도 사용하지 않습니다.

pyod/joblib이 필요한 ``train_ml_screening``은 번들을 실제로 만들 때만 지연 import 합니다.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .ml_window_adapter import WINDOW_FEATURES

DEFAULT_API_ID = "ops-default-window-screening"
ENV_VAR = "AP_EYE_ML_DEFAULT_MODEL_PATH"

# Columns follow WINDOW_FEATURES: requests, distinct_ratio, median_gap_seconds, error_ratio (403+404 ratio).
SYNTHETIC_BASELINE_WINDOWS = [
    [52, 0.92, 5.1, 0.02], [61, 0.88, 4.6, 0.00], [47, 0.96, 6.2, 0.04], [73, 0.84, 3.8, 0.03],
    [58, 0.90, 5.0, 0.01], [66, 0.86, 4.2, 0.05], [44, 0.98, 6.8, 0.00], [79, 0.81, 3.4, 0.02],
    [55, 0.93, 5.4, 0.03], [49, 0.95, 6.0, 0.01], [68, 0.87, 4.0, 0.04], [41, 1.00, 6.9, 0.00],
    [63, 0.89, 4.8, 0.02], [57, 0.91, 5.3, 0.05], [75, 0.83, 3.6, 0.01], [50, 0.94, 5.8, 0.03],
    [70, 0.85, 3.9, 0.02], [45, 0.97, 6.5, 0.00], [60, 0.90, 4.9, 0.04], [53, 0.92, 5.6, 0.01],
    [77, 0.82, 3.5, 0.03], [48, 0.96, 6.3, 0.02], [64, 0.88, 4.4, 0.05], [56, 0.91, 5.2, 0.00],
]


def default_model_path() -> Path:
    """Resolve at call time: env var if set, else a file under the system temp directory."""
    configured = os.environ.get(ENV_VAR)
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / "ap-eye" / "ml" / "ops-default-iforest.joblib"


def ensure_default_bundle(path: Path, *, detector_name: str = "iforest") -> Path:
    """Create the placeholder bundle only if nothing exists at ``path``.

    합성 자리표시자 데이터로 파이프라인 연결을 검증하기 위한 것일 뿐 실측 정상 트래픽이 아니며,
    #174/#175의 실제 데이터 출처 결정은 보류 중입니다(ATRDF·내려받은 데이터셋 미사용).
    이미 파일이 있으면 내용 확인·재학습 없이 그대로 돌려줍니다(오래되었거나 다른 탐지기여도 유지).
    """
    path = Path(path)
    if path.exists():
        return path
    from .train_ml_screening import train_bundle

    path.parent.mkdir(parents=True, exist_ok=True)
    params = {"contamination": 0.1, "random_state": 0} if detector_name == "iforest" else {"contamination": 0.1}
    train_bundle(detector_name=detector_name, features=list(WINDOW_FEATURES), api_id=DEFAULT_API_ID,
                 baseline_windows=[list(row) for row in SYNTHETIC_BASELINE_WINDOWS], params=params,
                 output_path=path, overwrite=False, unit='window', feature_schema='legacy-window-4d')
    return path
