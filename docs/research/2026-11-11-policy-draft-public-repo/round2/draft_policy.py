"""#150 초안 작성(로컬 LLM), 2차: 읽기 경로마다 따로 묻고, 경로끼리 비교는 코드가 한다.

    python draft_policy.py <결과 폴더> <소스 상위 경로> [모델]      # 기본 모델 exaone3.5:2.4b

1차(round1/)와 달라진 점:
- 묶음 전체를 한 번에 묻지 않고 **경로 하나씩** 묻는다. 모델은 "이 경로를 누가 읽을 수 있나"만 답한다.
  1차에서 작은 모델이 여러 경로를 한꺼번에 비교하지 못해 취약 경로를 불일치로 표시하지 못했다.
- 같은 객체 묶음에서 경로마다 답이 다르면 **코드가 불일치로 표시**한다(LLM은 이 단계에서만 쓴다).
- 같은 묶음의 클래스 머리·도우미 함수·응답 형식(직렬화기·구조체)을 맥락으로 함께 준다.
- JSON 스키마로 출력 형식을 강제하고, 근거는 {file, line}으로 받는다. 질문은 한국어, 공개 범위 값은 코드 상수 그대로.

모델에는 후보 코드 조각만 보낸다(#149 6절). 보낸 원문은 저장하지 않고 위치·크기·SHA-256만 남긴다.

wger 2.5(수정 버전)는 대조군이다. 고쳐진 코드에서는 불일치가 나오지 않아야 하고(오탐 확인),
2.4와 몇 줄만 다른 코드에 따라 초안이 달라지는지로 모델이 기억이 아니라 준 코드를 읽는지 본다.
"""

import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "src"))
from ap_eye.model.connector import validate_local_endpoint  # noqa: E402

ENDPOINT = validate_local_endpoint("http://127.0.0.1:11434")
NUM_CTX, NUM_PREDICT = 16384, 1024
WHO = ["anyone", "signed_in", "owner", "owner_or_listed", "by_visibility", "unclear"]

#: 평가할 읽기 경로 묶음(어떤 API를 테스트할지 고르는 것). 실제 시스템에서는 인벤토리의 객체 종류가 이 역할을 한다.
#: 묶음의 맥락(클래스 머리·도우미·응답 형식·모델 규칙)은 아래 group_context()가 코드 구조로 따라간다.
NUTRITION = {"NutritionPlan", "NutritionPlanInfo", "Meal", "MealItem", "LogItem"}
GROUPS = {
    "memos-0.9.0": {"memo": lambda u: u["object"] == "memo"},
    "wger-2.4": {
        "nutrition": lambda u: u["object"] in NUTRITION,
        "routine-config": lambda u: u["object"].endswith("Config"),
        "routine": lambda u: "Routine" in u["object"],
    },
}
GROUPS["wger-2.5"] = GROUPS["wger-2.4"]

SCHEMA = {
    "type": "object",
    "properties": {
        "who_can_read": {"type": "string", "enum": WHO},
        "condition": {"type": "string"},
        "owner_field": {"type": "string"},
        "visibility_field": {"type": "string"},
        "visibility_rules": {"type": "array", "items": {"type": "object", "properties": {
            "value": {"type": "string"}, "who": {"type": "string", "enum": WHO[:4]}}, "required": ["value", "who"]}},
        "exceptions": {"type": "array", "items": {"type": "string"}},
        "evidence": {"type": "array", "items": {"type": "object", "properties": {
            "file": {"type": "string"}, "line": {"type": "integer"}}, "required": ["file", "line"]}},
        "question": {"type": "string"},
    },
    "required": ["who_can_read", "condition", "owner_field", "visibility_field", "visibility_rules",
                 "exceptions", "evidence", "question"],
}

SYSTEM = (
    "너는 API 접근 정책 초안을 쓰는 보조자다. '대상 경로'로 표시한 코드 하나가 **지금 구현에서** 다른 사용자의 객체를 "
    "누구에게 읽게 하는지 판단한다. 의도를 추측하지 말고 코드가 실제로 허용하는 범위를 적는다. "
    "who_can_read 값: anyone(로그인 없이 누구나), signed_in(로그인한 사용자 누구나), owner(객체 주인만), "
    "owner_or_listed(주인과 정해진 다른 사람, 예: 관리자나 공유받은 사람), by_visibility(객체의 공개 범위 값에 따라 다름), unclear(코드로 알 수 없음). "
    "by_visibility이면 visibility_rules에 공개 범위 값(코드의 상수 이름 그대로)마다 누가 읽는지 적는다. "
    "owner_field·visibility_field는 '응답 형식'으로 준 구조체 JSON 태그나 직렬화기 필드 이름을 쓰고, 없으면 빈 문자열로 둔다. "
    # 2차는 프레임워크 힌트(쿼리 파라미터가 조건을 덮는 경우, DRF get_object()와 objects.get()의 차이)를 넣지 않는다.
    # 이번 취약점과 직접 연결돼 답을 알려주는 것에 가깝고, 구조 개선의 효과와 섞이기 때문이다.
    "evidence에는 판단 근거가 된 코드의 파일 경로와 줄 번호를 적는다. condition과 question은 한국어로 쓰고, "
    "운영자에게 확인할 점이 없으면 question은 빈 문자열로 둔다."
)


