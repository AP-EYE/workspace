"""관측 경로 정규화와 명세·트래픽 대조(#71).

경로는 명세의 템플릿을 먼저 쓰고, 명세에 없으면 숫자·UUID·긴 16진수 조각을 {id}로 바꾼다.
대조 결과는 세 가지다: 명세에만 있음(spec_only), 트래픽에만 있음(traffic_only), 둘 다(both).
"""

from __future__ import annotations

import datetime
import re

from .store import api_id, list_apis, record_change, refresh_status, upsert_api

# ponytail: 숫자, UUID, 16자 이상 16진수(ObjectId, 해시)만 식별자로 본다. 날짜·슬러그는 그대로 남는다
ID_SEGMENT = re.compile(
    r"\d+|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9a-fA-F]{16,}"
)
PARAM = re.compile(r"\{[^/{}]+\}")


def template_pattern(template: str) -> re.Pattern:
    """명세 경로 템플릿(/records/{recordId})을 실제 경로에 맞추는 정규식으로 바꾼다."""
    escaped = re.escape(template).replace(r"\{", "{").replace(r"\}", "}")
    return re.compile(PARAM.sub(r"[^/]+", escaped))


def spec_templates(operations) -> list[tuple[re.Pattern, str, str]]:
    """명세 API({method, path})를 (정규식, 템플릿, 메서드)로 바꾼다.

    고정 조각이 많은 템플릿을 먼저 둔다. /users/me가 /users/{id}보다 먼저 맞아야 한다(OpenAPI 규칙).
    """
    def literal_segments(path: str) -> int:
        return sum(1 for segment in path.split("/") if segment and not PARAM.search(segment))
    pairs = sorted({(op["path"], op["method"].upper()) for op in operations}, key=lambda p: (-literal_segments(p[0]), p))
    return [(template_pattern(path), path, method) for path, method in pairs]


def normalize_path(path: str, templates: list[tuple[re.Pattern, str, str]] = (), method: str = "") -> str:
    """관측 경로를 템플릿으로 묶는다. 같은 메서드의 명세 템플릿을 먼저, 다음으로 다른 메서드의 템플릿을 쓴다.

    명세에 GET /items/{itemId}, POST /items/{id}가 있으면 GET /items/7은 GET 쪽 템플릿을 따른다(#84 리뷰).
    어느 템플릿에도 맞지 않으면 식별자 조각을 {id}로 바꾼다.
    """
    # ponytail: 이벤트마다 템플릿을 처음부터 훑는다(이벤트 수 x 템플릿 수). 느려지면 경로별 결과를 캐시한다
    method = method.upper()
    for same_method in (True, False):
        for pattern, template, template_method in templates:
            if (template_method == method) == same_method and pattern.fullmatch(path):
                return template
    return "/".join("{id}" if ID_SEGMENT.fullmatch(segment) else segment for segment in path.split("/"))


def compare(operations: list[dict], events: list[dict]) -> dict:
    """명세 API(read_spec 결과)와 수집 이벤트(#70)를 대조해 세 분류로 나눈다.

    항목: api_id, method, path, requests(요청 수), statuses(상태별 수), first_seen, last_seen(UTC ...Z).
    메서드가 명세에 없으면 경로가 명세 템플릿에 맞아도 traffic_only다.
    """
    templates = spec_templates(operations)
    seen: dict[str, dict] = {}
    for event in events:
        path = normalize_path(event["path"], templates, event["method"])
        key = api_id(event["method"], path)
        moment = datetime.datetime.fromisoformat(event["time"])
        item = seen.setdefault(key, {"api_id": key, "method": event["method"].upper(), "path": path,
                                     "requests": 0, "statuses": {}, "first": moment, "last": moment})
        item["requests"] += 1
        status = str(event["status"])
        item["statuses"][status] = item["statuses"].get(status, 0) + 1
        item["first"], item["last"] = min(item["first"], moment), max(item["last"], moment)

    spec = {api_id(op["method"], op["path"]): op for op in operations}
    result: dict[str, list[dict]] = {"spec_only": [], "traffic_only": [], "both": []}
    for key in sorted(spec.keys() | seen.keys()):
        if key not in seen:
            op = spec[key]
            result["spec_only"].append({"api_id": key, "method": op["method"], "path": op["path"], "requests": 0,
                                        "statuses": {}, "first_seen": None, "last_seen": None})
            continue
        item = seen[key]
        first, last = item.pop("first"), item.pop("last")
        item["first_seen"], item["last_seen"] = _utc(first), _utc(last)
        result["both" if key in spec else "traffic_only"].append(item)
    return result


def _utc(moment: datetime.datetime) -> str:
    return moment.astimezone(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def stored_state(conn) -> dict:
    """저장소의 누적 상태를 status별 api_id 목록으로 돌려준다."""
    state: dict[str, list[str]] = {"spec_only": [], "traffic_only": [], "both": []}
    for row in list_apis(conn):
        state[row["status"]].append(row["api_id"])
    return state


def adopt_traffic(conn) -> None:
    """명세보다 먼저 들어온 트래픽 행(/items/{id})을 나중에 가져온 명세 행(/items/{itemId})으로 합친다(#84 리뷰).

    같은 메서드의 명세 템플릿에 맞는 트래픽 전용 행만 합친다. 관측 구간은 명세 행으로 옮기고 원래 행은 지운다.
    """
    rows = list_apis(conn)
    templates = spec_templates([row for row in rows if "openapi" in row["sources"]])
    for row in rows:
        if row["sources"] != ["traffic"]:
            continue
        path = normalize_path(row["path"], [t for t in templates if t[2] == row["method"]], row["method"])
        if path == row["path"] or not any(t[1] == path for t in templates):
            continue
        for seen_at in {row["first_seen"], row["last_seen"]}:
            upsert_api(conn, row["method"], path, "traffic", seen_at=seen_at)
        conn.execute("DELETE FROM apis WHERE api_id = %s", (row["api_id"],))


def record_traffic(conn, events: list[dict]) -> dict:
    """이벤트를 저장소에 반영한다. 명세 템플릿은 저장소의 openapi 행에서 읽는다.

    트래픽에서 본 API의 first_seen, last_seen을 넓히고, 모든 행의 status를 다시 매긴다.
    트래픽에서 처음 본 API는 이력(#72)에 observed로 남긴다.
    돌려주는 값은 이번 이벤트만의 대조가 아니라 저장소의 누적 상태다(stored_state, #84 리뷰).
    """
    rows = list_apis(conn)
    operations = [{"method": row["method"], "path": row["path"]} for row in rows if "openapi" in row["sources"]]
    in_traffic = {row["api_id"] for row in rows if "traffic" in row["sources"]}
    result = compare(operations, events)
    for item in result["both"] + result["traffic_only"]:
        for seen_at in {item["first_seen"], item["last_seen"]}:
            upsert_api(conn, item["method"], item["path"], "traffic", seen_at=seen_at)
        if item["api_id"] not in in_traffic:
            record_change(conn, item["api_id"], "observed", "traffic", {"first_seen": item["first_seen"]})
    refresh_status(conn)
    return stored_state(conn)
