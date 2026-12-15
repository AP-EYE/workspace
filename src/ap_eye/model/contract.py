"""Model-connector contract: what is sent to a model and what comes back.

The connector takes a *traffic anomaly* (from ``analyzers.behavior_rules.evaluate`` or the
pipeline ``anomaly`` dict) and asks a model to explain, in words, why the window looks unusual.

The legacy explanation path below enforces two rules:

1. **Data scope.** Only an allowlisted *summary* leaves the machine: per suspected rule, the
   rule name (the reason), its numeric observed metrics and their calibrated limits. The API id,
   window, actor, raw request/response bodies, auth values, headers and raw object ids are never
   built into the summary, so they cannot be sent even if a caller passes a richer anomaly dict.
   Every observed and limit value must be a finite number; anything else is dropped. The result
   records which scope was used (``transfer_policy``), not a copy of what was sent.
2. **Explanation is not a verdict.** The result carries an ``explanation`` (the model's words) and
   never a ``verdict`` field. The BOLA verdict (정상 / 보류 / BOLA) is made elsewhere
   (``ap_eye/verdict/read_bola.py``) from request evidence, and callers keep the two in separate
   fields (see ``separate_fields``).

The opt-in #176 contract at the end of this module accepts an LLM's read-BOLA
decision (정상 / 보류 / BOLA), with cited identity, object, authorization and
access findings. It does not change the legacy prompt or run a model itself.
"""

from __future__ import annotations

from copy import deepcopy
import json
import re
from datetime import datetime, timezone
from math import isfinite
from typing import Any

#: Result statuses. ``skipped`` = the first-pass window did not warrant a model call
#: (자료 부족 또는 이상 아님) — kept distinct from a real anomaly and from model failures.
STATUSES = ("ok", "unavailable", "error", "skipped")

#: The only data scope supported for now: send summary numbers only, never raw traffic.
DATA_SCOPES = ("summary",)

#: Rule and metric names must look like the analyzer's identifiers; anything else is dropped so a
#: crafted name cannot smuggle free text (PII, tokens) past the numeric filter.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")

MEANING = "LLM 보조 설명이며 BOLA 판정이 아님"

#: Fixed error codes (#107 계약 4절). Status says how to treat the result, the code says why.
#: The same list is documented in ``src/README.md`` for the screen (#99).
ERROR_CODES = {
    "unavailable": ("config_invalid", "model_unreachable", "model_timeout", "model_error",
                    "invalid_model_response"),
    "error": ("invalid_input", "response_truncated", "empty_response",
              "backend_error"),
    "skipped": ("skipped_insufficient_baseline", "skipped_insufficient_data", "skipped_disabled",
                "skipped_no_alert", "skipped_no_signals"),
}
UNKNOWN = "unknown"


def _numbers_only(values: Any) -> dict:
    """Keep only finite numeric entries under safe names; drop anything that could smuggle text."""
    if not isinstance(values, dict):
        return {}
    return {name: value for name, value in values.items()
            if isinstance(name, str) and _SAFE_NAME.match(name)
            and isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)}


def build_summary(anomaly: dict, *, data_scope: str = "summary") -> dict:
    """Reduce an anomaly result to the allowlisted summary that may be sent to a model.

    Accepts the ``evaluate`` result or the pipeline ``anomaly`` dict. Unknown keys are ignored:
    the summary is *constructed* from an allowlist, so extra fields never reach the model.
    """
    if data_scope not in DATA_SCOPES:
        raise ValueError(f"unsupported data scope {data_scope!r}")
    if not isinstance(anomaly, dict):
        raise ValueError("anomaly must be an object")
    signals = anomaly.get("signals")
    if not isinstance(signals, dict):
        signals = {}
    suspected = []
    for name, signal in signals.items():
        if not isinstance(name, str) or not _SAFE_NAME.match(name):
            continue  # only send the analyzer's own rule names, never arbitrary text
        if not isinstance(signal, dict) or not signal.get("matched"):
            continue
        suspected.append({
            "rule": name,
            "observed": _numbers_only(signal.get("observed")),
            "limits": _numbers_only(signal.get("limits")),
        })
    # 관측값·기준값·사유(발동 규칙)만 보낸다. API 이름·구간·이상 여부 표시는 넣지 않는다.
    return {"suspected_rules": suspected}


