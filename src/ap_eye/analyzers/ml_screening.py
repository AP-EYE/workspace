"""PyOD anomaly-screening analyzer (#175), pluggable into the analyzer contract.

The detector is trained offline (``train_ml_screening.py``) and saved as a bundle. At inference the
bundle is loaded fresh on every call and the observed window is scored; the request's
``baseline_windows`` are validated by the contract but never used for scoring. The detector name
only appears in ``detail``; the analyzer name and version stay the same for every detector.

The result is an anomaly SIGNAL. The threshold is PyOD's own ``threshold_`` and is unvalidated.
It is not a detection-quality evaluation and never a BOLA verdict.
"""

from __future__ import annotations

from pathlib import Path

from .contract import Analyzer, AnalyzerUnavailable, make_result
from .ml_bundle import BundleError, load_bundle, load_bundle_bytes, validate_vector
from .ml_detectors import check_detector_name

NAME = "pyod-screening"
VERSION = "0.1.0"
CAVEAT = "미검증 임계값·탐지품질 평가 아님, BOLA 판정 아님"


def create_ml_analyzer(*, detector_name: str, model_path: Path | str | None = None,
                       model_bytes: bytes | None = None) -> Analyzer:
    check_detector_name(detector_name)
    if (model_path is None) == (model_bytes is None):
        raise ValueError("provide exactly one of model_path or model_bytes")
    if model_path is not None:
        model_path = Path(model_path)

    def _screen(data: dict) -> dict:
        observed = validate_vector(data["observed_window"], len(data["features"]), "observed_window")
        try:
            import pyod  # noqa: F401
        except ImportError as missing:
            raise AnalyzerUnavailable("PyOD가 설치되지 않았습니다 (pip install -r ap_eye/analyzers/requirements.txt)") from missing
        try:
            if model_bytes is not None:
                bundle = load_bundle_bytes(model_bytes, detector_name=detector_name)
            else:
                bundle = load_bundle(model_path)
        except BundleError as problem:
            raise AnalyzerUnavailable(str(problem)) from problem
        if bundle.api_id != data["api_id"]:
            raise AnalyzerUnavailable(f"모델 api_id {bundle.api_id!r}이 입력 api_id {data['api_id']!r}과 다릅니다")
        if bundle.features != data["features"]:
            raise AnalyzerUnavailable(f"모델 특징 {bundle.features}이 입력 특징 {data['features']}과 (이름·순서가) 다릅니다")
        if bundle.detector_name != detector_name:
            raise AnalyzerUnavailable(f"모델 탐지기 {bundle.detector_name!r}이 설정된 탐지기 {detector_name!r}과 다릅니다")
        model = bundle.model
        score = float(model.decision_function([observed])[0])
        threshold = float(model.threshold_)
        return make_result(NAME, VERSION, data["api_id"], "ok", score=score, threshold=threshold,
                           anomalous=bool(score > threshold),
                           detail={"detector_name": bundle.detector_name, "pyod_version": bundle.pyod_version,
                                   "trained_windows": bundle.trained_windows,
                                   "threshold_source": bundle.threshold_source,
                                   "threshold_validated": bundle.threshold_validated, "caveat": CAVEAT})

    return Analyzer(NAME, VERSION, _screen)
