"""세션 묶기(#224): 1차 의심 요청 하나로 ES에서 같은 사용자의 요청을 시간순으로 모은다.

교수님 11/20 피드백 2: 정찰·인증·정상 요청까지 세션 전체를 2차에 넘긴다.
묶는 근거(basis)는 요청마다 남긴다.
  token   기준 요청과 같은 Authorization 지문
  cookie  기준 요청과 같은 세션 쿠키 지문(collector.gateway.SESSION_COOKIE 이름만)
  login   응답 본문이나 Set-Cookie에 그 지문이 처음 나온 요청(로그인)
  connection  로그인이나 세션 요청과 같은 TCP 연결(keep-alive)로 토큰 없이 보낸 요청(정찰). IP가 같아도 확실히 같은 클라이언트
  ip      로그인 직전, 같은 IP·User-Agent 지문으로 토큰·세션 쿠키 없이 보낸 요청(정찰). 가장 약한 근거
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
from ap_eye.collector.exact_search import CollectionError, mapped_body

INDEX = "filebeat-*"
IDLE = datetime.timedelta(minutes=30)  # 토큰·쿠키 세션의 최대 요청 간격
IP_GAP = datetime.timedelta(minutes=10)  # IP로만 묶을 때의 최대 요청 간격
# ponytail: ES에서 기준 앞뒤로 이만큼만 가져와 간격으로 자른다. 이보다 긴 세션은 잘린다
LOOKBACK = datetime.timedelta(hours=6)
LIMIT = 500  # 한 번에 가져올 최대 요청 수. #215 요약이 32KB로 줄인다

Search = Callable[[dict], list]  # ES 검색 본문 -> hits


def es_search(index: str = INDEX, *, strict: bool = False) -> Search:
    """ES _search를 부르는 함수. ES_HOST(기본 127.0.0.1:9200)와 ES_API_KEY 또는 ES_PASSWORD(elastic)를 쓴다."""
    # localhost는 Windows에서 IPv6를 먼저 시도해 호출마다 2초씩 늦다(#224 규모 시험)
    host = os.environ.get("ES_HOST", "http://127.0.0.1:9200").rstrip("/")
    if os.environ.get("ES_API_KEY"):
        auth = "ApiKey " + os.environ["ES_API_KEY"]
    else:
        auth = "Basic " + base64.b64encode(f"elastic:{os.environ['ES_PASSWORD']}".encode()).decode()

    mappings = None

    def search(body: dict) -> list:
        nonlocal mappings
        if not mappings:  # {} until the first index exists; read again instead of caching it
            request = urllib.request.Request(f"{host}/{index}/_mapping", headers={"Authorization": auth})
            with urllib.request.urlopen(request, timeout=30) as response:
                mappings = json.load(response)
        rewritten = mapped_body(body, mappings)
        request = urllib.request.Request(f"{host}/{index}/_search", data=json.dumps(rewritten).encode(),
                                         headers={"Content-Type": "application/json", "Authorization": auth})
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.load(response)
            if result.get('timed_out') or result.get('_shards', {}).get('failed', 0):
                raise CollectionError('incomplete ES search')
            return result["hits"]["hits"]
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
        # versioned safe-evidence extension (evidence.js); to_event re-validates it, never trusts the shape
        "evidence": gw.get("evidence"),
    }


def _session_cookies(headers: dict) -> dict:
    cookie = headers.get("cookie")
    # 빈 값(로그아웃 뒤)은 게이트웨이가 빈 문자열로 남긴다. 누구나 같은 값이라 세션 키로 쓰지 않는다
    return {name: value for name, value in cookie.items() if value and SESSION_COOKIE.search(name)} if isinstance(cookie, dict) else {}


def _issued(node) -> bool:
    """응답이 자격 증명(이름이 token으로 끝나는 키의 지문)을 줬는지. 다른 사람의 로그인 응답을 정찰에서 빼는 데 쓴다."""
    if isinstance(node, dict):
        return any((key.lower().replace("_", "").endswith("token") and isinstance(value, str) and value.startswith("hmac:"))
                   or _issued(value) for key, value in node.items())
    return isinstance(node, list) and any(_issued(value) for value in node)


def _issued_evidence(source: dict) -> bool:
    """The derived-evidence gateway keeps no response body: the issued login token is evidence.login.token."""
    return isinstance(_get(source, "ap_eye.evidence.login.token"), str)


def _someone_else(source: dict) -> bool:
    """정찰에 붙이면 안 되는 요청: 다른 세션 쿠키를 달았거나, 응답으로 토큰·세션 쿠키를 받은(=다른 사람의 로그인) 요청."""
    response = _get(source, "ap_eye.response") or {}
    return bool(_session_cookies(_get(source, "ap_eye.request.headers") or {})
                or _session_cookies({"cookie": _get(response, "headers.set-cookie")})
                or _issued(_get(response, "body.content")) or _issued_evidence(source))


def _range(start: datetime.datetime, end: datetime.datetime) -> dict:
    return {"range": {"@timestamp": {"gte": start.isoformat(), "lte": end.isoformat()}}}


def _query(must: list, should: list | None = None, must_not: list | None = None, size: int = LIMIT,
           order: str = "asc") -> dict:
    query = {"filter": must, "must_not": must_not or []}
    if should:
        query.update(should=should, minimum_should_match=1)
    # 게이트웨이 시각은 초 단위라 같은 초 안의 순서는 파일에 쓴 순서(log.offset)로 정한다
    return {"query": {"bool": query}, "sort": [{"@timestamp": order}, {"log.offset": order}], "size": size}


def _time(hit: dict) -> datetime.datetime:
    return datetime.datetime.fromisoformat(hit["_source"]["@timestamp"])


def _order(hit: dict) -> tuple:
    # ponytail: offset은 파일을 새로 만들면 0부터 다시 센다. 같은 초 안에서만 쓰니 충분하다
    return _time(hit), _get(hit["_source"], "log.offset") or 0, hit["_id"]


def _around(search: Search, must: list, at: datetime.datetime, until: datetime.datetime, limit: int,
            should: list | None = None, must_not: list | None = None) -> list:
    """at 앞은 가까운 것부터(내림차순), 뒤는 until까지 가까운 것부터 limit건씩. 오래된 것부터 가져오면
    요청이 많을 때 기준 근처가 잘린다(#224 규모 시험)."""
    hits = search(_query([_range(at - LOOKBACK, at), *must], should, must_not, limit, "desc"))
    if until > at:
        hits += search(_query([_range(at, until), *must], should, must_not, limit))
    return hits


def _chain(hits: list, start: dict, gap: datetime.timedelta, stop: Callable[[dict], bool] = lambda hit: False,
           forward: bool = True) -> list:
    """start 요청에서 앞뒤로, 이웃 요청과의 간격이 gap 이하인 동안 이어진 요청만 남긴다.
    stop에 걸리는 요청을 만나면 거기서 멈춘다(그 요청은 넣지 않는다). forward=False면 앞쪽(과거)으로만 간다."""
    hits = sorted({hit["_id"]: hit for hit in hits + [start]}.values(), key=_order)
    i = j = next(n for n, hit in enumerate(hits) if hit["_id"] == start["_id"])
    while i > 0 and _time(hits[i]) - _time(hits[i - 1]) <= gap and not stop(hits[i - 1]):
        i -= 1
    while forward and j + 1 < len(hits) and _time(hits[j + 1]) - _time(hits[j]) <= gap and not stop(hits[j + 1]):
        j += 1
    return hits[i:j + 1]


def _anonymous(search: Search, source: list, ip: str, start: dict, until: datetime.datetime | None, limit: int) -> list:
    """같은 IP 지문으로 토큰 없이 보낸 요청 중 start에서 IP_GAP 간격으로 이어진 것.
    다른 사람의 요청(세션 쿠키, 로그인)을 만나면 멈춘다. 건너뛰고 이으면 그 너머의 요청은 누구 것인지 알 수 없다
    (#224 시험: Memos 로그인에서 거슬러 올라가다 앞서 VulnShop을 쓴 다른 사람의 요청 490건이 붙었다)."""
    # IP에 User-Agent 지문까지 같아야 이어 붙인다. 같은 NAT 뒤라도 도구·브라우저가 다르면 다른 사람으로 본다
    ua = _get(start["_source"], "ap_eye.client.ua")
    same = [{"term": {"ap_eye.client.ip": ip}}] + ([{"term": {"ap_eye.client.ua": ua}}] if ua else [])
    # until이 없으면 start 이전만 본다(로그인 직전 정찰). 시각이 초 단위라 같은 초의 뒤 요청은 파일 순서로 거른다
    hits = _around(search, [*source, *same], _time(start), until or _time(start), limit,
                   must_not=[{"exists": {"field": "ap_eye.request.headers.authorization"}}])
    return _chain(hits, start, IP_GAP, stop=lambda hit: _someone_else(hit["_source"]), forward=until is not None)


def _same_connection(search: Search, source: list, hits: list, at: datetime.datetime, limit: int) -> list:
    """hits와 같은 TCP 연결로 토큰 없이 보낸 요청. 연결이 같으면 같은 클라이언트라 IP 사슬보다 강한 근거다."""
    ids = sorted({cid for hit in hits if (cid := _get(hit["_source"], "ap_eye.connection.id"))})
    if not ids:
        return []
    # ponytail: 한 연결을 여러 사용자가 같이 쓰는 프록시(연결 풀)는 고려하지 않는다. 다른 사람의 로그인 응답만 뺀다
    found = _around(search, [*source, {"terms": {"ap_eye.connection.id": ids}}], at, at + LOOKBACK, limit,
                    must_not=[{"exists": {"field": "ap_eye.request.headers.authorization"}}])
    return [hit for hit in found if not _someone_else(hit["_source"])]


def group_session(search: Search, request_id: str, limit: int = LIMIT, *, through_anchor: bool = False) -> list[dict]:
    """기준 요청(request_id)과 같은 세션의 요청을 시간순 이벤트로 돌려준다. 기준 요청이 없으면 LookupError."""
    hits = search({"query": {"term": {"http.request.id": request_id}}, "size": 1})
    if not hits:
        raise LookupError("request not found")
    if _get(hits[0]['_source'], 'http.request.id') != request_id:
        raise CollectionError('anchor exact-match mismatch')
    anchor = hits[0]
    headers = _get(anchor["_source"], "ap_eye.request.headers") or {}
    token, cookies = headers.get("authorization"), _session_cookies(headers)
    ip, at = _get(anchor["_source"], "ap_eye.client.ip"), _time(anchor)
    # 같은 Filebeat(게이트웨이)가 보낸 로그만 본다. 팀이 ES 하나를 같이 쓰면 다른 PC의 사설 IP 지문이 같을 수 있다
    # ponytail: agent.id는 Filebeat 데이터 볼륨을 지우면 바뀐다. 그 전후 로그는 이어지지 않는다
    agent = _get(anchor["_source"], "agent.id")
    source = [{"term": {"agent.id": agent}}] if agent else []
    end = at + LOOKBACK
    if through_anchor:
        # 분석 시점까지만 본다. 검색 범위와 limit 예산을 기준 요청에서 먼저 자른다.
        # 뒤 로그가 limit을 채워 앞선 자기 조회·로그인을 밀어내면 안 된다 (#282 리뷰)
        end = at
        offset = _get(anchor["_source"], "log.offset")
        if offset is not None:
            source.append({"bool": {"must_not": [{"bool": {"filter": [
                _range(at, at), {"range": {"log.offset": {"gt": offset}}}]}}]}})
    found: dict[str, tuple[dict, str]] = {}  # _id -> (hit, basis). 먼저 정한 근거가 이긴다

    def add(hits: list, basis) -> None:
        for hit in hits:
            found.setdefault(hit["_id"], (hit, basis(hit) if callable(basis) else basis))

    if token or cookies:
        keys = (([{"term": {"ap_eye.request.headers.authorization": token}}] if token else [])
                + [{"term": {f"ap_eye.request.headers.cookie.{name}": value}} for name, value in cookies.items()])
        # 토큰이 서로 다르면 쿠키가 같아도 다른 사람이다 (#225 리뷰)
        near = [hit for hit in _around(search, source, at, end, limit, should=keys)
                if not (token and _get(hit["_source"], "ap_eye.request.headers.authorization") not in (None, token))]
        session = _chain(near, anchor, IDLE)

        def basis(hit: dict) -> str:
            return "token" if token and _get(hit["_source"], "ap_eye.request.headers.authorization") == token else "cookie"
        add(session, basis)
        # 로그인: 세션 첫 요청 전 IDLE 안에서 응답 본문(키 이름과 상관없이 flattened 전체)이나
        # Set-Cookie로 그 지문을 처음 준 요청
        issued = (([{"term": {"ap_eye.response.body.content": token}},
                    {"term": {"ap_eye.evidence.login.token": token}}] if token else [])
                  + [{"term": {f"ap_eye.response.headers.set-cookie.{name}": value}} for name, value in cookies.items()])
        # 세션 첫 요청보다 앞선 응답만. 같은 초는 파일 순서로 가른다. 뒤에 같은 쿠키를 다시 준 응답은 로그인이 아니다 (#225 리뷰)
        first = session[0]
        login = [hit for hit in search(_query([_range(_time(first) - IDLE, _time(first)), *source], issued, size=limit, order="desc"))
                 if _order(hit) < _order(first)][:1]
        add(login, "login")
        # 정찰 1: 로그인·세션 요청과 같은 연결로 온 비로그인 요청(강함)
        add(_same_connection(search, source, login + session, _time(session[0]) - LOOKBACK, limit), "connection")
        # 정찰 2: 로그인 요청에서 거꾸로 IP_GAP 간격으로 이어진 같은 IP·UA의 비로그인 요청(약함).
        # 로그인을 못 찾으면 붙이지 않는다. 같은 IP의 다른 사람 요청이 섞인다
        if login:
            add(_anonymous(search, source, _get(login[0]["_source"], "ap_eye.client.ip"), login[0], None, limit), "ip")
    elif ip:
        add(_same_connection(search, source, [anchor], at - LOOKBACK, limit), "connection")
        add(_anonymous(search, source, ip, anchor, end, limit), "ip")
    else:
        add([anchor], "ip")  # 지문 키가 없던 로그. 기준 요청만 넘긴다

    events = []
    # limit을 넘으면 기준 요청·로그인, 토큰·쿠키, 연결, IP 순서로 남기고, 같은 순위에서는 기준 요청에 가까운 것부터
    def rank(item: tuple) -> tuple:
        hit, basis = item
        first = hit["_id"] == anchor["_id"] or basis == "login"
        offset = (_get(hit["_source"], "log.offset") or 0) - (_get(anchor["_source"], "log.offset") or 0)
        return (0 if first else {"ip": 3, "connection": 2}.get(basis, 1)), abs(_time(hit) - at), abs(offset)
    kept = sorted(found.values(), key=rank)[:limit]
    for hit, basis in sorted(kept, key=lambda item: _order(item[0])):
        event = to_event(to_record(hit["_source"]))
        event.update(basis=basis, anchor=hit["_id"] == anchor["_id"])
        events.append(event)
    if through_anchor:
        anchor_pos = next(n for n, event in enumerate(events) if event.get('anchor'))
        events = events[:anchor_pos + 1]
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