#: 지표·규칙의 한글 이름. 운영 화면(`ops/web/operations.js`의 opsMetricNames·opsRuleNames)과 같다.
#: 소형 모델이 지표 뜻을 짐작하다 틀리지 않게(예: 요청 간격을 "응답 지연"으로) 뜻을 같이 준다 (#142).
METRIC_NAMES = {
    "requests": "요청 수", "distinct_ids": "서로 다른 객체 수", "distinct_ratio": "서로 다른 객체 비율",
    "median_gap_seconds": "요청 사이 간격의 중앙값, 초 단위", "error_ratio": "오류 응답 비율",
    "fixed_status_401_count": "401 응답 수", "fixed_status_403_count": "403 응답 수",
    "fixed_status_404_count": "404 응답 수", "fixed_status_5xx_count": "5xx 서버 오류 수",
    "fixed_missing_object_id_count": "객체 ID 없는 요청 수", "fixed_distinct_status_count": "상태 코드 종류 수",
    "fixed_request_span_seconds": "첫 요청부터 마지막 요청까지 걸린 시간, 초 단위", "fixed_avg_status": "평균 상태 코드",
    "fixed_min_status": "최소 상태 코드", "fixed_max_status": "최대 상태 코드",
}
RULE_NAMES = {"many_objects": "여러 객체 조회", "burst": "요청 급증", "denials": "거부 응답 증가"}
#: 기본 규칙(`analyzers/rules.json`)이 뜻하는 상황. 모델이 지표를 거꾸로 해석하지 않게(예: 서로 다른 객체가
#: 많은 것을 "중복 요청"으로) 규칙의 뜻을 한 줄로 준다. 규칙을 바꾸면 여기도 같이 고친다.
RULE_MEANINGS = {
    "many_objects": "한 요청자가 한 구간에서 서로 다른 객체를 평소보다 많이 조회함",
    "burst": "요청 수가 평소보다 많고 요청 사이 간격이 평소보다 짧음",
    "denials": "서로 다른 객체를 평소보다 많이 조회하면서 오류 응답 비율도 평소보다 높음",
}
#: 0~1 사이 비율 지표. 모델이 0.25를 "0.25%"로 쓰지 않게 퍼센트로 바꿔 준다.
RATIO_METRICS = {"distinct_ratio", "error_ratio"}


def _limit_metric(limit_name: str, observed: dict) -> str | None:
    """Which observed metric a limit belongs to.

    ``evaluate`` keys limits by the metric itself; hand-made or ``when`` rules use the limit name
    (``distinct_ids_high``, ``median_gap_low``), so match the name without its ``_high``/``_low``.
    """
    if limit_name in observed:
        return limit_name
    stem = re.sub(r"_(high|low)$", "", limit_name)
    matches = [metric for metric in observed if metric == stem or metric.startswith(stem + "_")]
    return matches[0] if len(matches) == 1 else None


def _number(value: float) -> str:
    """Short number for the prompt. Values below 1 keep two significant digits so 0.04 is not "0".

    Very large or non-finite values are written in short form (``1e+07``, ``inf``) instead of
    hundreds of digits or an ``OverflowError`` from ``int()`` (#143 리뷰).
    """
    if not isfinite(value) or abs(value) >= 1e6:
        return f"{value:.3g}"
    rounded = round(value, 1) if abs(value) >= 1 else float(f"{value:.2g}")
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:.10g}"


def _shown(metric: str, value: float) -> str:
    """How a value is written for the model: ratios as percent, seconds with the unit."""
    if metric in RATIO_METRICS:
        return f"{_number(value * 100)}%"
    if metric.endswith("_seconds"):
        return f"{_number(value)}초"
    return _number(value)


