"""세션 묶기(#224): 1차 의심 요청 하나로 ES에서 같은 사용자의 요청을 시간순으로 모은다.

교수님 11/20 피드백 2: 정찰·인증·정상 요청까지 세션 전체를 2차에 넘긴다.
묶는 근거(basis)는 요청마다 남긴다.
  token   기준 요청과 같은 Authorization 지문
  cookie  기준 요청과 같은 세션 쿠키 지문(collector.gateway.SESSION_COOKIE 이름만)
  login   응답 본문이나 Set-Cookie에 그 지문이 처음 나온 요청(로그인)
  ip      로그인 직전, 같은 IP 지문으로 토큰·세션 쿠키 없이 보낸 요청(정찰)
기준 요청에 토큰·세션 쿠키가 없으면 같은 IP 지문의 비로그인 요청을 모은다(basis ip).

세션은 고정 구간이 아니라 요청 사이 간격으로 자른다(근거: docs/research/2026-11-22-세션-묶기-근거.md).
  토큰·쿠키: 간격 IDLE(30분)을 넘으면 끊는다. Google Analytics 기본값, Spiliopoulou 외(2003) h1 30분
  IP: 간격 IP_GAP(10분)을 넘으면 끊는다. Spiliopoulou 외(2003) h2 10분. IP 지문은 NAT 뒤 여러 사람이
      같을 수 있어 가장 약한 근거라 더 짧게 둔다

결과 이벤트는 collector.gateway.to_event 형식에 basis, anchor를 더한 것이다.
"""

from __future__ import annotations

import base64
import datetime
import json
import os
import sys
import urllib.request
from typing import Callable

from ap_eye.collector.gateway import SESSION_COOKIE, to_event

INDEX = "filebeat-*"
IDLE = datetime.timedelta(minutes=30)  # 토큰·쿠키 세션의 최대 요청 간격
IP_GAP = datetime.timedelta(minutes=10)  # IP로만 묶을 때의 최대 요청 간격
# ponytail: ES에서 기준 앞뒤로 이만큼만 가져와 간격으로 자른다. 이보다 긴 세션은 잘린다
LOOKBACK = datetime.timedelta(hours=6)
LIMIT = 500  # 한 번에 가져올 최대 요청 수. #215 요약이 32KB로 줄인다

Search = Callable[[dict], list]  # ES 검색 본문 -> hits


