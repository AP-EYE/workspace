"""게이트웨이 어댑터(#70): #69 nginx 게이트웨이의 JSON 로그를 공통 이벤트로 바꾼다."""

from __future__ import annotations

import datetime
import json
from typing import Iterable

SOURCE = "gateway"
REQUIRED = ("time", "method", "path", "status")
MAX_FAILURES = 100  # 줄 번호와 이유를 남기는 실패 수. failed는 끝까지 센다


def _utc(value: str) -> str:
    """시간대가 있는 ISO 8601을 UTC(...Z)로 바꾼다. 시간대가 없으면 순서를 알 수 없어 실패다."""
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("time has no timezone")
    return parsed.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _part(part: dict) -> dict:
    body = part.get("body") or {}
    return {
        "content_type": (part.get("headers") or {}).get("content-type"),
        "bytes": body.get("bytes"),
        "logged": body.get("logged", "none"),
        "content": body.get("content"),
    }


def to_event(record: dict) -> dict:
    """게이트웨이 로그 한 줄(dict)을 공통 이벤트로 바꾼다. 필수 값이 없으면 ValueError."""
    missing = [key for key in REQUIRED if record.get(key) in (None, "")]
    if missing:
        raise ValueError("missing " + ", ".join(missing))
    request, response = record.get("request") or {}, record.get("response") or {}
    headers = request.get("headers") or {}
    return {
        "source": SOURCE,
        "request_id": record.get("request_id"),
        "time": _utc(record["time"]),
        "host": record.get("host"),
        "method": str(record["method"]).upper(),
        "path": record["path"],
        "query": record.get("query") or "",
        "status": int(record["status"]),
        # 요청자: 게이트웨이가 남긴 인증 헤더 지문, 없으면 쿠키 지문. 둘 다 없으면 비로그인(None)
        "actor": headers.get("authorization") or headers.get("cookie"),
        "duration_ms": record.get("duration_ms"),
        "request": _part(request),
        "response": _part(response),
    }


def read_gateway_log(lines: Iterable[str]) -> tuple[list[dict], dict]:
    """로그 줄들을 (이벤트 목록, 집계)로 바꾼다. 빈 줄은 세지 않는다.

    실패한 줄은 버리지 않고 집계에 줄 번호와 이유만 남긴다. 줄 내용은 민감 값이 섞였을 수 있어 남기지 않는다.
    """
    events, failures = [], []
    received = failed = 0
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        received += 1
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError("not a JSON object")
            events.append(to_event(record))
        except (ValueError, TypeError, AttributeError) as error:  # 한 줄이 깨져도 나머지는 계속 읽는다
            failed += 1
            if len(failures) < MAX_FAILURES:
                failures.append({"line": number, "reason": str(error)})
    return events, {"received": received, "parsed": len(events), "failed": failed, "failures": failures}
