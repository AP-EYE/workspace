"""1차 선별 결과를 2차 로컬 LLM 설명에 넘기는 임시 연결 (#172, 스키마는 #176 합의 전 임시안).

보내는 것은 기존 ``analyze_anomaly``의 숫자 요약(규칙 이름, 관측값, 기준값)뿐이다. 요청자·API ID·
헤더·본문은 이 함수가 받지도, 모델로 보내지도 않는다. LLM 설명이나 1차 신호만으로 BOLA/정상을
확정하지 않으므로 ``judgment``는 항상 '보류'다.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..model.connector import ModelBackend, ModelUnavailable, analyze_anomaly
from ..model.contract import build_summary

MEANING = "임시 판정: 1차 신호와 LLM 설명만으로 BOLA/정상을 확정하지 않음"
_DECISIONS = ("normal", "suspect", "insufficient")


def _state(first_stage: Any) -> str:
    """normal|suspect|insufficient (1차가 실행돼 고른 값) / unavailable|error (실행 못 함) / invalid."""
    if not isinstance(first_stage, dict):
        return "invalid"
    status, decision = first_stage.get("status"), first_stage.get("decision")
    if status in ("unavailable", "error"):
        return status
    if status == "ok" and decision in _DECISIONS:
        return decision
    return "invalid"


def _no_backend(config: dict) -> ModelBackend:
    # 암묵 기본 백엔드(Ollama 등)로 넘어가지 않는다. 호출자가 backend를 명시해야 한다
    raise ModelUnavailable("no backend given", code="config_invalid")


class _Counting:
    """실제 generate 호출 횟수를 센다. 모델이 불려 실패한 경우와 안 불린 경우를 구분하기 위함."""

    def __init__(self, backend: ModelBackend) -> None:
        self._backend, self.calls = backend, 0
        self.name = getattr(backend, "name", None)
        self.model = getattr(backend, "model", None)

    def generate(self, system: str, user: str) -> str:
        self.calls += 1
        return self._backend.generate(system, user)


def handoff(first_stage: dict, *, analysis_id: str | int | None = None,
            backend: ModelBackend | None = None, config: dict | None = None) -> dict:
    """Pass a first-stage result to the second-stage explanation. Never raises.

    Returns ``{analysis_id, first_stage_state, first_stage, model_calls, ai_explanation, judgment}``.
    ``first_stage`` is the input, unchanged. ``ai_explanation`` is the ``analyze_anomaly`` result,
    or ``None`` when the model was not asked (normal, unavailable, error, invalid first stage).
    """
    state = _state(first_stage)
    try:
        preserved = deepcopy(first_stage)
    except Exception:  # noqa: BLE001 - 1차 결과가 복사 불가여도 2차 연결은 죽지 않는다
        preserved = first_stage
    explanation, counter = None, (_Counting(backend) if backend is not None else None)
    if state in ("suspect", "insufficient"):
        # build_summary가 안전한 이름·유한 숫자만 남긴다. 관측값 없는 신호는 모델이 지어내므로 뺀다
        rules = [item for item in build_summary({"signals": first_stage.get("signals")})["suspected_rules"]
                 if item["observed"]]
        anomaly = {"alert": True, "signals": {item["rule"]: {"matched": True, "observed": item["observed"],
                                                             "limits": item["limits"]} for item in rules}}
        explanation = analyze_anomaly(anomaly, analysis_id=analysis_id, backend=counter, config=config,
                                      backend_factory=_no_backend)
    return {
        "analysis_id": analysis_id if isinstance(analysis_id, (str, int)) and not isinstance(analysis_id, bool) else None,
        "first_stage_state": state,
        "first_stage": preserved,
        "model_calls": counter.calls if counter else 0,
        "ai_explanation": explanation,
        "judgment": {"verdict": "보류", "confidence": None, "evidence_refs": [], "meaning": MEANING},
    }