def es_search(index: str = INDEX) -> Search:
    """ES _search를 부르는 함수. ES_HOST(기본 localhost:9200)와 ES_API_KEY 또는 ES_PASSWORD(elastic)를 쓴다."""
    host = os.environ.get("ES_HOST", "http://localhost:9200").rstrip("/")
    if os.environ.get("ES_API_KEY"):
        auth = "ApiKey " + os.environ["ES_API_KEY"]
    else:
        auth = "Basic " + base64.b64encode(f"elastic:{os.environ['ES_PASSWORD']}".encode()).decode()

    def search(body: dict) -> list:
        request = urllib.request.Request(f"{host}/{index}/_search", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": auth})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)["hits"]["hits"]
    return search


def _get(doc: dict, path: str):
    for key in path.split("."):
        if not isinstance(doc, dict):
            return None
        doc = doc.get(key)
    return doc


def _unwrap(part: dict | None) -> dict | None:
    """Filebeat가 객체가 아닌 본문을 {"_value": 값}으로 감싼 것(#210)을 되돌린다."""
    content = _get(part, "body.content")
    if isinstance(content, dict) and set(content) == {"_value"}:
        part = {**part, "body": {**part["body"], "content": content["_value"]}}
    return part


def to_record(source: dict) -> dict:
    """ES 문서(_source)를 게이트웨이 로그 한 줄 모양으로 되돌린다. filebeat.yml rename의 역방향."""
    gw = source.get("ap_eye") or {}
    return {
        "time": source["@timestamp"],
        "request_id": _get(source, "http.request.id"),
        "method": _get(source, "http.request.method"),
        "status": _get(source, "http.response.status_code"),
        "host": _get(source, "url.domain"),
        "path": _get(source, "url.path"),
        "query": _get(source, "url.query"),
        "client": gw.get("client"),
        "duration_ms": gw.get("duration_ms"),
        "upstream_status": gw.get("upstream_status"),
        "request": _unwrap(gw.get("request")),
        "response": _unwrap(gw.get("response")),
    }


def _session_cookies(headers: dict) -> dict:
    cookie = headers.get("cookie")
    return {name: value for name, value in cookie.items() if SESSION_COOKIE.search(name)} if isinstance(cookie, dict) else {}


def _issued(node) -> bool:
    """응답이 자격 증명(이름이 token으로 끝나는 키의 지문)을 줬는지. 다른 사람의 로그인 응답을 정찰에서 빼는 데 쓴다."""
    if isinstance(node, dict):
        return any((key.lower().replace("_", "").endswith("token") and isinstance(value, str) and value.startswith("hmac:"))
                   or _issued(value) for key, value in node.items())
    return isinstance(node, list) and any(_issued(value) for value in node)


def _someone_else(source: dict) -> bool:
    """정찰에 붙이면 안 되는 요청: 다른 세션 쿠키를 달았거나, 응답으로 토큰·세션 쿠키를 받은(=다른 사람의 로그인) 요청."""
    response = _get(source, "ap_eye.response") or {}
    return bool(_session_cookies(_get(source, "ap_eye.request.headers") or {})
                or _session_cookies({"cookie": _get(response, "headers.set-cookie")})
                or _issued(_get(response, "body.content")))


def _range(start: datetime.datetime, end: datetime.datetime) -> dict:
    return {"range": {"@timestamp": {"gte": start.isoformat(), "lte": end.isoformat()}}}


def _query(must: list, should: list | None = None, must_not: list | None = None, size: int = LIMIT) -> dict:
    query = {"filter": must, "must_not": must_not or []}
    if should:
        query.update(should=should, minimum_should_match=1)
    # 게이트웨이 시각은 초 단위라 같은 초 안의 순서는 파일에 쓴 순서(log.offset)로 정한다
    return {"query": {"bool": query}, "sort": [{"@timestamp": "asc"}, {"log.offset": "asc"}], "size": size}


def _time(hit: dict) -> datetime.datetime:
    return datetime.datetime.fromisoformat(hit["_source"]["@timestamp"])


def _order(hit: dict) -> tuple:
    # ponytail: offset은 파일을 새로 만들면 0부터 다시 센다. 같은 초 안에서만 쓰니 충분하다
    return _time(hit), _get(hit["_source"], "log.offset") or 0, hit["_id"]


def _chain(hits: list, start: dict, gap: datetime.timedelta) -> list:
    """start 요청에서 앞뒤로, 이웃 요청과의 간격이 gap 이하인 동안 이어진 요청만 남긴다."""
    hits = sorted({hit["_id"]: hit for hit in hits + [start]}.values(), key=_order)
    i = j = next(n for n, hit in enumerate(hits) if hit["_id"] == start["_id"])
    while i > 0 and _time(hits[i]) - _time(hits[i - 1]) <= gap:
        i -= 1
    while j + 1 < len(hits) and _time(hits[j + 1]) - _time(hits[j]) <= gap:
        j += 1
    return hits[i:j + 1]


def _anonymous(search: Search, ip: str, start: dict, until: datetime.datetime, limit: int) -> list:
    """같은 IP 지문으로 토큰 없이 보낸 요청 중 start에서 IP_GAP 간격으로 이어진 것. 다른 사람 요청은 뺀다."""
    at = _time(start)
    hits = search(_query([_range(at - LOOKBACK, until), {"term": {"ap_eye.client.ip": ip}}],
                         must_not=[{"exists": {"field": "ap_eye.request.headers.authorization"}}], size=limit))
    return _chain([hit for hit in hits if not _someone_else(hit["_source"])], start, IP_GAP)


def group_session(search: Search, request_id: str, limit: int = LIMIT) -> list[dict]:
    """기준 요청(request_id)과 같은 세션의 요청을 시간순 이벤트로 돌려준다. 기준 요청이 없으면 LookupError."""
    hits = search({"query": {"term": {"http.request.id": request_id}}, "size": 1})
    if not hits:
        raise LookupError("request not found")
    anchor = hits[0]
    headers = _get(anchor["_source"], "ap_eye.request.headers") or {}
    token, cookies = headers.get("authorization"), _session_cookies(headers)
    ip, at = _get(anchor["_source"], "ap_eye.client.ip"), _time(anchor)
    found: dict[str, tuple[dict, str]] = {}  # _id -> (hit, basis). 먼저 정한 근거가 이긴다

    def add(hits: list, basis) -> None:
        for hit in hits:
            found.setdefault(hit["_id"], (hit, basis(hit) if callable(basis) else basis))

    if token or cookies:
        keys = ([{"term": {"ap_eye.request.headers.authorization": token}}] if token else []) +                [{"term": {f"ap_eye.request.headers.cookie.{name}": value}} for name, value in cookies.items()]
        session = _chain(search(_query([_range(at - LOOKBACK, at + LOOKBACK)], keys, size=limit)), anchor, IDLE)

        def basis(hit: dict) -> str:
            return "token" if token and _get(hit["_source"], "ap_eye.request.headers.authorization") == token else "cookie"
        add(session, basis)
        # 로그인: 세션 첫 요청 전 IDLE 안에서 응답 본문(키 이름과 상관없이 flattened 전체)이나
        # Set-Cookie로 그 지문을 처음 준 요청
        issued = ([{"term": {"ap_eye.response.body.content": token}}] if token else []) +                  [{"term": {f"ap_eye.response.headers.set-cookie.{name}": value}} for name, value in cookies.items()]
        login = search(_query([_range(_time(session[0]) - IDLE, _time(session[-1]))], issued, size=1))
        add(login, "login")
        # 정찰: 로그인 요청에서 거꾸로 IP_GAP 간격으로 이어진 비로그인 요청.
        # 로그인을 못 찾으면 붙이지 않는다. 같은 IP의 다른 사람 요청이 섞인다
        if login:
            add(_anonymous(search, _get(login[0]["_source"], "ap_eye.client.ip"), login[0], _time(login[0]), limit), "ip")
    elif ip:
        add(_anonymous(search, ip, anchor, at + LOOKBACK, limit), "ip")
    else:
        add([anchor], "ip")  # 지문 키가 없던 로그. 기준 요청만 넘긴다

    events = []
    for hit, basis in sorted(found.values(), key=lambda item: _order(item[0]))[:limit]:
        event = to_event(to_record(hit["_source"]))
        event.update(basis=basis, anchor=hit["_id"] == anchor["_id"])
        events.append(event)
    return events


def main(argv: list[str]) -> int:
    """python -m ap_eye.collector.session <request_id>: 세션 이벤트를 JSON으로 출력한다."""
    if len(argv) != 1:
        print("usage: python -m ap_eye.collector.session <request_id>", file=sys.stderr)
        return 2
    print(json.dumps(group_session(es_search(), argv[0]), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
