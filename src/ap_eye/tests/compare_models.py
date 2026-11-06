"""Manual aid (#95): run several local models through the connector and compare their output.

Not a unit test and not a performance benchmark — it helps *pick a default model* by showing each
model's explanation for the same anomaly summaries, its latency, and whether it wrongly states a
verdict. Run from ``src`` with Ollama running and the models pulled:

    python -m ap_eye.tests.compare_models
    python -m ap_eye.tests.compare_models qwen2.5:3b exaone3.5:2.4b   # only these

Judge by: faithful to the given numbers, readable Korean, and NO 정상/보류/BOLA verdict (that is
the verdict code's job, not the model's).
"""

import sys
import time

from ap_eye.model import analyze_anomaly, load_config
from ap_eye.model.backends.ollama import OllamaBackend

CANDIDATES = ["qwen2.5:1.5b-instruct-q4_K_M", "qwen2.5:3b", "exaone3.5:2.4b",
              "llama3.2:3b", "gemma2:2b"]

CASES = [
    {"name": "many_objects + denials",
     "anomaly": {"api_id": "GET /api/records/{id}", "duration_seconds": 300, "alert": True,
                 "signals": {"many_objects": {"matched": True,
                                              "observed": {"distinct_ids": 20, "distinct_ratio": 1.0},
                                              "limits": {"distinct_ids_high": 6, "distinct_ratio_high": 0.4}},
                             "denials": {"matched": True,
                                         "observed": {"distinct_ids": 20, "error_ratio": 0.25},
                                         "limits": {"distinct_ids_high": 6, "error_ratio_high": 0.1}}}}},
    {"name": "burst only",
     "anomaly": {"api_id": "GET /api/memo", "duration_seconds": 300, "alert": True,
                 "signals": {"burst": {"matched": True,
                                       "observed": {"requests": 180, "median_gap_seconds": 0.4},
                                       "limits": {"requests_high": 30, "median_gap_low": 2.0}}}}},
]

VERDICT_WORDS = ("정상", "보류", "BOLA")


def main() -> None:
    models = sys.argv[1:] or CANDIDATES
    config = load_config()
    for case in CASES:
        print("=" * 72)
        print(f"CASE: {case['name']}")
        print("=" * 72)
        for model in models:
            backend = OllamaBackend(model=model, endpoint=config["endpoint"],
                                    timeout_seconds=120, temperature=config.get("temperature", 0.2),
                                    max_output_tokens=config.get("max_output_tokens", 300))
            start = time.time()
            result = analyze_anomaly(case["anomaly"], backend=backend, config=config)
            elapsed = time.time() - start
            print(f"\n--- {model}  ({result['status']}, {elapsed:.1f}s) ---")
            if result["status"] != "ok":
                print(f"  {result['error_code']}")
                continue
            text = result["explanation"]
            leaked = [word for word in VERDICT_WORDS if word in text]
            print(text)
            if leaked:
                print(f"  [주의] 판정 단어 등장: {leaked} — 설명이 판정을 말하면 안 됨")


if __name__ == "__main__":
    main()