def _comparison(observed: float, limit: float) -> str:
    """Compare in code so the model only has to phrase it; 2B models get ratios wrong (#137)."""
    if observed == limit:
        return "관측이 기준과 같음"
    direction = "높음" if observed > limit else "낮음"
    if limit == 0:
        # 기준이 0이면 배율이 없다. 적어 두지 않으면 모델이 "기준의 100배"처럼 지어냈다
        return f"관측이 기준보다 {direction}, 기준이 0이라 배율 없음"
    if observed == 0:
        # 기준의 0배·"1/무한대"는 뜻이 없다. 요청 간격 0초(같은 초에 몰린 요청)에서 0으로 나눴다 (#143 리뷰)
        return f"관측이 기준보다 {direction}, 관측이 0이라 배율 없음"
    if limit < 0 or observed < 0:
        return f"관측이 기준보다 {direction}, 배율 없음"
    try:
        ratio = observed / limit
        inverse = 1 / ratio
    except (ZeroDivisionError, OverflowError):  # 극단값에서 나눗셈이 넘치거나 0이 됨
        return f"관측이 기준보다 {direction}, 배율 없음"
    if not (isfinite(ratio) and isfinite(inverse)):
        return f"관측이 기준보다 {direction}, 배율 없음"
    if ratio >= 1:
        return f"관측이 기준보다 {direction}, 기준의 {_number(ratio)}배"
    return f"관측이 기준보다 {direction}, 기준의 약 1/{_number(inverse)}"


def _describe(item: dict) -> list[str]:
    lines = []
    paired = set()
    for limit_name, limit in item["limits"].items():
        metric = _limit_metric(limit_name, item["observed"])
        if metric is None:
            continue
        paired.add(metric)
        observed = item["observed"][metric]
        lines.append(f"  - {metric}={observed} ({METRIC_NAMES.get(metric, metric)}): 관측 {_shown(metric, observed)},"
                     f" 기준 {_shown(metric, limit)} → {_comparison(observed, limit)}")
    for metric, observed in item["observed"].items():
        if metric not in paired:
            lines.append(f"  - {metric}={observed} ({METRIC_NAMES.get(metric, metric)}):"
                         f" 관측 {_shown(metric, observed)}, 기준 없음")
    return lines or ["  - 관측값과 기준값 없음"]


def render_prompt(summary: dict) -> tuple[str, str]:
    """Turn the allowlisted summary into (system, user) text. Only summary values appear here.

    Comparisons, percents and rule meanings are derived from those same numbers and fixed rule
    names, so nothing beyond the summary is added.
    """
    system = (
        "너는 API 트래픽 이상 징후를 한국어로 간단히 설명하는 보조자다. "
        "주어진 요약 수치(관측값과 기준값)만 근거로 왜 의심스러운지 설명한다. "
        "비교 결과(높음·낮음, 몇 배)와 퍼센트는 이미 계산해 주었으니 그대로 쓰고 직접 다시 계산하지 마라. "
        "지표와 규칙은 준 뜻대로만 설명한다. "
        "발동한 규칙마다 한 문장씩 쓰고, 마지막에 종합 한 문장을 쓴다. 그 밖의 문장은 쓰지 마라. "
        "배율이 없다고 한 지표에는 배율을 말하지 마라. "
        "번호·제목·마크다운 기호(**, #, `)·목록 기호 없이 평문으로 쓴다. "
        # 형식 예시 문장은 넣지 않는다. qwen2.5:3b가 예시와 지시문을 그대로 베꼈다 (#142 확인)
        "정상/보류/BOLA 같은 인가 판정을 내리지 말고, 수치에 없는 내용을 지어내지 마라."
    )
    lines = []
    if not summary["suspected_rules"]:
        lines.append("발동한 규칙 없음(관측값과 기준값 요약만 제공됨).")
    for item in summary["suspected_rules"]:
        rule = item["rule"]
        label = f"{RULE_NAMES[rule]}({rule})" if rule in RULE_NAMES else rule
        meaning = f": {RULE_MEANINGS[rule]}" if rule in RULE_MEANINGS else ""
        lines.append(f"- 규칙 {label}{meaning}")
        lines.extend(_describe(item))
    lines.append("위 수치가 왜 의심스러운지 설명해줘.")
    return system, "\n".join(lines)


