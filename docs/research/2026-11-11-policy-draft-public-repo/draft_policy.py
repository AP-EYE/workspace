"""#150 초안 작성, 3차: LLM은 코드에서 사실만 평문으로 답하고, 정리·검증·판단·비교는 코드가 한다.

    python draft_policy.py <결과 폴더> <소스 상위 경로> [모델]      # 기본 모델 exaone3.5:2.4b

2차(round2/)는 6개 보기 중 하나를 고르게 했더니 77%가 한 값에 몰렸다. 3차 사전 시험에서 확인한 것:
- JSON 스키마로 형식을 강제하면 작은 모델이 빈 배열·unknown만 채웠다. 1차처럼 형식을 풀어 주면 내용이 풍부했다.
- 맥락 코드를 앞에 두면 대상 경로의 코드로 착각했다. 대상 경로를 먼저 보여 준다.
- Django의 `self.get_object()`는 같은 클래스 `get_queryset()` 결과에서 고르는데, 코드 텍스트만으로는 모델이 이를 알 수 없어
  수정 버전(2.5)도 "사용자 비교 없음"으로 읽혔다.

3차 방식:
1. LLM: 다섯 가지 사실을 번호대로 평문으로 답한다. 각 답은 예/아니오/모름으로 시작하고 근거 코드를 백틱으로 인용한다.
   ① 대상 경로 안에서 객체를 가져오는 줄 ② 로그인 사용자와 객체 필드 비교 ③ 공개·공유 같은 필드 값 조건
   ④ 클라이언트 값이 ②③ 조건을 바꾸는지(객체 ID 선택은 제외) ⑤ 거부 코드.
   어떤 앱의 읽기 경로에도 같은 질문이다(OWASP API1 BOLA 점검 항목을 쪼갠 것). 특정 앱을 가리키는 힌트는 없다.
2. 코드: 답에서 예/아니오/모름과 인용을 뽑고, 인용이 보낸 코드에 실제로 있는지 검증한다. 근거 없는 "예"는 "모름"이다.
3. 코드: 사실 조합으로 "주인 제한 / 열림 / 모름"을 정하고, 같은 묶음에서 제한과 열림이 섞이면 불일치로 표시한다.
4. 코드(프레임워크 연결, 프롬프트에는 넣지 않음): Django 경로가 `self.get_object()`를 부르면 그 판단을 같은 클래스
   `get_queryset` 경로의 판단으로 대신한다. 연결한 결과(`coarse_linked`)와 하지 않은 결과(`coarse`)를 둘 다 남긴다.

모델에는 후보 코드 조각만 보낸다(#149 6절). 보낸 원문은 저장하지 않고 위치·크기·SHA-256만 남긴다.
wger 2.5(수정 버전)는 대조군이다. 고쳐진 코드에서는 불일치가 나오지 않아야 한다.
"""

import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "src"))
from ap_eye.model.connector import validate_local_endpoint  # noqa: E402

ENDPOINT = validate_local_endpoint("http://127.0.0.1:11434")
NUM_CTX, NUM_PREDICT = 16384, 350  # 출력 한도: 답을 번호마다 한 줄로 받는다
REQUEST_TIMEOUT = 300
SEED = 150  # 고정 seed(temperature 0과 함께 같은 입력이면 같은 답)
QUOTE_SIMILARITY = 0.9  # 인용이 실제 줄과 90% 이상 같으면 오타로 보고 인정

#: 평가할 읽기 경로 묶음(테스트할 API를 고르는 것). 실제 시스템에서는 인벤토리의 객체 종류가 이 역할을 한다.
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

