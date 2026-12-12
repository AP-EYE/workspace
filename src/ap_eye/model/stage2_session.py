"""ES 세션 묶기·32KB 요약·2차 LLM 흐름 분석 실행 CLI (#216)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from ap_eye.collector.session import es_search, group_session
from ap_eye.model.stage2 import catalog, prepare_session_input, render_stage2_prompt
from ap_eye.screening.ownership import load_ownership
from ap_eye.screening.stage2 import handoff_stage2


def main(argv: list[str] | None = None) -> int:
    """python -m ap_eye.model.stage2_session <request_id> [--first-stage file.json] [--ownership file.json] [--dry-run]"""
    parser = argparse.ArgumentParser(description="세션 흐름 기반 2차 LLM 분석 실행")
    parser.add_argument("request_id", help="기준 의심 요청의 http.request.id")
    parser.add_argument("--first-stage", dest="first_stage", help="1차 선별 결과 JSON 파일 경로")
    parser.add_argument("--ownership", help="운영 소유자 설정 JSON 파일 경로 (미지정 시 AP_EYE_OWNERSHIP)")
    parser.add_argument("--dry-run", action="store_true", help="LLM을 부르지 않고 입력 바이트 수와 프롬프트만 출력")
    args = parser.parse_args(argv)

    if args.first_stage:
        first = json.loads(Path(args.first_stage).read_text(encoding="utf-8"))
    else:
        first = {"status": "ok", "decision": "suspect"}
    ownership = load_ownership(args.ownership)

    try:
        events = group_session(es_search(), args.request_id)
    except LookupError as error:
        print(str(error), file=sys.stderr)
        return 1

    if args.dry_run:
        prepared = prepare_session_input(first, events=events, ownership=ownership)
        system, user = render_stage2_prompt(prepared)
        input_bytes = len(json.dumps(prepared, ensure_ascii=False).encode("utf-8"))
        print(json.dumps({
            "input_bytes": input_bytes,
            "schema_version": prepared["schema_version"],
            "catalog": catalog(prepared),
            "system": system,
            "user": json.loads(user),
        }, ensure_ascii=False, indent=1))
        return 0

    aid = args.request_id.strip()[:256] or None
    result = handoff_stage2(first, analysis_id=aid, session_events=events, ownership=ownership)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
