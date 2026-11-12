"""#150 초안 작성(로컬 LLM): 근거 선별 후보만 넣어 객체 종류별 접근 정책 초안을 받는다.

    python draft_policy.py <소스 상위 경로> [모델]      # 기본 모델 exaone3.5:2.4b

- 모델에는 후보 코드 조각(줄 번호 포함)만 보낸다. 응답 본문·인증값·사용자 목록은 없다(#149 6절).
- 제품 코드는 바꾸지 않는다. 공통 모델 연결부의 루프백 검사(`validate_local_endpoint`)를 그대로 쓰고,
  긴 입력이 잘리지 않게 Ollama `num_ctx`를 직접 지정한다(현재 연결부는 지정하지 않는다).
- 결과: drafts/<앱>-<객체>.json. 보낸 코드 원문은 저장하지 않고 후보 위치(파일·줄)와 크기만 남긴다.
"""

import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "src"))
from ap_eye.model.connector import validate_local_endpoint  # noqa: E402

ENDPOINT = validate_local_endpoint("http://127.0.0.1:11434")
NUM_CTX, NUM_PREDICT = 16384, 2048

#: 테스트할 객체 묶음: 앱 → {묶음 이름: 후보의 object 힌트 조건}
GROUPS = {
    "memos-0.9.0": {"memo": lambda u: u["object"] == "memo"},
    "wger-2.4": {
        "nutrition": lambda u: u["object"] in {"NutritionPlan", "NutritionPlanInfo", "Meal", "MealItem", "LogItem"},
        "routine-config": lambda u: u["object"].endswith("Config") or u["object"] == "AbstractConfig",
        "routine": lambda u: "Routine" in u["object"] or u["file"].endswith("models/routine.py"),
    },
}
GROUPS["wger-2.5"] = GROUPS["wger-2.4"]

SYSTEM = (
    "너는 API 접근 정책 초안을 쓰는 보조자다. 주어진 코드 조각만 근거로, 각 API 경로·동작이 객체를 누구에게 읽게 하는지 정리한다. "
    "출력은 JSON 하나만 쓴다. 형식: "
    '{"object_type": 문자열, "owner_field": 문자열 또는 null, "visibility_field": 문자열 또는 null, '
    '"rules": {공개 범위 값: "anyone"|"signed_in"|"owner"|"listed"}, '
    '"endpoints": [{"name": 문자열, "who_can_read": "anyone"|"signed_in"|"owner"|"unclear", "evidence": ["파일:줄"]}], '
    '"inconsistencies": [{"description": 문자열, "endpoints": [문자열], "evidence": ["파일:줄"]}], '
    '"questions": [문자열]}. '
    "규칙과 판단마다 근거가 된 코드의 파일:줄을 evidence에 반드시 적는다. 코드에 없는 내용은 지어내지 말고 모르면 unclear로 둔다. "
    "같은 객체를 다루는 경로마다 권한 검사가 다르면 inconsistencies에 적는다. "
    "코드가 허용한다고 해서 의도한 정책이라고 단정하지 말고, 더 엄격한 검사가 다른 경로에 있으면 불일치로 적는다. "
    "운영자에게 확인해야 할 점은 questions에 한국어로 적는다."
)


def numbered(source_root: Path, unit: dict) -> str:
    lines = (source_root / unit["file"]).read_text(encoding="utf-8", errors="replace").splitlines()
    start, end = unit["lines"]
    body = "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))
    return f"### {unit['file']}:{start}-{end} ({unit['name']})\n{body}"


def ask(model: str, user: str) -> dict:
    payload = {"model": model, "stream": False, "format": "json",
               "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
               "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}
    request = urllib.request.Request(f"{ENDPOINT}/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 프록시를 쓰지 않는다
    for attempt in (1, 2):  # 첫 실행에서 일시적인 500이 한 번 나서, 한 번만 다시 시도한다
        try:
            with opener.open(request, timeout=900) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:500]
            print(f"  HTTP {error.code} (시도 {attempt}): {detail}", flush=True)
            if attempt == 2:
                return {"http_error": error.code, "error_detail": detail}
            time.sleep(10)


def main() -> None:
    source_parent = Path(sys.argv[1])
    model = sys.argv[2] if len(sys.argv) > 2 else "exaone3.5:2.4b"
    candidates = json.loads((HERE / "candidates.json").read_text(encoding="utf-8"))
    out = HERE / "drafts"
    out.mkdir(exist_ok=True)
    for app, groups in GROUPS.items():
        for group, wanted in groups.items():
            target = out / f"{app}-{group}.json"
            if target.exists() and json.loads(target.read_text(encoding="utf-8")).get("model") == model:
                print(f"{app}/{group}: 이미 있음, 건너뜀", flush=True)
                continue
            units = [u for u in candidates[app]["units"] if wanted(u)]
            user = "다음 코드 조각만 보고 접근 정책 초안을 JSON으로 써줘.\n\n" + "\n\n".join(
                numbered(source_parent / app, u) for u in units)
            start = time.time()
            reply = ask(model, user)
            elapsed = time.time() - start
            text = reply.get("message", {}).get("content", "")
            try:
                draft, parse_error = json.loads(text), None
            except json.JSONDecodeError as error:
                draft, parse_error = None, str(error)
            record = {
                "app": app, "group": group, "model": model, "num_ctx": NUM_CTX,
                "sent_units": [f"{u['file']}:{u['lines'][0]}-{u['lines'][1]}" for u in units],
                "sent_chars": len(user), "sent_sha256": hashlib.sha256(user.encode("utf-8")).hexdigest(),
                "prompt_tokens": reply.get("prompt_eval_count"), "output_tokens": reply.get("eval_count"),
                "done_reason": reply.get("done_reason"), "seconds": round(elapsed, 1),
                "parse_error": parse_error, "http_error": reply.get("http_error"), "error_detail": reply.get("error_detail"),
                "draft": draft, "raw": None if draft else text,
            }
            (out / f"{app}-{group}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{app}/{group}: 후보 {len(units)}개, {len(user)}자, 입력 {record['prompt_tokens']}토큰, "
                  f"출력 {record['output_tokens']}토큰, {record['done_reason']}, {record['seconds']}초, "
                  f"{'JSON 오류' if parse_error else 'JSON OK'}", flush=True)


if __name__ == "__main__":
    main()