SYSTEM = (
    "너는 코드에서 사실만 찾아 적는 보조자다. 판단이나 추측은 하지 않고, 코드에 없는 이름을 지어내지 않는다. "
    "'[대상 경로]' 코드에 대해 다섯 가지를 번호대로 답한다. 각 줄은 반드시 번호와 마침표 다음에 예, 아니오, 모름 중 한 단어로 시작하고, "
    "그 뒤에 근거 코드를 백틱(`)으로 감싸 한 줄씩 그대로 인용한다. 인용은 줄마다 최대 두 개다. "
    "'[참고]' 코드는 대상 경로가 그 함수를 직접 부를 때만 근거로 쓴다. "
    "로그인 사용자 값은 서버가 세션이나 토큰에서 꺼낸 지금 요청한 사용자다. 클라이언트가 보낸 값이 아니다.\n"
    # 질문 정의(3차 재실행 전 수정): 4개 경로 시험에서 함수 정의 줄을 인용하고, 내부 플래그를 클라이언트 값으로 보고,
    # 정상 반환·서버 오류를 거부로 읽었다. 특정 앱이 아니라 각 질문의 뜻을 분명히 했다.
    "1. [대상 경로] 안에서 객체를 실제로 조회하거나 돌려주는 줄은? 함수 정의 줄(def, func)이 아니라 [대상 경로] 안의 그 줄을 인용한다.\n"
    "2. 1의 줄(또는 그 줄이 직접 부르는 [참고]의 함수)에 지금 요청한 로그인 사용자와 객체 필드를 비교하는 조건이 있는가? "
    "그 코드에 비교가 보이지 않으면 '아니오'다.\n"
    "3. 1의 줄(또는 그 줄이 직접 부르는 [참고]의 함수)에서 객체의 공개·공유 여부 같은 필드 값에 따라 결과가 달라지는가?\n"
    "4. 2나 3의 조건에 쓰이는 값을 클라이언트가 보낸 값으로 정하거나 덮어쓰는가? 클라이언트 값은 요청의 경로·쿼리·본문 값뿐이고 "
    "로그인 사용자 값, 서버 설정, 내부 플래그는 아니다. 객체 ID로 객체를 고르는 것은 해당하지 않는다.\n"
    "5. [대상 경로] 안에 권한 때문에 객체를 돌려주지 않는 코드가 있는가? 403·404 같은 접근 거부 상태나 빈 결과를 돌려주면 '예'다. "
    "서버 오류, 입력 형식 오류, 정상 반환은 해당하지 않는다.\n"
    # 속도: 질문을 되풀이하거나 코드 블록을 붙이면 출력이 길어져 CPU에서 경로당 1분 넘게 걸렸다
    # 형식 틀(자리표시 줄)은 넣지 않는다. 3·4차에서 exaone이 `<예|아니오|모름>`을, coder가 `근거 코드`를 그대로 베꼈다.
    "질문을 다시 쓰지 말고 다섯 줄만 쓴다. 각 줄은 번호와 마침표, 예·아니오·모름 중 한 단어, "
    "근거가 있으면 백틱으로 감싼 실제 코드 한 줄을 차례로 쓴다. 설명과 코드 블록은 쓰지 않는다."
)

ANSWER = re.compile(r"(?<![가-힣])(아니오|아니요|모름|예)(?![가-힣])")
QUOTE = re.compile(r"`([^`\n]{4,})`")
# 형식 틀을 베낀 자리표시: `<예|아니오|모름>`, `예|아니오|모름`, `예/아니오/모름`. 이 안의 "예"를 답으로 읽으면 안 된다.
PLACEHOLDER = re.compile(r"<?\s*(예|아니오|모름)(\s*[|/]\s*(예|아니오|아니요|모름))+\s*>?")
WRAPPED_ANSWER = re.compile(r"`?<\s*(예|아니오|아니요|모름)\s*>`?|`\s*(?:<\s*)?(예|아니오|아니요|모름)(?:\s*>)?\s*`")
HANGUL = re.compile(r"[가-힣]")
CODE_MARK = re.compile(r"[()=.\[\]{}:_]")
ITEM = re.compile(r"^\W*([1-5])\s*[.)]", re.M)


def unit_code(source_root: Path, unit: dict) -> tuple[str, dict]:
    lines = (source_root / unit["file"]).read_text(encoding="utf-8", errors="replace").splitlines()
    start, end = unit["lines"]
    body = {n: lines[n - 1] for n in range(start, end + 1)}
    return (f"### {unit['file']}:{start}-{end} ({unit['name']})\n" + "\n".join(f"{n}: {t}" for n, t in body.items()),
            body)


