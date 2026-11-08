"""Model-connector contract: what is sent to a model and what comes back.

The connector takes a *traffic anomaly* (from ``analyzers.behavior_rules.evaluate`` or the
pipeline ``anomaly`` dict) and asks a model to explain, in words, why the window looks unusual.

Two rules this module enforces in code, not just by convention:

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
"""

from __future__ import annotations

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
    return f"{round(value, 1):g}"


def _comparison(observed: float, limit: float) -> str:
    """Compare in code so the model only has to phrase it; 2B models get ratios wrong (#137)."""
    if observed == limit:
        return "기준과 같음"
    direction = "높음" if observed > limit else "낮음"
    if limit <= 0 or observed < 0:
        return f"기준보다 {direction}"
    ratio = observed / limit
    if ratio >= 1:
        return f"기준보다 {direction}, 기준의 {_number(ratio)}배"
    return f"기준보다 {direction}, 기준의 약 1/{_number(1 / ratio)}"


def _describe(item: dict) -> list[str]:
    lines = []
    paired = set()
    for limit_name, limit in item["limits"].items():
        metric = _limit_metric(limit_name, item["observed"])
        if metric is None:
            continue
        paired.add(metric)
        observed = item["observed"][metric]
        lines.append(f"  - {metric}={observed} ({METRIC_NAMES.get(metric, metric)}), 기준 {limit}"
                     f" → {_comparison(observed, limit)}")
    for metric, observed in item["observed"].items():
        if metric not in paired:
            lines.append(f"  - {metric}={observed} ({METRIC_NAMES.get(metric, metric)}), 기준 없음")
    return lines or ["  - 관측값과 기준값 없음"]


def render_prompt(summary: dict) -> tuple[str, str]:
    """Turn the allowlisted summary into (system, user) text. Only summary values appear here.

    Comparisons are computed from those same numbers, so nothing beyond the summary is added.
    """
    system = (
        "너는 API 트래픽 이상 징후를 한국어로 간단히 설명하는 보조자다. "
        "주어진 요약 수치(관측값과 기준값)만 근거로 왜 의심스러운지 설명한다. "
        "비교 결과(높음·낮음, 몇 배)는 이미 계산해 주었으니 그대로 쓰고 직접 다시 계산하지 마라. "
        "지표는 괄호 안에 준 뜻대로만 설명한다. "
        "발동한 규칙마다 한 문장씩, 전체 2~4문장의 평문으로 쓴다. 마크다운 기호(**, #, `)와 목록 기호를 쓰지 마라. "
        "정상/보류/BOLA 같은 인가 판정을 내리지 말고, 수치에 없는 내용을 지어내지 마라."
    )
    lines = []
    if not summary["suspected_rules"]:
        lines.append("발동한 규칙 없음(관측값과 기준값 요약만 제공됨).")
    for item in summary["suspected_rules"]:
        rule = item["rule"]
        label = f"{RULE_NAMES[rule]}({rule})" if rule in RULE_NAMES else rule
        lines.append(f"- 규칙 {label}")
        lines.extend(_describe(item))
    lines.append("위 수치가 왜 의심스러운지 설명해줘.")
    return system, "\n".join(lines)


_MARKUP_LINE = re.compile(r"^\s*(?:#{1,6}\s+|[-*•]\s+)")


def clean_explanation(text: str) -> str:
    """Drop markdown marks the screen would show literally (``**``, headings, bullets, backticks)."""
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
