"""#150 3차 프롬프트 조정 확인: 조정용 경로와 확인용 경로를 나눠 같은 프롬프트로 돌린다.

    python tune_check.py <결과 폴더> <소스 상위 경로> [모델]

조정용(TUNE)은 오류를 보고 프롬프트를 고칠 때 본 경로다. 확인용(HOLDOUT)은 고칠 때 보지 않은 경로다.
확인용에서도 맞는 수가 함께 올라야 일반적인 개선이고, 조정용만 오르면 그 경로들에 맞춘 것이다.
Django `self.get_object()` 경로는 같은 클래스 `get_queryset` 판단으로 연결한 값도 함께 본다(LINK_SOURCES를 같이 돌린다).
"""

import json
import sys
import time
from pathlib import Path

import draft_policy as d

TUNE = [
    ("wger-2.4", "NutritionPlanViewSet.nutritional_values", "open"),
    ("wger-2.5", "NutritionPlanViewSet.nutritional_values", "restricted"),
    ("wger-2.4", "RepetitionsConfigViewSet.get_queryset", "open"),
    ("wger-2.5", "RepetitionsConfigViewSet.get_queryset", "restricted"),
    ("memos-0.9.0", "GET /memo", "open"),
    ("memos-0.9.0", "GET /memo/:memoId", "restricted"),
]
HOLDOUT = [
    ("wger-2.4", "MealViewSet.nutritional_values", "open"),
    ("wger-2.4", "LogItemViewSet.nutritional_values", "restricted"),
    ("wger-2.5", "MealViewSet.nutritional_values", "restricted"),
    ("wger-2.4", "WeightConfigViewSet.get_queryset", "restricted"),
    ("wger-2.4", "MaxRepetitionsConfigViewSet.get_queryset", "open"),
    ("wger-2.4", "RoutineViewSet.structure", "restricted"),
]
LINK_SOURCES = [
    ("wger-2.5", "NutritionPlanViewSet.get_queryset", "restricted"),
    ("wger-2.5", "MealViewSet.get_queryset", "restricted"),
    ("wger-2.4", "RoutineViewSet.get_queryset", "restricted"),
]


def run_one(candidates: dict, source_parent: Path, model: str, app: str, name: str) -> dict:
    units = candidates[app]["units"]
    handler = next(u for u in units if u["kind"] == "handler" and u["name"] == name)
    target_text, target_body = d.unit_code(source_parent / app, handler)
    sent, blocks = {handler["file"]: dict(target_body)}, []
    for unit in d.endpoint_context(units, handler):
        text, body = d.unit_code(source_parent / app, unit)
        blocks.append(text)
        sent.setdefault(unit["file"], {}).update(body)
    user = ("[대상 경로]\n" + target_text + "\n\n[참고]\n" + ("\n\n".join(blocks) or "(없음)")
            + "\n\n[대상 경로]에 대해 1~5번을 답해줘.")
    start = time.time()
    reply = d.ask(model, user)
    text = reply.get("message", {}).get("content", "")
    decision = d.decide(d.parse(text), sent, target_body)
    uses_get_object = "self.get_object()" in "\n".join(target_body.values())
    return {"app": app, "endpoint": name, "class": handler.get("class"), "uses_get_object": uses_get_object,
            "seconds": round(time.time() - start, 1), "prompt_tokens": reply.get("prompt_eval_count"),
            "output_tokens": reply.get("eval_count"), "answer_text": text, "decision": decision}


def main() -> None:
    out, source_parent = Path(sys.argv[1]), Path(sys.argv[2])
    model = sys.argv[3] if len(sys.argv) > 3 else "exaone3.5:2.4b"
    candidates = json.loads((out / "candidates.json").read_text(encoding="utf-8"))
    rows = {}
    for label, cases in (("link", LINK_SOURCES), ("tune", TUNE), ("holdout", HOLDOUT)):
        for app, name, expected in cases:
            row = run_one(candidates, source_parent, model, app, name)
            row.update(set=label, expected=expected)
            rows[(app, name)] = row
            print(f"  [{label}] {app} {name}: {row['decision']['coarse']} (기대 {expected}), {row['seconds']}초", flush=True)
    for row in rows.values():
        linked = row["decision"]["coarse"]
        source = rows.get((row["app"], f"{row['class']}.get_queryset"))
        if row["uses_get_object"] and source:
            linked = source["decision"]["coarse"]
        row["coarse_linked"] = linked
    summary = {}
    for label in ("tune", "holdout", "link"):
        part = [r for r in rows.values() if r["set"] == label]
        summary[label] = {"n": len(part), "correct": sum(r["decision"]["coarse"] == r["expected"] for r in part),
                          "correct_linked": sum(r["coarse_linked"] == r["expected"] for r in part),
                          "seconds_avg": round(sum(r["seconds"] for r in part) / len(part), 1)}
        print(f"{label}: 맞음 {summary[label]['correct']}/{len(part)}, 연결 후 {summary[label]['correct_linked']}/{len(part)}, "
              f"평균 {summary[label]['seconds_avg']}초")
    tag = model.replace(":", "_").replace("/", "_")
    (out / f"tune-{tag}.json").write_text(json.dumps({"model": model, "summary": summary, "rows": list(rows.values())},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
