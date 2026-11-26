"""ES 로그로 1차 선별 피처를 뽑는다(#242).

게이트웨이 파일 대신 ES(#212 공통 포맷)에서 [start, end) 로그를 읽고(`collector.es.read_es_events`),
기존 피처 추출을 그대로 쓴다: 요청 단위 `collector_events`, 창 단위 `window`.

창은 start부터 seconds 간격으로 자른다. end를 넘는 마지막 창은 다 모이지 않은 창이라 계산하지 않고
`incomplete_tail_requests`로 센다. 출력에는 가명(요청자·객체·소유자)과 숫자만 있고 원문 값은 없다.

경로(api_id)는 `--spec`으로 받은 OpenAPI 명세의 템플릿으로 묶는다(#243 리뷰). 명세 없이는 숫자·UUID 같은
조각만 {id}로 가려서, 사용자 이름처럼 숫자가 아닌 값이 api_id에 남을 수 있다. 명세를 주면 명세에 없는 경로는
운영 자동 수집처럼 `/unmapped`로 바꾼다. 경로의 어느 조각에 무엇이 들어 있을지 모르기 때문이다.

    cd src
    ES_PASSWORD=... python -m ap_eye.screening.es_features --start 2026-11-25T00:00:00Z --end 2026-11-25T01:00:00Z         --spec openapi.yaml

가명 키는 AP_EYE_PSEUDONYM_KEY(16바이트 이상)를 쓴다. 없으면 실행마다 새 키라, 실행끼리 가명을 비교할 수 없다.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import secrets
import sys

from ap_eye.collector.es import read_es_events
from ap_eye.collector.session import INDEX, Search, es_search
from ap_eye.inventory.openapi import parse_spec, read_spec
from ap_eye.inventory.traffic import spec_templates
from ap_eye.screening.features import MISSING, collector_events, stamp, window

SECONDS = 300  # 기존 규칙 분석기와 같은 5분 창(피처 정의 1절)
UNMAPPED = "/unmapped"  # ops/auto_ingest.py와 같은 이름


def extract(search: Search, start: datetime.datetime, end: datetime.datetime, *, pseudonym_key: bytes,
            seconds: int = SECONDS, ownership=None, templates=()) -> dict:
    """ES [start, end) 로그의 요청 단위 피처와 API×요청자별 창 피처."""
    events, counts = read_es_events(search, start, end)
    rows = collector_events(events, pseudonym_key=pseudonym_key, templates=templates, ownership=ownership)
    unmapped = 0
    if templates:
        # 소유자 규칙은 원래 경로로 맞춘 뒤라 그대로 두고, 밖으로 나가는 경로·객체만 지운다(운영 경로와 같은 결과)
        for event, row in zip(events, rows, strict=True):
            if not any(method == event["method"] and pattern.fullmatch(event["path"])
                       for pattern, _, method in templates):
                row.update(api_id=f"{event['method']} {UNMAPPED}", record_id=None, record_sequential=MISSING)
                unmapped += 1
    coverage = {"coverage_start": start.isoformat(), "coverage_end": end.isoformat()}
    windows, tail = [], 0
    for api_id, actor in sorted({(row["api_id"], row["actor"]) for row in rows if row["actor"]}):
        slots = set()
        for row in rows:
            if (row["api_id"], row["actor"]) == (api_id, actor):
                slot = int((stamp(row["timestamp"]) - start).total_seconds()) // seconds
                if start + datetime.timedelta(seconds=(slot + 1) * seconds) <= end:
                    slots.add(slot)
                else:
                    tail += 1
        for slot in sorted(slots):
            begin = start + datetime.timedelta(seconds=slot * seconds)
            windows.append(window(rows, api_id=api_id, actor=actor, start=begin.isoformat(), seconds=seconds,
                                  **coverage))
    return {"source": "elasticsearch", "start": start.isoformat(), "end": end.isoformat(), "seconds": seconds,
            "counts": counts, "anonymous_requests": sum(1 for row in rows if not row["actor"]),
            "spec_templates": len(templates), "unmapped_requests": unmapped,
            "incomplete_tail_requests": tail, "events": rows, "windows": windows}


def _moment(text: str) -> datetime.datetime:
    value = datetime.datetime.fromisoformat(text)
    if value.utcoffset() is None:
        raise argparse.ArgumentTypeError("time needs a timezone, e.g. 2026-11-25T00:00:00Z")
    return value.astimezone(datetime.timezone.utc)


def main(argv: list[str] | None = None, search: Search | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract first-stage screening features from ES (#242).")
    parser.add_argument("--start", type=_moment, required=True)
    parser.add_argument("--end", type=_moment, required=True)
    parser.add_argument("--seconds", type=int, default=SECONDS)
    parser.add_argument("--index", default=INDEX)
    parser.add_argument("--spec", action="append", default=[],
                        help="OpenAPI/Swagger file (JSON or YAML) for path templates; repeatable")
    parser.add_argument("--ownership", help="ownership JSON (#233) for response owner features")
    parser.add_argument("--windows-only", action="store_true", help="print only the window features")
    args = parser.parse_args(argv)
    key = os.environ.get("AP_EYE_PSEUDONYM_KEY", "").encode() or secrets.token_bytes(32)
    if len(key) < 16:  # collector_events 안쪽 ValueError 대신 여기서 알려 준다(#243 리뷰)
        parser.error("AP_EYE_PSEUDONYM_KEY needs at least 16 bytes")
    operations = []
    for path in args.spec:
        try:
            with open(path, encoding="utf-8") as handle:
                operations += read_spec(parse_spec(handle.read()))[0]
        except (OSError, ValueError) as error:
            parser.error(f"--spec {path}: {error}")
    if not args.spec:
        print("warning: no --spec; non-numeric path segments (e.g. user names) may appear in api_id",
              file=sys.stderr)
    ownership = None
    if args.ownership:
        with open(args.ownership, encoding="utf-8") as handle:
            ownership = json.load(handle)
    result = extract(search or es_search(args.index), args.start, args.end, pseudonym_key=key,
                     seconds=args.seconds, ownership=ownership, templates=spec_templates(operations))
    if args.windows_only:
        result.pop("events")
    json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
