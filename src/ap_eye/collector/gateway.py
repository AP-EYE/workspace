"""게이트웨이 어댑터(#70): #69 nginx 게이트웨이의 JSON 로그를 공통 이벤트로 바꾼다."""

from __future__ import annotations

import datetime
import json
import re
from typing import Iterable

from .masking import masked_headers, sanitize_previews

SOURCE = "gateway"
REQUIRED = ("time", "method", "path", "status")
MAX_FAILURES = 100  # 줄 번호와 이유를 남기는 실패 수. failed는 끝까지 센다
METHOD = re.compile(r"[A-Z]+")
OPAQUE_REQUEST_ID = re.compile(r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")  # 영속화 경계(ops.operations)에서만 통과: 게이트웨이가 발급한 불투명 ID(32 hex/소문자 UUID). session.py 등 읽기 전용 경로는 그대로 둔다
# 요청 출처(#188). 게이트웨이(origin.js)가 원문 대신 남긴 종류. origin.js의 목록과 같아야 한다
# (test_collector_gateway의 OriginKindListTests가 확인). 모르면 "unknown"이고 null은 쓰지 않는다.
IP_KINDS = {"private", "public", "unknown"}
UA_KINDS = {"browser", "app", "tool", "scanner", "other", "none"}
UNKNOWN = "unknown"
# Versioned safe-evidence extension (evidence.js, plan section 3). The gateway reads bodies TRANSIENTLY and persists only
# measurements, token fingerprints and domain-consistent owner/user pseudonyms. Any other shape is "no evidence".
EVIDENCE_SCHEMA = "ap-eye.request-evidence/1"
CONFIG_MARK = re.compile(r"[0-9a-f]{12}")  # #317 review: evidence.js configMark == ownership_settings.config_mark
EVIDENCE_OWNER_STATUSES = ("ok", "not_configured", "no_success", "no_body", "no_owner", "public")  # == ownership.OWNER_STATUSES
MAX_EVIDENCE_OWNERS = 64


class Invalid(ValueError):
    """실패 이유. 입력값을 담지 않는 고정 문구만 쓴다(로그에 섞인 토큰이 집계로 새지 않게)."""


def _utc(value) -> str:
    """시간대가 있는 ISO 8601을 UTC(...Z)로 바꾼다. 시간대가 없으면 순서를 알 수 없어 실패다."""
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise Invalid("invalid time") from None
    if parsed.tzinfo is None:
        raise Invalid("time has no timezone")
    return parsed.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _text(value, field: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise Invalid(f"invalid {field}")
    return value


# 표준 이름(JSESSIONID, PHPSESSID)이나 구분자로 나뉜 세션 접미사(memos_session, connect.sid 등).
SESSION_COOKIE = re.compile(r"(?:^(?:jsessionid|phpsessid)|(?:^|[._-])(?:session(?:id)?|sess(?:id)?|sid))\Z",
                            re.IGNORECASE)


def _actor(headers: dict) -> str | None:
    """요청자: 인증 헤더 지문, 없으면 세션 쿠키 지문. 둘 다 없으면 비로그인(None).

    #213부터 게이트웨이는 쿠키를 {이름: 지문}으로 남긴다. 세션 쿠키만 쓰므로 분석 쿠키 등이 바뀌어도 요청자가 유지된다.
    세션 쿠키 이름이 없는 로그는 전체 쿠키에서 빈 값을 제외하고 쓴다.
    세션 쿠키 이름이 있어도 값이 모두 비어 있으면 비로그인으로 본다. 이전 문자열 로그는 그대로 읽는다.
    """
    authorization = _text(headers.get("authorization"), "request")
    cookie = headers.get("cookie")
    if authorization or cookie is None or isinstance(cookie, str):
        return authorization or cookie
    if not isinstance(cookie, dict) or not all(isinstance(value, str) for value in cookie.values()):
        raise Invalid("invalid request")
    session_names = [name for name in cookie if SESSION_COOKIE.search(name)]
    names = sorted(name for name in (session_names or cookie) if cookie[name])
    return "; ".join(f"{name}={cookie[name]}" for name in names) or None


def _part(part, field: str) -> dict:
    part = {} if part is None else part
    if not isinstance(part, dict):
        raise Invalid(f"invalid {field}")
    headers = {} if part.get("headers") is None else part["headers"]
    body = {} if part.get("body") is None else part["body"]
    if not isinstance(headers, dict) or not isinstance(body, dict):
        raise Invalid(f"invalid {field}")
    result = {
        "content_type": _text(headers.get("content-type"), field),
        "bytes": body.get("bytes"),
        "logged": body.get("logged", "none"),
        "content": body.get("content"),
    }
    previews = masked_headers(headers)
    if previews:
        result["masked_headers"] = previews
    result.update(sanitize_previews(part))
    if field == "response":
        result["set_cookie"] = _issued_cookies(headers.get("set-cookie"))
    return result


def _issued_cookies(value) -> dict:
    """응답 Set-Cookie의 {이름: 지문} (#213 형식). 쿠키 세션 앱의 로그인을 요청자와 잇는 데 쓴다(#233).

    게이트웨이가 만든 `hmac:` 지문만 옮긴다. 이전 문자열 로그, 키 없이 가린 값(***), 빈 값(로그아웃)은
    누구에게나 같아 남을 같은 사람으로 묶을 수 있으므로 버린다. 원문 쿠키 값은 로그에도 없다.
    """
    if not isinstance(value, dict):
        return {}
    return {name: cookie for name, cookie in value.items()
            if isinstance(name, str) and name and isinstance(cookie, str) and cookie.startswith("hmac:")}


def _client(client) -> dict:
    """요청 출처를 지문과 종류로만 옮긴다(#188). 원문은 어떤 경우에도 복사하지 않는다.

    모르는 값은 null 대신 정한 값으로 둔다(교수님 11/16): 지문은 "", 종류는 "unknown".
    #188 이전 로그는 client가 IP 원문 문자열이라 전부 모름이다. 지문 키가 없어 생긴 표식(***)이나
    hmac: 이 아닌 값도 같은 사람으로 묶이지 않게 모름으로 둔다.
    목록에 없는 종류도 줄을 실패로 세지 않고 "unknown"으로 둔다(#190 리뷰). origin.js에 종류를 더했는데
    여기 목록을 못 고쳐도 자동 수집이 멈추지 않는다. 그 요청이 든 창의 종류 피처만 -1이 된다.
    """
    if client is None or isinstance(client, str):
        return {"client_ip": "", "client_ip_kind": UNKNOWN, "user_agent": "", "user_agent_kind": UNKNOWN}
    if not isinstance(client, dict):
        raise Invalid("invalid client")

    def printed(value):
        return value if isinstance(value, str) and value.startswith("hmac:") else ""

    def kind(value, known):
        return value if isinstance(value, str) and value in known else UNKNOWN

    from .geoip import sanitize as geo
    from .ip_reputation import sanitize
    return {"ip_reputation": sanitize(client.get("reputation")), "geo": geo(client.get("geo")),
            "client_ip": printed(client.get("ip")), "client_ip_kind": kind(client.get("ip_kind"), IP_KINDS),
            "user_agent": printed(client.get("ua")), "user_agent_kind": kind(client.get("ua_kind"), UA_KINDS)}


def _count(value, maximum: int) -> int | None:
    return value if type(value) is int and 0 <= value <= maximum else None


def _print(value) -> str | None:
    return value if isinstance(value, str) and value.startswith("hmac:") and 6 < len(value) <= 80 else None


COOKIE_CREDENTIAL = re.compile(
    r"[A-Za-z0-9_.-]{1,128}=hmac:[A-Za-z0-9]{1,74}"
    r"(?:; [A-Za-z0-9_.-]{1,128}=hmac:[A-Za-z0-9]{1,74})*"
)


def _credential(value) -> str | None:
    """A request actor made only from gateway fingerprints, never a raw credential."""
    if _print(value):
        return value
    return value if isinstance(value, str) and len(value) <= 1024 and COOKIE_CREDENTIAL.fullmatch(value) else None


def _evidence(value) -> dict | None:
    """Strictly re-validated gateway evidence, or None (absent, other schema or malformed: unknown, never guessed).

    Only counts, query presence, owner status and bounded login/self fingerprint pairs can pass; nothing else is
    copied, so a hostile or buggy log line cannot smuggle a body, a query value or an identifier through here.
    `config` (#317 review) is the mark of the shared ownership file the gateway derived the line with (12 hex
    characters, ownership_settings.config_mark); absent when it used its own AP_EYE_OWNERSHIP.
    """
    if not isinstance(value, dict) or value.get("schema") != EVIDENCE_SCHEMA:
        return None
    request, response, owners = value.get("request"), value.get("response"), value.get("owners")
    if not all(isinstance(part, dict) for part in (request, response, owners)):
        return None
    ids = owners.get("ids")
    if (owners.get("status") not in EVIDENCE_OWNER_STATUSES or not isinstance(ids, list)
            or len(ids) > MAX_EVIDENCE_OWNERS or not all(_print(item) for item in ids)):
        return None
    login = value.get("login")
    if login is not None and not (isinstance(login, dict) and _print(login.get("token")) and _print(login.get("user"))):
        return None
    query_present = request.get("query_present")
    if "query_present" in request and not isinstance(query_present, bool):
        return None
    self_identity = value.get("self")
    if self_identity is not None and not (
            isinstance(query_present, bool) and isinstance(self_identity, dict)
            and _credential(self_identity.get("credential")) and _print(self_identity.get("user"))):
        return None
    mark = value.get("config")
    if mark is not None and not (isinstance(mark, str) and CONFIG_MARK.fullmatch(mark)):
        return None
    safe_request = {"query_params": _count(request.get("query_params"), 100_000)}
    if "query_present" in request:
        safe_request["query_present"] = query_present
    evidence = {"schema": EVIDENCE_SCHEMA,
                "request": safe_request,
                "response": {"objects": _count(response.get("objects"), 1_000_000)},
                "owners": {"status": owners["status"], "ids": sorted(set(ids))},
                "login": {"token": login["token"], "user": login["user"]} if login else None}
    if "self" in value:
        evidence["self"] = ({"credential": self_identity["credential"], "user": self_identity["user"]}
                            if self_identity else None)
    if mark is not None:
        evidence["config"] = mark
    return evidence


def to_event(record: dict) -> dict:
    """게이트웨이 로그 한 줄(dict)을 공통 이벤트로 바꾼다. 형식이 틀리면 Invalid."""
    missing = [key for key in REQUIRED if record.get(key) in (None, "")]
    if missing:
        raise Invalid("missing " + ", ".join(missing))
    method, path, status = record["method"], record["path"], record["status"]
    if not isinstance(method, str) or not METHOD.fullmatch(method.upper()):
        raise Invalid("invalid method")
    if not isinstance(path, str) or not path.startswith("/"):
        raise Invalid("invalid path")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise Invalid("invalid status")
    request, response = _part(record.get("request"), "request"), _part(record.get("response"), "response")
    headers = (record.get("request") or {}).get("headers") or {}  # _part가 형식을 확인했다
    return {
        "source": SOURCE,
        "request_id": _text(record.get("request_id"), "request_id"),
        "time": _utc(record["time"]),
        "host": _text(record.get("host"), "host"),
        "method": method.upper(),
        "path": path,
        "query": _text(record.get("query"), "query"),  # None = not captured (unknown), "" = no query string
        # Target-app gateway (metadata.js) never logs the query, only whether one existed. Strictly boolean;
        # anything else is unknown (None), never coerced.
        "query_present": record["query_present"] if isinstance(record.get("query_present"), bool) else None,
        "status": status,
        "actor": _actor(headers),
        "duration_ms": record.get("duration_ms"),
        **_client(record.get("client")),
        "request": request,
        "response": response,
        "evidence": _evidence(record.get("evidence")),
    }


def read_gateway_log(lines: Iterable[str]) -> tuple[list[dict], dict]:
    """로그 줄들을 (이벤트 목록, 집계)로 바꾼다. 빈 줄은 세지 않는다.

    실패한 줄은 버리지 않고 집계에 줄 번호와 이유만 남긴다. 이유는 고정 문구라 줄 내용이 섞이지 않는다.
    """
    events, failures = [], []
    received = failed = 0
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        received += 1
        try:
            try:
                record = json.loads(line)
            except ValueError:
                raise Invalid("not JSON") from None
            if not isinstance(record, dict):
                raise Invalid("not a JSON object")
            events.append(to_event(record))
        except Invalid as error:
            reason = str(error)
        except Exception:  # 예상 못 한 형식이어도 한 줄 때문에 나머지를 멈추지 않는다
            reason = "invalid record"
        else:
            continue
        failed += 1
        if len(failures) < MAX_FAILURES:
            failures.append({"line": number, "reason": reason})
    return events, {"received": received, "parsed": len(events), "failed": failed, "failures": failures}