# 줄 머리의 제목(#)·목록 기호(-, *, •)·번호("1. ")만 지운다. "1.0초"처럼 점 뒤에 공백이 없는 숫자는 남긴다.
_MARKUP_LINE = re.compile(r"^\s*(?:#{1,6}\s+|[-*•]\s+|\d{1,2}\.\s+)")


def clean_explanation(text: str) -> str:
    """Drop markdown marks the screen would show literally (``**``, headings, bullets, numbering, backticks)."""
    text = text.replace("**", "").replace("__", "").replace("`", "")
    return "\n".join(_MARKUP_LINE.sub("", line) for line in text.splitlines()).strip()


def make_result(status: str, *, analysis_id: str | int | None = None, explanation: str | None = None,
                error_code: str | None = None, model: str | None = None, model_version: str | None = None,
                transfer_policy: str | None = None) -> dict:
    """Build a connector result in the #107 contract shape. ``explanation`` is never a verdict.

    ``suggested_checks`` is always ``[]`` for now: the connector only writes an explanation.
    """
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    if status == "ok":
        if error_code is not None:
            raise ValueError("ok result must not carry an error_code")
    elif error_code not in ERROR_CODES[status]:
        raise ValueError(f"{status} result needs a fixed error_code, got {error_code!r}")
    return {"analysis_id": analysis_id, "status": status,
            "explanation": explanation if status == "ok" else None,
            "suggested_checks": [], "error_code": error_code,
            "model": model or UNKNOWN, "model_version": model_version or UNKNOWN,
            "transfer_policy": transfer_policy,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "meaning": MEANING}


def separate_fields(anomaly: dict | None, model_result: dict | None, verdict: dict | None) -> dict:
    """Keep the traffic anomaly, the LLM explanation and the BOLA verdict in distinct fields.

    This is the record shape callers (dashboard, reports) store so an LLM explanation can never be
    read as an authorization decision.
    """
    return {"anomaly": anomaly, "ai_explanation": model_result, "verdict": verdict}


# #176: the LLM's read-BOLA decision, not the independent evaluation label.
# Published v1 traffic opinions are not implicitly converted into read-BOLA decisions.
# v4 uses an out-of-range numeric sentinel for unknown confidence, never null/text.
# v5 (#271): identity may be "anonymous" (no auth header or session cookie), and an
# anonymous request that was actually blocked is 정상 without authorization evidence.
STAGE2_SCHEMA_VERSION = "ap-eye.stage2-analysis/5"
STAGE2_RESULT_VERSION = "ap-eye.stage2-result/5"
AZURE_STAGE2_DATA_SCOPE = "categorical_summary"
STAGE2_DATA_SCOPES = (*DATA_SCOPES, AZURE_STAGE2_DATA_SCOPE)
STAGE2_CONFIDENCE_UNKNOWN = -1
STAGE2_DECISIONS = ("정상", "보류", "BOLA")
STAGE2_BASIS_STATES = {
    "identity": ("confirmed", "anonymous", "unknown", "conflicting"),
    "object": ("confirmed", "unknown", "conflicting"),
    "authorization": ("allowed", "denied", "unknown", "conflicting"),
    "access": ("returned", "blocked", "unknown", "conflicting"),
}
STAGE2_EVIDENCE_KINDS = (*STAGE2_BASIS_STATES, "observation")
_STAGE2_DECISION_BASES = {
    "정상": (
        {"identity": "confirmed", "object": "confirmed", "authorization": "allowed", "access": "returned"},
        {"identity": "confirmed", "object": "confirmed", "authorization": "denied", "access": "blocked"},
        # Nothing was read and nobody was authenticated: no read-BOLA, whatever the object or policy.
        {"identity": "anonymous", "access": "blocked"},
    ),
    "BOLA": (
        {"identity": "confirmed", "object": "confirmed", "authorization": "denied", "access": "returned"},
    ),
}


