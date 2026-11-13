"""Manual aid (#142): run the configured local model on fixed anomalies and flag explanation errors.

Not a unit test and not a benchmark. It shows, for the same summaries, what the model says and
marks what a reviewer should look at:

- numbers in the explanation that are not in the prompt (likely miscalculated),
- words the model used for wrong comparisons or metric meanings before (#137, #95),
- markdown marks the screen would show literally.

Run from ``src`` with Ollama running:

    python -m ap_eye.tests.check_explanations          # 3 runs per case
    python -m ap_eye.tests.check_explanations 5        # 5 runs per case
    python -m ap_eye.tests.check_explanations 3 qwen2.5:3b   # another pulled model, same config

The flags are hints for reading, not proof: a flagged word can be used correctly.
"""

import re
import sys
import time

from ap_eye.model import analyze_anomaly, build_summary, load_config, render_prompt

CASES = [
    # #137 운영 화면에서 수치를 틀리게 설명한 경우와 같은 값
    {"name": "#137 화면: many_objects + burst + denials",
     "anomaly": {"alert": True, "signals": {
         "many_objects": {"matched": True, "observed": {"distinct_ids": 20, "distinct_ratio": 1.0},
                          "limits": {"distinct_ids": 2, "distinct_ratio": 0.4}},
         "burst": {"matched": True, "observed": {"requests": 20, "median_gap_seconds": 1.0},
                   "limits": {"requests": 5, "median_gap_seconds": 30.0}},
         "denials": {"matched": True, "observed": {"distinct_ids": 20, "error_ratio": 0.25},
                     "limits": {"distinct_ids": 2, "error_ratio": 0.0}}}}},
    # compare_models.py의 두 사례 (#95 모델 비교)
    {"name": "many_objects + denials",
     "anomaly": {"alert": True, "signals": {
         "many_objects": {"matched": True, "observed": {"distinct_ids": 20, "distinct_ratio": 1.0},
                          "limits": {"distinct_ids_high": 6, "distinct_ratio_high": 0.4}},
         "denials": {"matched": True, "observed": {"distinct_ids": 20, "error_ratio": 0.25},
                     "limits": {"distinct_ids_high": 6, "error_ratio_high": 0.1}}}}},
    {"name": "burst only",
     "anomaly": {"alert": True, "signals": {
         "burst": {"matched": True, "observed": {"requests": 180, "median_gap_seconds": 0.4},
                   "limits": {"requests_high": 30, "median_gap_low": 2.0}}}}},
]

#: 전에 틀리게 쓴 표현. 맞게 쓰일 수도 있으니 읽어서 확인한다.
WATCH_WORDS = ("절반", "두 배", "세 배", "네 배", "다섯 배", "지연", "응답 시간",
               # 지시문·예시를 베낀 흔적 (#142에서 qwen2.5:3b가 베꼈다)
               "N배", "규칙마다", "판정을 내리지", "지어내지")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {f"{float(value):g}" for value in NUMBER.findall(text)}


def flags(explanation: str, prompt: str) -> list[str]:
    found = []
    extra = sorted(_numbers(explanation) - _numbers(prompt) - {"1", "2", "3", "4"}, key=float)
    if extra:
        found.append("입력에 없는 숫자 " + ", ".join(extra))
    found += [f"표현 '{word}'" for word in WATCH_WORDS if word in explanation]
    if any(mark in explanation for mark in ("**", "`", "##")):
        found.append("마크다운")
    return found


def main() -> None:
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    config = load_config()
    if len(sys.argv) > 2:  # 모델만 바꾸고 나머지 설정(주소·토큰 한도 등)은 그대로 쓴다
        config = {**config, "model": sys.argv[2]}
    print(f"model={config['model']} max_output_tokens={config.get('max_output_tokens')} runs={runs}")
    totals = {"runs": 0, "ok": 0, "flagged": 0}
    for case in CASES:
        prompt = render_prompt(build_summary(case["anomaly"]))[1]
        print("=" * 72)
        print(case["name"])
        for run in range(1, runs + 1):
            start = time.time()
            result = analyze_anomaly(case["anomaly"], config=config)
            elapsed = time.time() - start
            totals["runs"] += 1
            text = result["explanation"] or ""
            found = flags(text, prompt) if result["status"] == "ok" else []
            totals["ok"] += result["status"] == "ok"
            totals["flagged"] += bool(found)
            sentences = len([part for part in re.split(r"(?<=[.!?다])\s+", text) if part.strip()])
            print(f"\n--- run {run}: {result['status']} {result['error_code'] or ''} "
                  f"{elapsed:.1f}s, {len(text)}자, 약 {sentences}문장")
            print(text or "(설명 없음)")
            print("표시:", "; ".join(found) or "없음")
    print("=" * 72)
    print(f"합계: {totals['runs']}회 중 ok {totals['ok']}회, 표시가 붙은 설명 {totals['flagged']}회")


if __name__ == "__main__":
    main()