def ask(model: str, user: str) -> dict:
    payload = {"model": model, "stream": False,
               "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
               # 평가 재현성: temperature 0.2에서는 같은 모델도 실행마다 15개 중 1~2개 판단이 달라졌다
               "options": {"temperature": 0, "seed": SEED, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}
    request = urllib.request.Request(f"{ENDPOINT}/api/chat", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in (1, 2):
        try:
            # 3차 첫 실행에서 노트북 절전 중 호출 하나가 7시간 넘게 멈췄다. 5분이 넘으면 끊고 기록한다
            with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", errors="replace")[:500]
            print(f"  HTTP {error.code} (시도 {attempt}): {detail}", flush=True)
            if attempt == 2:
                return {"http_error": error.code, "error_detail": detail}
            time.sleep(10)
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            print(f"  시간 초과·연결 오류 (시도 {attempt}): {error}", flush=True)
            if attempt == 2:
                return {"http_error": "timeout_or_connection", "error_detail": str(error)[:500]}
            time.sleep(10)


def endpoint_context(all_units: list[dict], handler: dict) -> list[dict]:
    """Context for one handler, reached by structure only.

    3차 첫 실행은 묶음 전체의 맥락(클래스 머리 10여 개, 직렬화기 8개 등)을 모든 경로에 넣어 입력이 약 3,000토큰이었고
    경로당 1분 넘게 걸렸다. 그 경로와 직접 이어진 것만 넣는다: 같은 클래스 머리, 같은 클래스 get_queryset,
    이 경로가 부르는 같은 파일 함수, 이 경로·클래스가 쓰는 직렬화기(Go는 라우트 이름의 구조체), 그 모델의 save·clean.
    """
    cls = handler.get("class")
    heads = [u for u in all_units if u["kind"] == "class" and cls and u.get("class") == cls]
    helpers = [u for u in all_units if u["kind"] == "helper" and handler["name"] in u.get("called_by", [])]
    serializers = {s for u in [handler] + heads for s in u.get("serializers", [])}
    # 응답 형식(직렬화기·구조체)은 사실 질문에 쓰지 않는다. 모델이 `serializer_class` 줄을 엉뚱한 근거로 인용했다.
    # 필드 이름을 정할 때만 쓴다. 모델 save·clean은 공개 범위 규칙이 들어 있을 수 있어 남긴다.
    rules = [u for u in all_units if u["kind"] == "model_rule" and serializers & set(u.get("serializers", []))]
    return heads + same_class_queryset(all_units, handler) + helpers + rules


def same_class_queryset(all_units: list[dict], handler: dict) -> list[dict]:
    if not handler.get("class") or handler["name"].endswith(".get_queryset"):
        return []
    return [u for u in all_units if u["kind"] == "handler" and u["name"] == f"{handler['class']}.get_queryset"]


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"^\s*\d+:\s?", "", text)).strip()


def parse(text: str) -> dict:
    """Split the numbered answer and pull out 예/아니오/모름 and backtick quotes per item."""
    marks = [(int(m.group(1)), m.start()) for m in ITEM.finditer(text)]
    items = {}
    for index, (number, start) in enumerate(marks):
        if number in items:
            continue
        end = marks[index + 1][1] if index + 1 < len(marks) else len(text)
        raw = text[start:end]
        # exaone은 답 한 단어를 `<예>`처럼 감쌌다. 답 단어만 있는 감싸기는 풀어서 답으로 읽는다
        segment = WRAPPED_ANSWER.sub(lambda m: f" {m.group(1) or m.group(2)} ", raw)
        quotes = [q.strip() for q in QUOTE.findall(segment)]
        # 답은 인용 밖에서만 찾는다(코드 안 글자나 베낀 자리표시를 답으로 읽지 않게)
        outside = PLACEHOLDER.sub(" ", QUOTE.sub(" ", segment))
        found = ANSWER.search(outside)
        word = found.group(1) if found else "모름"
        items[number] = {"answer": {"예": "yes", "아니오": "no", "아니요": "no", "모름": "unknown"}[word],
                         "answer_found": bool(found),
                         "quotes": [q for q in quotes if is_code_quote(q)],
                         "dropped_quotes": [q for q in quotes if not is_code_quote(q)],
                         "wrapped_answer": segment != raw,
                         "placeholder_echo": bool(PLACEHOLDER.search(segment)) or "근거 코드" in segment}
    return items


