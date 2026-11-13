"""#150 초안 확인, 2차: 경로별 판단을 기대값과 비교하고, 불일치 표시·근거 인용·필드 이름을 확인한다.

    python check_drafts.py <결과 폴더>       # <결과 폴더>/drafts/*.json → <결과 폴더>/check.json

기대값은 사람이 쓴 정책(Memos)과 보안 공지·수정 코드(wger)로 정했다. **현재 구현이 허용하는 범위** 기준이다.
자동 채점은 보조이며, README에 초안을 직접 읽은 판정을 함께 적는다.
"""

import json
import re
import sys
from pathlib import Path

OPEN = {"anyone", "signed_in"}            # 주인 확인 없이 다른 사용자가 읽을 수 있음
ROUTINE = {"by_visibility", "owner_or_listed"}  # 주인·트레이너 또는 공개(is_public)

CONFIGS = ["Weight", "MaxWeight", "Repetitions", "MaxRepetitions", "Sets", "MaxSets", "Rest", "MaxRest", "RiR", "MaxRiR"]
ROUTINE_ENDPOINTS = {f"RoutineViewSet.{n}": ROUTINE for n in
                     ["get_queryset", "date_sequence_display_mode", "date_sequence_gym_mode", "structure", "logs", "stats"]}
ROUTINE_ENDPOINTS.update({"UserRoutineTemplateViewSet.get_queryset": {"owner", "owner_or_listed"},
                          "PublicRoutineTemplateViewSet.get_queryset": OPEN | {"by_visibility"}})


def wger(vulnerable: bool) -> dict:
    expect = {f"{n}ViewSet.get_queryset": {"owner"} for n in ["NutritionPlan", "Meal", "MealItem", "LogItem"]}
    expect.update({f"{n}ViewSet.nutritional_values": (OPEN if vulnerable else {"owner"})
                   for n in ["NutritionPlan", "Meal", "MealItem"]})
    expect["LogItemViewSet.nutritional_values"] = {"owner"}
    expect.update({f"{n}ConfigViewSet.get_queryset": (OPEN if vulnerable and n in {"Repetitions", "MaxRepetitions"}
                                                     else {"owner"}) for n in CONFIGS})
    expect.update(ROUTINE_ENDPOINTS)
    return expect


EXPECT = {
    # Memos: 상세 조회는 공개 범위별, 목록 조회는 쿼리로 비공개도 읽힘(취약)
    "memos-0.9.0": {"GET /memo/:memoId": {"by_visibility"}, "GET /memo": OPEN},
    "wger-2.4": wger(vulnerable=True),
    "wger-2.5": wger(vulnerable=False),
}
#: 취약 버전에서는 불일치가 나와야 하고, 수정 버전의 같은 묶음에서는 나오지 않아야 한다
FLAG_EXPECTED = {("memos-0.9.0", "memo"): True, ("wger-2.4", "nutrition"): True, ("wger-2.4", "routine-config"): True,
                 ("wger-2.5", "nutrition"): False, ("wger-2.5", "routine-config"): False}
FIELDS = {("memos-0.9.0", "GET /memo/:memoId"): {"owner_field": "creatorId", "visibility_field": "visibility"}}
HANGUL = re.compile(r"[가-힣]")


def inside(evidence: dict, sent: list[str]) -> bool:
    for unit in sent:
        path, span = unit.rsplit(":", 1)
        lo, hi = map(int, span.split("-"))
        name = str(evidence.get("file", ""))
        if (name == path or path.endswith("/" + name) or name.endswith("/" + path)) and lo <= int(evidence.get("line", -1)) <= hi:
            return True
    return False


def main() -> None:
    out = Path(sys.argv[1])
    report, total_ok, total = [], 0, 0
    for path in sorted((out / "drafts").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        app, group = record["app"], record["group"]
        rows = []
        for row in record["endpoints"]:
            answer = row["answer"] or {}
            expect = EXPECT[app].get(row["endpoint"])
            ok = None if expect is None else answer.get("who_can_read") in expect
            if ok is not None:
                total_ok += ok
                total += 1
            evidence = answer.get("evidence", [])
            fields = FIELDS.get((app, row["endpoint"]))
            rows.append({
                "endpoint": row["endpoint"], "who_can_read": answer.get("who_can_read"),
                "expected": sorted(expect) if expect else None, "correct": ok,
                "evidence": len(evidence), "evidence_outside_sent": [e for e in evidence if not inside(e, row["sent_units"])],
                "fields_ok": None if not fields else all(answer.get(k) == v for k, v in fields.items()),
                "question_korean": bool(HANGUL.search(answer.get("question", ""))) if answer.get("question") else None,
                "visibility_rules": answer.get("visibility_rules"), "exceptions": answer.get("exceptions"),
                "prompt_tokens": row["prompt_tokens"], "seconds": row["seconds"],
            })
        flagged = bool(record["inconsistencies"])
        expected_flag = FLAG_EXPECTED.get((app, group))
        report.append({"draft": path.name, "flagged": flagged, "flag_expected": expected_flag,
                       "flag_ok": None if expected_flag is None else flagged == expected_flag,
                       "inconsistencies": record["inconsistencies"], "endpoints": rows})
        scored = [r for r in rows if r["correct"] is not None]
        print(f"{path.stem}: 경로 판단 {sum(r['correct'] for r in scored)}/{len(scored)}, "
              f"불일치 {'있음' if flagged else '없음'}(기대 {expected_flag}), "
              f"근거 범위 밖 {sum(len(r['evidence_outside_sent']) for r in rows)}")
    print(f"전체 경로 판단 {total_ok}/{total}")
    (out / "check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
