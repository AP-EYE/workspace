"""ES에서 게이트웨이 로그를 읽어 공통 이벤트로 바꾼다(#242).

Filebeat가 ES에 넣은 게이트웨이 로그(#212 공통 포맷)를 기간으로 끝까지 읽는다. 문서는 #225의
`session.to_record()`로 게이트웨이 로그 한 줄 모양으로 되돌리고 `gateway.to_event()`로 바꾼다.
그래서 결과는 `read_gateway_log()`와 같은 (이벤트 목록, 집계)이고, 피처 추출(`collector_events`,
`window`)을 고치지 않고 그대로 쓴다.

정렬은 게이트웨이 시각(@timestamp, 초 단위) → 같은 초 안의 파일 순서(log.offset) → 요청 ID다.
페이지는 search_after로 넘긴다. 요청 ID까지 넣어 같은 초·같은 위치의 문서가 페이지 경계에서 빠지지 않게 한다.
"""

from __future__ import annotations

import datetime

from ap_eye.collector.gateway import MAX_FAILURES, Invalid, to_event
from ap_eye.collector.session import Search, to_record

PAGE = 1000
SORT = [{"@timestamp": "asc"}, {"log.offset": "asc"}, {"http.request.id": "asc"}]


def _iso(value: datetime.datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("ES range needs a timezone")
    return value.isoformat()


def read_es_events(search: Search, start: datetime.datetime, end: datetime.datetime, *,
                   page: int = PAGE) -> tuple[list[dict], dict]:
    """[start, end) 사이 게이트웨이 로그를 시간순으로 모두 읽는다. 깨진 문서는 버리지 않고 집계에 남긴다.

    집계는 read_gateway_log와 같은 키다. failures의 "line"은 읽은 순서(1부터)이고 이유는 고정 문구만 쓴다.
    """
    low, high = _iso(start), _iso(end)
    if end <= start:
        raise ValueError("end must be after start")
    body = {"query": {"bool": {"filter": [{"range": {"@timestamp": {"gte": low, "lt": high}}}]}},
            "sort": SORT, "size": page}
    events, failures = [], []
    received = failed = 0
    after = None
    while True:
        hits = search({**body, "search_after": after} if after is not None else body)
        for hit in hits:
            received += 1
            try:
                events.append(to_event(to_record(hit["_source"])))
                continue
            except Invalid as error:
                reason = str(error)
            except Exception:  # 예상 못 한 형식이어도 한 문서 때문에 나머지를 멈추지 않는다
                reason = "invalid record"
            failed += 1
            if len(failures) < MAX_FAILURES:
                failures.append({"line": received, "reason": reason})
        if len(hits) < page:
            break
        after = hits[-1]["sort"]
    return events, {"received": received, "parsed": len(events), "failed": failed, "failures": failures}