def is_code_quote(quote: str) -> bool:
    """Backtick span that looks like code, not echoed template text or Korean prose.

    한글이 있고 코드 기호가 없으면 설명 문장으로 본다. 한글 문자열이 든 코드 줄(`"권한 없음")`)은 기호가 있어 남는다.
    """
    if PLACEHOLDER.fullmatch(quote.strip()) or "근거 코드" in quote:
        return False
    return not (HANGUL.search(quote) and not CODE_MARK.search(quote))


def similar_in(quote: str, line: str) -> bool:
    """Quote matches the line or a same-length part of it at least QUOTE_SIMILARITY (typo tolerance).

    qwen2.5-coder가 `NutritionPlan`을 `NutritionalPlan`처럼 한 글자 틀리게 옮겨 적어 맞는 근거가 버려졌다.
    코드에 없는 줄은 여전히 버린다.
    """
    if len(quote) > len(line):
        return SequenceMatcher(None, quote, line).ratio() >= QUOTE_SIMILARITY
    width = len(quote)
    return any(SequenceMatcher(None, quote, line[i:i + width]).ratio() >= QUOTE_SIMILARITY
               for i in range(0, len(line) - width + 1))


def verified(quotes: list[str], sent: dict, only: dict | None = None) -> list[str]:
    """Quotes that really appear in the code we sent (optionally only inside the target unit)."""
    # 파일마다 줄을 따로 모은다. 줄 번호만 키로 합치면 다른 파일의 같은 줄 번호가 덮어써져 맞는 인용이 버려졌다(#151 리뷰)
    pool = list(only.values()) if only is not None else [t for body in sent.values() for t in body.values()]
    lines = [squash(t) for t in pool if squash(t)]
    keep = []
    for quote in quotes:
        q = squash(quote)
        if len(q) < 4:
            continue
        if any(q in line or (len(line) > 8 and line in q) for line in lines) \
                or (len(q) >= 12 and any(similar_in(q, line) for line in lines)):
            keep.append(quote)
    return keep


def decide(items: dict, sent: dict, target_body: dict) -> dict:
    def fact(n: int) -> str:
        item = items.get(n, {"answer": "unknown", "quotes": []})
        if item["answer"] == "yes" and not verified(item["quotes"], sent):
            return "unknown"  # 근거 없는 "예"
        return item["answer"]

    fetch = verified(items.get(1, {}).get("quotes", []), sent, only=target_body)
    facts = {"user": fact(2), "visibility": fact(3), "client": fact(4), "denial": fact(5)}
    # basis: 판단을 정한 사실. 라벨이 맞아도 이유가 틀린 경우(예: 클라이언트 덮어쓰기가 아니라 "사용자 조건 없음"으로 열림)를 보기 위해 남긴다
    if facts["client"] == "yes":
        coarse, detail, basis = "open", "클라이언트가 보낸 값이 접근 조건을 바꿈", ["client"]
    elif "yes" in (facts["user"], facts["denial"], facts["visibility"]):
        coarse = "restricted"
        detail = "by_visibility" if facts["visibility"] == "yes" else "owner"
        basis = [k for k in ("user", "visibility", "denial") if facts[k] == "yes"]
    elif fetch and facts["user"] == "no" and facts["denial"] == "no" and facts["visibility"] != "yes":
        coarse, detail, basis = "open", "가져오는 줄에 사용자·공개 범위 조건과 거부 검사가 없음", ["fetch", "user=no", "denial=no"]
    else:
        coarse, detail, basis = "unclear", "근거가 확인된 사실이 부족함", []
    quotes = [q for item in items.values() for q in item["quotes"]]
    return {"coarse": coarse, "detail": detail, "basis": basis, "facts": facts, "fetch_in_target": bool(fetch),
            "raw_answers": {n: items[n]["answer"] for n in sorted(items)},
            "placeholder_echo": any(item.get("placeholder_echo") for item in items.values()),
            "dropped_quotes": sum(len(item.get("dropped_quotes", [])) for item in items.values()),
            "quotes": len(quotes), "quotes_verified": len(verified(quotes, sent))}