def stage2_combination_matches(states: dict, combination: dict) -> bool:
    """A combination names only the basis items it depends on; the others may hold any state."""
    return all(states.get(kind) == state for kind, state in combination.items())


def stage2_decision_bases() -> dict:
    return deepcopy(_STAGE2_DECISION_BASES)


STAGE2_MAX_RESPONSE_BYTES = 65536
STAGE2_MEANING = "LLM의 읽기 BOLA 판단 결과(정상·보류·BOLA)"
STAGE2_ERROR_CODES = {
    **ERROR_CODES,
    "skipped": ERROR_CODES["skipped"] + ("decision_disagreement",),
    "error": ERROR_CODES["error"] + (
        "invalid_stage2_json", "invalid_stage2_analysis", "unknown_stage2_reference",
        "stage2_response_too_large",
    ),
}
_STAGE2_REF_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}(?![\s\S])"
_STAGE2_REF = re.compile(_STAGE2_REF_PATTERN)


def stage2_analysis_schema() -> dict:
    """Return a fresh JSON Schema for the model-owned analysis body (#176).

    Reference membership/category, Unicode encoding and the raw response byte
    limit are checked in Python beyond this structural schema. Both enforce
    that unresolved findings cannot support 정상 or BOLA.
    Model confidence is self-reported, not a calibrated correctness probability.
    Its numeric sentinel -1 means unknown and must not be treated as a percentage.
    """
    text = {"type": "string", "minLength": 1, "maxLength": 2000, "pattern": r"\S"}
    ref = {"type": "string", "minLength": 1, "maxLength": 128, "pattern": _STAGE2_REF_PATTERN}
    basis = {}
    for name, states in STAGE2_BASIS_STATES.items():
        basis[name] = {
            "type": "object", "additionalProperties": False, "required": ["state", "refs"],
            "properties": {
                "state": {"enum": list(states)},
                "refs": {"type": "array", "maxItems": 16, "uniqueItems": True, "items": deepcopy(ref)},
            },
            "allOf": [
                {"if": {"properties": {"state": {"not": {"const": "unknown"}}}},
                 "then": {"properties": {"refs": {"minItems": 1}}}},
                {"if": {"properties": {"state": {"const": "conflicting"}}},
                 "then": {"properties": {"refs": {"minItems": 2}}}},
            ],
        }
    decisions = [{
        "if": {"properties": {"decision": {"const": "보류"}}},
        "then": {"properties": {"context": {"properties": {"limitations": {"minItems": 1}}}}},
    }]
    for decision, combinations in _STAGE2_DECISION_BASES.items():
        decisions.append({
            "if": {"properties": {"decision": {"const": decision}}},
            "then": {"properties": {
                "evidence": {"minItems": 1},
                "basis": {"anyOf": [
                    {"properties": {key: {"properties": {"state": {"const": state}}}
                                    for key, state in combination.items()}}
                    for combination in combinations
                ]},
            }},
        })
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": STAGE2_SCHEMA_VERSION,
        "type": "object", "additionalProperties": False,
        "required": ["schema_version", "decision", "confidence", "reason", "basis", "evidence", "context"],
        "properties": {
            "schema_version": {"const": STAGE2_SCHEMA_VERSION},
            "decision": {"type": "string", "enum": list(STAGE2_DECISIONS)},
            "confidence": {"type": "number", "anyOf": [
                {"minimum": 0, "maximum": 1}, {"const": STAGE2_CONFIDENCE_UNKNOWN},
            ]},
            "reason": deepcopy(text),
            "basis": {"type": "object", "additionalProperties": False,
                      "required": list(STAGE2_BASIS_STATES), "properties": basis},
            "evidence": {
                "type": "array", "maxItems": 16,
                "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["ref", "reason"],
                    "properties": {"ref": deepcopy(ref), "reason": deepcopy(text)},
                },
            },
            "context": {
                "type": "object", "additionalProperties": False,
                "required": ["refs", "limitations", "suggested_checks"],
                "properties": {
                    "refs": {"type": "array", "maxItems": 16, "uniqueItems": True, "items": ref},
                    "limitations": {"type": "array", "maxItems": 16, "items": deepcopy(text)},
                    "suggested_checks": {"type": "array", "maxItems": 16, "items": text},
                },
            },
        },
        "allOf": decisions,
    }


