"""#150 초안 확인, 3차: 경로를 "주인 제한 / 열림"으로 채점하고 불일치 표시를 기대와 비교한다.

    python check_drafts.py <결과 폴더>       # <결과 폴더>/drafts/*.json → <결과 폴더>/check.json

기대값은 사람이 쓴 정책(Memos)과 보안 공지·수정 코드(wger)로 정했다(**현재 구현이 허용하는 범위** 기준).
프레임워크 연결 전(`coarse`)과 후(`coarse_linked`)를 함께 채점한다. 자동 채점은 보조이며 README에 직접 읽은 판정을 함께 적는다.
"""

import json
import sys
from pathlib import Path

OPEN, RESTRICTED = "open", "restricted"
CONFIGS = ["Weight", "MaxWeight", "Repetitions", "MaxRepetitions", "Sets", "MaxSets", "Rest", "MaxRest", "RiR", "MaxRiR"]


def wger(vulnerable: bool) -> dict:
    expect = {f"{n}ViewSet.get_queryset": RESTRICTED for n in ["NutritionPlan", "Meal", "MealItem", "LogItem"]}
    expect.update({f"{n}ViewSet.nutritional_values": (OPEN if vulnerable else RESTRICTED)
                   for n in ["NutritionPlan", "Meal", "MealItem"]})
    expect["LogItemViewSet.nutritional_values"] = RESTRICTED
    expect.update({f"{n}ConfigViewSet.get_queryset": (OPEN if vulnerable and n in {"Repetitions", "MaxRepetitions"}
                                                     else RESTRICTED) for n in CONFIGS})
    # 루틴은 주인·트레이너 또는 공개(is_public)로 제한된다
    expect.update({f"RoutineViewSet.{n}": RESTRICTED for n in
                   ["get_queryset", "date_sequence_display_mode", "date_sequence_gym_mode", "structure", "logs", "stats"]})
    expect["UserRoutineTemplateViewSet.get_queryset"] = RESTRICTED
    return expect


EXPECT = {
    "memos-0.9.0": {"GET /memo/:memoId": RESTRICTED, "GET /memo": OPEN},  # 목록은 쿼리로 비공개도 읽힘(취약)
    "wger-2.4": wger(vulnerable=True),
    "wger-2.5": wger(vulnerable=False),
}
FLAG_EXPECTED = {("memos-0.9.0", "memo"): True, ("wger-2.4", "nutrition"): True, ("wger-2.4", "routine-config"): True,
                 ("wger-2.5", "nutrition"): False, ("wger-2.5", "routine-config"): False, ("wger-2.5", "routine"): False}


def main() -> None:
    out = Path(sys.argv[1])
    report = []
    totals = {"coarse": [0, 0], "coarse_linked": [0, 0]}
    for path in sorted((out / "drafts").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        app, group = record["app"], record["group"]
        rows = []
        for row in record["endpoints"]:
            expect = EXPECT[app].get(row["endpoint"])
            decision = row["decision"]
            entry = {"endpoint": row["endpoint"], "expected": expect, "facts": decision.get("facts"),
                     "quotes_verified": f"{decision.get('quotes_verified', 0)}/{decision.get('quotes', 0)}"}
            for key in totals:
                entry[key] = decision.get(key)
                if expect:
                    entry[f"{key}_ok"] = decision.get(key) == expect
                    totals[key][0] += decision.get(key) == expect
                    totals[key][1] += 1
            rows.append(entry)
        expected_flag = FLAG_EXPECTED.get((app, group))
        summary = {"draft": path.name, "flag_expected": expected_flag,
                   "flagged": bool(record["inconsistencies"]), "flagged_linked": bool(record["inconsistencies_linked"]),
                   "endpoints": rows}
        report.append(summary)
        scored = [r for r in rows if r["expected"]]
        print(f"{path.stem}: 연결 전 {sum(r['coarse_ok'] for r in scored)}/{len(scored)}, "
              f"연결 후 {sum(r['coarse_linked_ok'] for r in scored)}/{len(scored)}, "
              f"불일치 전/후 {summary['flagged']}/{summary['flagged_linked']} (기대 {expected_flag})")
    for key, (ok, n) in totals.items():
        print(f"전체 {key}: {ok}/{n}")
    (out / "check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