def link_get_object(results: list[dict], handlers: list[dict], source_parent: Path, app: str) -> None:
    """Framework structure (code side): a Django handler calling self.get_object() takes its class get_queryset decision."""
    by_name = {r["endpoint"]: r for r in results}
    for row, handler in zip(results, handlers):
        row["decision"]["coarse_linked"] = row["decision"]["coarse"]
        if not handler["file"].endswith(".py") or handler["name"].endswith(".get_queryset"):
            continue
        body = unit_code(source_parent / app, handler)[1]
        source = by_name.get(f"{handler.get('class')}.get_queryset")
        if "self.get_object()" in "\n".join(body.values()) and source:
            row["decision"]["coarse_linked"] = source["decision"]["coarse"]
            row["decision"]["linked_to"] = source["endpoint"]


def flags(results: list[dict], key: str) -> list[dict]:
    buckets = {}
    for row in results:
        value = row["decision"].get(key, "unclear")
        if value != "unclear":
            buckets.setdefault(value, []).append(row["endpoint"])
    if {"restricted", "open"} <= buckets.keys():
        return [{"by": "code", "groups": buckets,
                 "description": "같은 객체 묶음인데 주인 제한 경로와 열린 경로가 섞였다. 열린 경로가 BOLA 후보다"}]
    return []


def main() -> None:
    out, source_parent = Path(sys.argv[1]), Path(sys.argv[2])
    model = sys.argv[3] if len(sys.argv) > 3 else "exaone3.5:2.4b"
    # 나눠 실행: "memos-0.9.0/memo,wger-2.4/nutrition"처럼 묶음을 고른다(2시간 실행 제한·절전 대비)
    only = set(sys.argv[4].split(",")) if len(sys.argv) > 4 else None
    candidates = json.loads((out / "candidates.json").read_text(encoding="utf-8"))
    (out / "drafts").mkdir(exist_ok=True)
    for app, groups in GROUPS.items():
        all_units = candidates[app]["units"]
        for group, wanted in groups.items():
            target = out / "drafts" / f"{app}-{group}.json"
            if only and f"{app}/{group}" not in only:
                continue
            if target.exists():
                print(f"{app}/{group}: 이미 있음, 건너뜀", flush=True)
                continue
            handlers = [u for u in all_units if u["kind"] == "handler" and wanted(u)]
            results = []
            for handler in handlers:
                context = endpoint_context(all_units, handler)
                target_text, target_body = unit_code(source_parent / app, handler)
                sent = {handler["file"]: dict(target_body)}
                blocks = []
                for unit in context:
                    text, body = unit_code(source_parent / app, unit)
                    blocks.append(text)
                    sent.setdefault(unit["file"], {}).update(body)
                user = ("[대상 경로]\n" + target_text + "\n\n[참고]\n" + ("\n\n".join(blocks) or "(없음)")
                        + "\n\n[대상 경로]에 대해 1~5번을 답해줘.")
                start = time.time()
                reply = ask(model, user)
                text = reply.get("message", {}).get("content", "")
                items = parse(text)
                results.append({
                    "endpoint": handler["name"], "file": handler["file"], "lines": handler["lines"],
                    "sent_units": [f"{u['file']}:{u['lines'][0]}-{u['lines'][1]}" for u in [handler] + context],
                    "sent_chars": len(user), "sent_sha256": hashlib.sha256(user.encode("utf-8")).hexdigest(),
                    "prompt_tokens": reply.get("prompt_eval_count"), "output_tokens": reply.get("eval_count"),
                    "done_reason": reply.get("done_reason"), "seconds": round(time.time() - start, 1),
                    "http_error": reply.get("http_error"), "answer_text": text, "parsed": items,
                    "decision": decide(items, sent, target_body),
                })
                d = results[-1]["decision"]
                print(f"  {app}/{group} {handler['name']}: {d['coarse']} ({d['detail']}), "
                      f"인용 {d['quotes_verified']}/{d['quotes']} 확인, {results[-1]['seconds']}초", flush=True)
            link_get_object(results, handlers, source_parent, app)
            record = {"app": app, "group": group, "model": model, "num_ctx": NUM_CTX, "endpoints": results,
                      "inconsistencies": flags(results, "coarse"),
                      "inconsistencies_linked": flags(results, "coarse_linked")}
            target.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{app}/{group}: 경로 {len(results)}개, 불일치 {'있음' if record['inconsistencies'] else '없음'}, "
                  f"연결 후 {'있음' if record['inconsistencies_linked'] else '없음'}", flush=True)


if __name__ == "__main__":
    main()