def stage2_result_schema() -> dict:
    """Return the portable schema for the host-owned storage/dashboard result."""
    short_text = {"type": "string", "minLength": 1, "maxLength": 256, "pattern": r"\S"}
    analysis_ref = {"$ref": "#/$defs/analysis"}
    conditions = [{
        "if": {"properties": {"status": {"const": "ok"}}},
        "then": {"properties": {"analysis": analysis_ref, "error_code": {"type": "null"}}},
    }]
    for status, codes in STAGE2_ERROR_CODES.items():
        conditions.append({
            "if": {"properties": {"status": {"const": status}}},
            "then": {"properties": {"analysis": {"type": "null"}, "error_code": {"enum": list(codes)}}},
        })
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": STAGE2_RESULT_VERSION,
        "type": "object", "additionalProperties": False,
        "required": ["schema_version", "analysis_id", "status", "analysis", "error_code", "model",
                     "model_version", "transfer_policy", "created_at", "meaning"],
        "properties": {
            "schema_version": {"const": STAGE2_RESULT_VERSION},
            "analysis_id": {"anyOf": [deepcopy(short_text), {"type": "integer", "minimum": -(2**53 - 1),
                                                           "maximum": 2**53 - 1}, {"type": "null"}]},
            "status": {"enum": list(STATUSES)},
            "analysis": {"anyOf": [analysis_ref, {"type": "null"}]},
            "error_code": {"type": ["string", "null"]},
            "model": deepcopy(short_text), "model_version": short_text,
            "transfer_policy": {"enum": [*STAGE2_DATA_SCOPES, None]},
            "created_at": {"type": "string", "format": "date-time",
                           "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z(?![\s\S])"},
            "meaning": {"const": STAGE2_MEANING},
        },
        "$defs": {"analysis": stage2_analysis_schema()},
        "allOf": conditions,
    }


class Stage2ContractError(ValueError):
    """Fixed code and schema path only; never echo model text or unknown field names."""

    def __init__(self, code: str, path: str = "$") -> None:
        self.code, self.path = code, path
        super().__init__(f"{code} at {path}")


def _stage2_object(value: Any, keys: set[str], path: str) -> None:
    if not isinstance(value, dict) or value.keys() != keys:
        raise Stage2ContractError("invalid_stage2_analysis", path)


def _stage2_text(value: Any, path: str, maximum: int = 2000) -> None:
    if not isinstance(value, str) or not 1 <= len(value) <= maximum or not value.strip():
        raise Stage2ContractError("invalid_stage2_analysis", path)
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise Stage2ContractError("invalid_stage2_analysis", path) from None


def _stage2_ref(value: Any, path: str) -> None:
    if not isinstance(value, str) or _STAGE2_REF.fullmatch(value) is None:
        raise Stage2ContractError("invalid_stage2_analysis", path)


def _stage2_catalog(values: Any, path: str) -> set[str]:
    # Catalogs come from the caller's exact input snapshot, not from model output.
    if not isinstance(values, (list, tuple, set, frozenset)):
        raise Stage2ContractError("invalid_stage2_analysis", path)
    for value in values:
        _stage2_ref(value, path)
    return set(values)


def _stage2_list(value: Any, path: str) -> None:
    if not isinstance(value, list) or len(value) > 16:
        raise Stage2ContractError("invalid_stage2_analysis", path)