def code(source_root: Path, unit: dict) -> str:
    lines = (source_root / unit["file"]).read_text(encoding="utf-8", errors="replace").splitlines()
    start, end = unit["lines"]
    return f"### {unit['file']}:{start}-{end} ({unit['name']})\n" + "\n".join(
        f"{n}: {lines[n - 1]}" for n in range(start, end + 1))


def ask(model: str, user: str) -> dict:
    payload = {"model": model, "stream": False, "format": SCHEMA,
               "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
               "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}
    request = urllib.request.Request(f"{ENDPOINT}/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in (1, 2):
        try:
            with opener.open(request, timeout=900) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:500]
            print(f"  HTTP {error.code} (시도 {attempt}): {detail}", flush=True)
            if attempt == 2:
                return {"http_error": error.code, "error_detail": detail}
            time.sleep(10)


def group_context(all_units: list[dict], handlers: list[dict]) -> list[dict]:
    """Context reached from the group's handlers by structure only (no names of known answers).

    class heads of the handlers' classes → helpers they call → serializers they or their classes use
    (Go: struct named after the route) → model save/clean rules of those serializers' models.
    """
    names = {h["name"] for h in handlers}
    classes = {h.get("class") for h in handlers}
    heads = [u for u in all_units if u["kind"] == "class" and u.get("class") in classes]
    helpers = [u for u in all_units if u["kind"] == "helper" and names & set(u.get("called_by", []))]
    serializers = {s for u in handlers + heads for s in u.get("serializers", [])}
    go_structs = {h["object"].capitalize() for h in handlers if h["file"].endswith(".go")}
    schemas = [u for u in all_units if u["kind"] == "schema" and (u["name"] in serializers or u["name"] in go_structs)]
    rules = [u for u in all_units if u["kind"] == "model_rule" and serializers & set(u.get("serializers", []))]
    return heads + helpers + rules + schemas


def main() -> None:
    out, source_parent = Path(sys.argv[1]), Path(sys.argv[2])
    model = sys.argv[3] if len(sys.argv) > 3 else "exaone3.5:2.4b"
    candidates = json.loads((out / "candidates.json").read_text(encoding="utf-8"))
    (out / "drafts").mkdir(exist_ok=True)
    for app, groups in GROUPS.items():
        all_units = candidates[app]["units"]
        for group, wanted in groups.items():
            target = out / "drafts" / f"{app}-{group}.json"
            if target.exists():
                print(f"{app}/{group}: 이미 있음, 건너뜀", flush=True)
                continue
            handlers = [u for u in all_units if u["kind"] == "handler" and wanted(u)]
            context = group_context(all_units, handlers)
            shared = "\n\n".join(code(source_parent / app, u) for u in context)
            results = []
            for handler in handlers:
                user = ("[맥락: 같은 객체의 클래스·도우미 함수·응답 형식]\n" + (shared or "(없음)")
                        + "\n\n[대상 경로]\n" + code(source_parent / app, handler)
                        + "\n\n대상 경로를 다른 사용자가 읽을 수 있는 범위를 JSON으로 답해줘.")
                start = time.time()
                reply = ask(model, user)
                text = reply.get("message", {}).get("content", "")
                try:
                    answer, parse_error = json.loads(text), None
                except json.JSONDecodeError as error:
                    answer, parse_error = None, str(error)
                results.append({
                    "endpoint": handler["name"], "file": handler["file"], "lines": handler["lines"],
                    "sent_units": [f"{u['file']}:{u['lines'][0]}-{u['lines'][1]}" for u in context + [handler]],
                    "sent_chars": len(user), "sent_sha256": hashlib.sha256(user.encode("utf-8")).hexdigest(),
                    "prompt_tokens": reply.get("prompt_eval_count"), "output_tokens": reply.get("eval_count"),
                    "done_reason": reply.get("done_reason"), "seconds": round(time.time() - start, 1),
                    "http_error": reply.get("http_error"), "parse_error": parse_error, "answer": answer,
                })
                print(f"  {app}/{group} {handler['name']}: {answer.get('who_can_read') if answer else '오류'}, "
                      f"입력 {reply.get('prompt_eval_count')}토큰, {results[-1]['seconds']}초", flush=True)
            # 코드가 비교한다: 같은 묶음에서 경로마다 읽을 수 있는 범위가 다르면 불일치
            labels = {}
            for row in results:
                who = (row["answer"] or {}).get("who_can_read", "unclear")
                if who != "unclear":
                    labels.setdefault(who, []).append(row["endpoint"])
            inconsistencies = ([{"by": "code", "groups": labels,
                                 "description": "같은 객체 묶음인데 경로마다 읽을 수 있는 범위가 다르다. 운영자 확인 필요"}]
                               if len(labels) > 1 else [])
            record = {"app": app, "group": group, "model": model, "num_ctx": NUM_CTX,
                      "endpoints": results, "inconsistencies": inconsistencies,
                      "questions": [r["answer"]["question"] for r in results if r["answer"] and r["answer"].get("question")]}
            target.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{app}/{group}: 경로 {len(results)}개, 불일치 {'있음' if inconsistencies else '없음'} {labels}", flush=True)


if __name__ == "__main__":
    main()
