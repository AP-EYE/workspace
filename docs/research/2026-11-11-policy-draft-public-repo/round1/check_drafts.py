"""#150 초안 확인: 근거 인용이 보낸 코드 범위 안인지, 핵심 판단을 했는지 표시한다.

    python check_drafts.py            # drafts/*.json 을 읽어 check.json 을 쓴다

자동 표시는 읽을 곳을 알려주는 보조다. 최종 판정은 초안을 직접 읽고 README 표에 적는다.
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

#: 묶음별로 기대하는 판단(사람이 쓴 정책·보안 공지 기준). 초안 JSON 문자열에서 찾는다
EXPECT = {
    "memo": {"rules": {"PUBLIC": "anyone", "PROTECTED": "signed_in", "PRIVATE": "owner"},
             "flag": r"GET /memo\b(?!/)|visibility.*(쿼리|query|목록|list)|(목록|list).*visibility"},
    "nutrition@2.4": {"flag": r"nutritional_values"},
    "routine-config@2.4": {"flag": r"RepetitionsConfig"},
    "routine": {"flag": r"is_public|공개|public"},
}

CITE = re.compile(r"([\w./-]+\.(?:go|py)):(\d+)(?:-(\d+))?")


def sent_ranges(record: dict) -> dict:
    ranges = {}
    for unit in record["sent_units"]:
        path, span = unit.rsplit(":", 1)
        lo, hi = map(int, span.split("-"))
        ranges.setdefault(path, []).append((lo, hi))
    return ranges


def citations(draft) -> list[str]:
    found = []

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            found.extend(m.group(0) for m in CITE.finditer(value))

    walk(draft)
    return found


def inside(cite: str, ranges: dict) -> bool:
    match = CITE.fullmatch(cite)
    path, lo = match.group(1), int(match.group(2))
    hi = int(match.group(3) or lo)
    candidates = [p for p in ranges if p == path or p.endswith("/" + path) or path.endswith("/" + p)]
    return any(a <= lo and hi <= b for p in candidates for a, b in ranges[p])


def main() -> None:
    report = []
    for path in sorted((HERE / "drafts").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        draft = record["draft"]
        version = record["app"].split("-")[-1]
        expect = EXPECT.get(f"{record['group']}@{version}") or EXPECT.get(record["group"], {})
        cites = citations(draft) if draft else []
        ranges = sent_ranges(record)
        outside = [c for c in cites if not inside(c, ranges)]
        text = json.dumps(draft, ensure_ascii=False) if draft else ""
        flags = draft.get("inconsistencies", []) if isinstance(draft, dict) else []
        row = {
            "draft": path.name, "model": record["model"], "json_ok": draft is not None,
            "done_reason": record["done_reason"], "prompt_tokens": record["prompt_tokens"],
            "seconds": record["seconds"], "citations": len(cites), "citations_outside_sent": outside,
            "inconsistencies": len(flags),
            "expected_flag_found": bool(expect.get("flag") and re.search(expect["flag"], json.dumps(flags, ensure_ascii=False))),
            "rules": draft.get("rules") if isinstance(draft, dict) else None,
            "rules_match": (draft.get("rules") == expect["rules"]) if isinstance(draft, dict) and "rules" in expect else None,
        }
        report.append(row)
        print(f"{path.stem}: JSON {'OK' if row['json_ok'] else '오류'}, 인용 {row['citations']}개(범위 밖 {len(outside)}), "
              f"불일치 {row['inconsistencies']}개, 기대한 불일치 {'있음' if row['expected_flag_found'] else '없음'}"
              + (f", 규칙 일치 {row['rules_match']}" if row["rules_match"] is not None else ""))
    (HERE / "check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
