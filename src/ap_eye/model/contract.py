"""Model-connector contract: what is sent to a model and what comes back.

The connector takes a *traffic anomaly* (from ``analyzers.behavior_rules.evaluate`` or the
pipeline ``anomaly`` dict) and asks a model to explain, in words, why the window looks unusual.

Two rules this module enforces in code, not just by convention:

1. **Data scope.** Only an allowlisted *summary* leaves the machine: the API id, the window
   length, and, per suspected rule, the numeric observed metrics and their calibrated limits.
   Raw request/response bodies, auth values, headers and raw object ids are never built into the
   summary, so they cannot be sent even if a caller passes a richer anomaly dict. Every observed
   and limit value must be a finite number; anything else is dropped.
2. **Explanation is not a verdict.** The result carries an ``explanation`` (the model's words) and
   never a ``verdict`` field. The BOLA verdict (정상 / 보류 / BOLA) is made elsewhere
   (``ap_eye/verdict/read_bola.py``) from request evidence, and callers keep the two in separate
   fields (see ``separate_fields``).
"""

from __future__ import annotations

import re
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


def _numbers_only(values: Any) -> dict:
    """Keep only finite numeric entries under safe names; drop anything that could smuggle text."""
    if not isinstance(values, dict):
        return {}
    return {name: value for name, value in values.items()
            if isinstance(name, str) and _SAFE_NAME.match(name)
            and isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)}


def _route_only(api_id: str) -> str:
    """Keep only the method + path template; drop any query string or fragment that could carry
    a real id or token (e.g. ``?token=...``). The analyzer/inventory already templates the path."""
    return api_id.split("?", 1)[0].split("#", 1)[0].strip()


def build_summary(anomaly: dict, *, data_scope: str = "summary") -> dict:
    """Reduce an anomaly result to the allowlisted summary that may be sent to a model.

    Accepts the ``evaluate`` result or the pipeline ``anomaly`` dict. Unknown keys are ignored:
    the summary is *constructed* from an allowlist, so extra fields never reach the model.
    """
    if data_scope not in DATA_SCOPES:
        raise ValueError(f"unsupported data scope {data_scope!r}")
    api_id = anomaly.get("api_id")
    if not isinstance(api_id, str) or not _route_only(api_id):
        raise ValueError("anomaly needs a string api_id")
    api_id = _route_only(api_id)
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
    window_seconds = anomaly.get("duration_seconds")
    summary = {"api_id": api_id,
               "window_seconds": window_seconds if isinstance(window_seconds, int) else None,
               "anomaly": bool(anomaly.get("alert") or anomaly.get("anomalous")),
               "suspected_rules": suspected}
    return summary


def render_prompt(summary: dict) -> tuple[str, str]:
    """Turn the allowlisted summary into (system, user) text. Only summary values appear here."""
    system = (
        "너는 API 트래픽 이상 징후를 한국어로 간단히 설명하는 보조자다. "
        "주어진 요약 수치(관측값과 기준값)만 근거로 2~4문장으로 왜 의심스러운지 설명한다. "
        "정상/보류/BOLA 같은 인가 판정을 내리지 말고, 수치에 없는 내용을 지어내지 마라."
    )
    lines = [f"대상 API: {summary['api_id']}"]
    if summary.get("window_seconds"):
        lines.append(f"관측 구간 길이: {summary['window_seconds']}초")
    if not summary["suspected_rules"]:
        lines.append("발동한 규칙 없음(관측값과 기준값 요약만 제공됨).")
    for item in summary["suspected_rules"]:
        observed = ", ".join(f"{k}={v}" for k, v in item["observed"].items()) or "없음"
        limits = ", ".join(f"{k}={v}" for k, v in item["limits"].items()) or "없음"
        lines.append(f"- 규칙 '{item['rule']}': 관측값({observed}) / 기준값({limits})")
    lines.append("위 수치가 왜 의심스러운지 설명해줘.")
    return system, "\n".join(lines)


def make_result(status: str, *, model: str | None = None, explanation: str | None = None,
                sent: dict | None = None, error: str | None = None) -> dict:
    """Build a connector result. ``explanation`` is the model's words, never a verdict."""
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    if status != "ok" and not error:
        raise ValueError(f"{status} result needs an error reason")
    return {"status": status, "model": model, "explanation": explanation if status == "ok" else None,
            "sent": sent or {}, "error": error, "meaning": MEANING}


def separate_fields(anomaly: dict | None, model_result: dict | None, verdict: dict | None) -> dict:
    """Keep the traffic anomaly, the LLM explanation and the BOLA verdict in distinct fields.

    This is the record shape callers (dashboard, reports) store so an LLM explanation can never be
    read as an authorization decision.
    """
    return {"anomaly": anomaly, "ai_explanation": model_result, "verdict": verdict}