def _stage2_evidence_catalog(values: Any) -> dict[str, str]:
    """Caller-owned mapping of provided source IDs to evidence categories, not gold labels."""
    path = "input.evidence_catalog"
    if not isinstance(values, dict):
        raise Stage2ContractError("invalid_stage2_analysis", path)
    for ref, kind in values.items():
        _stage2_ref(ref, path)
        if not isinstance(kind, str) or kind not in STAGE2_EVIDENCE_KINDS:
            raise Stage2ContractError("invalid_stage2_analysis", path)
    return dict(values)


def validate_stage2_analysis(value: Any, *, evidence_catalog: Any, context_refs: Any = ()) -> dict:
    """Validate and copy an LLM read-BOLA decision using caller-owned source categories.

    Unknown/conflicting findings require 보류. Unsupported 정상/BOLA responses
    are rejected, never silently rewritten. A reference/category check cannot
    establish the truth of the LLM's interpretation; independent evaluation is
    still required. No policy file or active test is a prerequisite.
    """
    known_evidence = _stage2_evidence_catalog(evidence_catalog)
    known_context = _stage2_catalog(context_refs, "input.context_refs")
    _stage2_object(value, {"schema_version", "decision", "confidence", "reason", "basis", "evidence", "context"}, "$")
    if value["schema_version"] != STAGE2_SCHEMA_VERSION:
        raise Stage2ContractError("invalid_stage2_analysis", "$.schema_version")
    if value["decision"] not in STAGE2_DECISIONS:
        raise Stage2ContractError("invalid_stage2_analysis", "$.decision")
    _stage2_text(value["reason"], "$.reason")
    confidence = value["confidence"]
    # Compare before isfinite: huge Python ints must fail without float overflow.
    if (type(confidence) not in (int, float)
            or not (0 <= confidence <= 1 or confidence == STAGE2_CONFIDENCE_UNKNOWN)
            or not isfinite(confidence)):
        raise Stage2ContractError("invalid_stage2_analysis", "$.confidence")
    evidence = value["evidence"]
    _stage2_list(evidence, "$.evidence")
    if value["decision"] != "보류" and not evidence:
        raise Stage2ContractError("invalid_stage2_analysis", "$.evidence")
    cited = set()
    for index, item in enumerate(evidence):
        path = f"$.evidence[{index}]"
        _stage2_object(item, {"ref", "reason"}, path)
        _stage2_ref(item["ref"], path + ".ref")
        _stage2_text(item["reason"], path + ".reason")
        if item["ref"] not in known_evidence:
            raise Stage2ContractError("unknown_stage2_reference", path + ".ref")
        if item["ref"] in cited:
            raise Stage2ContractError("invalid_stage2_analysis", path + ".ref")
        cited.add(item["ref"])
    _stage2_object(value["basis"], set(STAGE2_BASIS_STATES), "$.basis")
    states = {}
    for name, allowed in STAGE2_BASIS_STATES.items():
        path = "$.basis." + name
        finding = value["basis"][name]
        _stage2_object(finding, {"state", "refs"}, path)
        if finding["state"] not in allowed:
            raise Stage2ContractError("invalid_stage2_analysis", path + ".state")
        states[name] = finding["state"]
        refs = finding["refs"]
        _stage2_list(refs, path + ".refs")
        unique = _stage2_catalog(refs, path + ".refs")
        minimum = 0 if finding["state"] == "unknown" else 2 if finding["state"] == "conflicting" else 1
        if len(unique) != len(refs) or len(refs) < minimum:
            raise Stage2ContractError("invalid_stage2_analysis", path + ".refs")
        for ref in refs:
            if ref not in known_evidence:
                raise Stage2ContractError("unknown_stage2_reference", path + ".refs")
            if ref not in cited or known_evidence[ref] != name:
                raise Stage2ContractError("invalid_stage2_analysis", path + ".refs")
    context = value["context"]
    _stage2_object(context, {"refs", "limitations", "suggested_checks"}, "$.context")
    for field in ("refs", "limitations", "suggested_checks"):
        _stage2_list(context[field], f"$.context.{field}")
    for index, ref in enumerate(context["refs"]):
        path = f"$.context.refs[{index}]"
        _stage2_ref(ref, path)
        if ref not in known_context:
            raise Stage2ContractError("unknown_stage2_reference", path)
    if len(set(context["refs"])) != len(context["refs"]):
        raise Stage2ContractError("invalid_stage2_analysis", "$.context.refs")
    for field in ("limitations", "suggested_checks"):
        for index, item in enumerate(context[field]):
            _stage2_text(item, f"$.context.{field}[{index}]")
    if value["decision"] == "보류":
        if not context["limitations"]:
            raise Stage2ContractError("invalid_stage2_analysis", "$.context.limitations")
    elif not any(stage2_combination_matches(states, combination)
                 for combination in _STAGE2_DECISION_BASES[value["decision"]]):
        raise Stage2ContractError("invalid_stage2_analysis", "$.decision")
    return deepcopy(value)


def parse_stage2_analysis(text: str, *, evidence_catalog: Any, context_refs: Any = ()) -> dict:
    """Parse exactly one JSON object. Reject fences, duplicate keys and NaN/Infinity."""
    if not isinstance(text, str):
        raise Stage2ContractError("invalid_stage2_json")
    if len(text) > STAGE2_MAX_RESPONSE_BYTES:
        raise Stage2ContractError("stage2_response_too_large")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError:
        raise Stage2ContractError("invalid_stage2_json") from None
    if size > STAGE2_MAX_RESPONSE_BYTES:
        raise Stage2ContractError("stage2_response_too_large")

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def reject_constant(_value):
        raise ValueError("non-JSON constant")

    try:
        value = json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except (ValueError, RecursionError):
        raise Stage2ContractError("invalid_stage2_json") from None
    return validate_stage2_analysis(value, evidence_catalog=evidence_catalog, context_refs=context_refs)


def make_stage2_result(status: str, *, analysis_id: str | int | None = None,
                       analysis: dict | None = None, error_code: str | None = None,
                       model: str | None = None, model_version: str | None = None,
                       transfer_policy: str | None = None,
                       evidence_catalog: Any = None, context_refs: Any = ()) -> dict:
    """Build the host-owned v4 storage/API envelope; opt-in, not a legacy replacement.

    The caller owns ID, status, model identity, transfer scope and time. A model
    returns only the analysis body. Failure/skip results carry analysis=None.
    Invalid builder arguments raise ValueError; mapping backend failures remains
    the future connector's job. No model is called by any contract function.
    """
    if not isinstance(status, str) or status not in STATUSES:
        raise ValueError("invalid stage2 status")
    if analysis_id is not None:
        if type(analysis_id) is not int:
            _stage2_text(analysis_id, "analysis_id", 256)
        elif not -(2**53 - 1) <= analysis_id <= 2**53 - 1:
            raise ValueError("analysis_id exceeds the JSON safe integer range")
    for name, item in (("model", model), ("model_version", model_version)):
        if item is not None:
            _stage2_text(item, name, 256)
    if transfer_policy is not None and transfer_policy not in STAGE2_DATA_SCOPES:
        raise ValueError("unsupported stage2 transfer policy")
    if status == "ok":
        if error_code is not None:
            raise ValueError("ok stage2 result must not carry an error code")
        analysis = validate_stage2_analysis(analysis, evidence_catalog={} if evidence_catalog is None else evidence_catalog,
                                           context_refs=context_refs)
    elif analysis is not None or error_code not in STAGE2_ERROR_CODES[status]:
        raise ValueError("non-ok stage2 result requires a matching error code and no analysis")
    return {
        "schema_version": STAGE2_RESULT_VERSION, "analysis_id": analysis_id, "status": status,
        "analysis": analysis, "error_code": error_code, "model": model or UNKNOWN,
        "model_version": model_version or UNKNOWN, "transfer_policy": transfer_policy,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "meaning": STAGE2_MEANING,
    }
